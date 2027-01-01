"""Identity resolution and coarse authorization (FR-S0-030 … FR-S0-034).

The server validates the caller's bearer token and normalizes it into an
``IdentityContext``. Only *coarse* checks happen here; the platform (Kubernetes /
Argo RBAC) remains the source of truth for authorization (Art. II).
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from contextvars import ContextVar
from typing import Any

import jwt
from jwt import PyJWKSet
from mcp.server.auth.provider import AccessToken, TokenVerifier

from .catalog import PROD_TIERS, CatalogEntry
from .config import Settings
from .contracts import AgentIdentity, IdentityContext, PrincipalKind, Target

logger = logging.getLogger(__name__)

_HUMAN, _AGENT, _SERVICE = "human", "agent", "service"

# The caller currently being served, and its bearer token, scoped to the
# invocation. A per-cluster request presents *this* identity (forwarding the
# token for an OIDC-enabled cluster, else impersonating the subject/groups), so
# no shared broad credential is ever used to act for a caller (FR-S4-030/031,
# Art. V). Context-scoped so concurrent calls never share state.
_CALLER_IDENTITY: ContextVar[IdentityContext | None] = ContextVar(
    "luban_caller_identity", default=None
)
_CALLER_TOKEN: ContextVar[str | None] = ContextVar("luban_caller_token", default=None)


def set_caller_identity(identity: IdentityContext | None) -> None:
    _CALLER_IDENTITY.set(identity)


def current_caller_identity() -> IdentityContext | None:
    return _CALLER_IDENTITY.get()


def set_caller_token(token: str | None) -> None:
    _CALLER_TOKEN.set(token)


def caller_token() -> str | None:
    return _CALLER_TOKEN.get()


class AuthorizationError(Exception):
    """Raised when a caller is not authorized for the requested target."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class KeycloakTokenVerifier(TokenVerifier):
    """Validate Keycloak-issued JWTs against a JWKS document.

    In production ``jwks_url`` is the Keycloak JWKS endpoint. Tests inject a
    static JWKS document via ``jwks`` so no network call is required.
    """

    def __init__(
        self,
        *,
        jwks_url: str | None,
        issuer: str,
        audience: str | None,
        jwks: dict[str, Any] | None = None,
        client_factory: Callable[[str], Any] | None = None,
    ) -> None:
        self._jwks_url = jwks_url
        self._issuer = issuer
        self._audience = audience
        self._static_jwks = PyJWKSet.from_dict(jwks) if jwks else None
        if jwks_url:
            if client_factory is not None:
                self._jwk_client = client_factory(jwks_url)
            else:
                from jwt import PyJWKClient

                self._jwk_client = PyJWKClient(jwks_url)
        else:
            self._jwk_client = None

    def _resolve_signing_key(self, token: str) -> Any | None:
        if self._static_jwks is not None:
            try:
                kid = jwt.get_unverified_header(token).get("kid")
            except jwt.PyJWTError:
                return None
            if kid is None:
                return None
            for jwk in self._static_jwks.keys:
                if jwk.key_id == kid:
                    return jwk.key
            return None
        if self._jwk_client is not None:
            return self._jwk_client.get_signing_key_from_jwt(token).key
        return None

    async def verify_token(self, token: str) -> AccessToken | None:
        try:
            signing_key = self._resolve_signing_key(token)
        except Exception as exc:
            logger.warning("JWKS resolution failed: %s", exc)
            return None
        if signing_key is None:
            return None

        try:
            claims = jwt.decode(
                token,
                signing_key,
                algorithms=["RS256"],
                issuer=self._issuer,
                audience=self._audience,
                options={"verify_aud": self._audience is not None},
            )
        except jwt.PyJWTError as exc:
            logger.info("token rejected: %s", exc)
            return None

        return AccessToken(
            token=token,
            client_id=str(claims.get("azp") or claims.get("client_id") or ""),
            scopes=_scopes(claims),
            expires_at=claims.get("exp"),
            resource=claims.get("aud") if isinstance(claims.get("aud"), str) else None,
            subject=str(claims.get("sub", "")),
            claims=claims,
        )


def _scopes(claims: dict[str, Any]) -> list[str]:
    scope = claims.get("scope")
    if isinstance(scope, str):
        return scope.split()
    scp = claims.get("scp")
    if isinstance(scp, list):
        return [str(s) for s in scp]
    return []


def _actor_id(claims: dict[str, Any]) -> str | None:
    """The RFC 8693 ``act`` (delegated acting party) identity, if any (FR-S5-040).

    A call the AIOps identity-broker fronts for an agent arrives as a **delegated
    token**: the human is the token ``sub`` and the acting agent/service is the
    ``act.sub`` (the broker mints ``actor={"sub": <client_id>}``). Reading ``act``
    is what makes the agent a distinct principal and lets the human it acts for
    ride ``on_behalf_of`` (FR-S5-040/041). Absent on a direct portal token.
    """
    act = claims.get("act")
    if isinstance(act, dict):
        subject = act.get("sub")
        if subject:
            return str(subject)
    return None


def build_identity_context(access_token: AccessToken, settings: Settings) -> IdentityContext:
    """Normalize an ``AccessToken`` into an identity context (FR-S0-032)."""
    claims: dict[str, Any] = access_token.claims or {}
    actor = _actor_id(claims)

    kind: PrincipalKind = claims.get("luban_principal_kind") or _infer_kind(access_token, claims)

    agent: AgentIdentity | None = None
    if kind in (_AGENT, _SERVICE):
        # The distinct per-agent identity (FR-S5-040): an explicit ``agent_id``
        # claim, else the delegated actor (``act.sub``, the AIOps identity-broker's
        # agent/service), else the token's own client identity. Never a shared
        # broad credential — each agent keys on its own ``agent:<name>``.
        agent_id = claims.get("agent_id") or (
            f"agent:{actor or access_token.client_id or access_token.subject}"
        )
        agent = AgentIdentity(
            agent_id=agent_id,
            name=claims.get("agent_name"),
            owner=claims.get("agent_owner"),
        )

    # The human an agent acts for (FR-S5-041): an explicit ``luban_on_behalf_of``
    # claim, else — on a delegated token — the token subject, which the AIOps
    # identity-broker sets to the human the agent acts on behalf of.
    on_behalf_of = claims.get("luban_on_behalf_of") or (
        str(access_token.subject) if actor else None
    )

    return IdentityContext(
        subject=str(access_token.subject),
        kind=kind,
        display_name=(
            claims.get("preferred_username") or claims.get("username") or claims.get("name")
        ),
        auth_method="oidc" if kind == _HUMAN else "client_credentials",
        groups=list(claims.get("groups") or []),
        roles=list(claims.get("luban_roles") or claims.get("roles") or []),
        agent=agent,
        tenant_grants=list(claims.get("luban_tenants") or settings.default_tenants),
        environments=list(claims.get("luban_environments") or settings.default_environments),
        clusters=list(claims.get("luban_clusters") or settings.default_clusters),
        on_behalf_of=on_behalf_of,
    )


def _infer_kind(access_token: AccessToken, claims: dict[str, Any]) -> PrincipalKind:
    """Default classification when no explicit principal-kind claim is present.

    A token that carries a client identity but no user markers is treated as an
    agent/service; anything else is treated as a human. A **delegated** token
    (RFC 8693 ``act``) is always an agent — even though it carries the human's
    ``groups``/``email``, the acting party is the ``act.sub`` service (FR-S5-040).
    """
    if claims.get("agent_id") or _actor_id(claims):
        return _AGENT
    has_client = bool(access_token.client_id)
    has_user_markers = bool(claims.get("groups") or claims.get("email"))
    if has_client and not has_user_markers:
        return _AGENT
    return _HUMAN


# Risk tiers whose capabilities always operate on production. Enforcing the tier
# (rather than trusting a caller-supplied value) is what makes the ``prd`` grant
# check impossible to bypass by omission (FR-S3.5-012/020, Art. X). ``PROD_TIERS``
# is defined alongside the catalog (which rejects a prod-tier entry not scoped to
# ``prd``) so the enforcement and the catalog invariant can never drift.
PROD_ENVIRONMENT = "prd"

# Every mutating tier. Rate limiting (FR-S3.5-040/041) applies to these and never
# to ``read_only``; a ``dry_run`` submits nothing and is therefore read-like.
WRITE_TIERS = frozenset({"mutating_snd", "mutating_infra", "mutating_prod", "destructive"})


def principal_key(identity: IdentityContext) -> str:
    """The stable identity a principal is keyed by (FR-S3.5-050).

    An agent is keyed by its distinct ``agent:<name>`` id (``agent_id``), so two
    agents are rate-limited and attributed independently; every other principal
    is keyed by its subject. Returns ``""`` when neither is present, which lets
    callers refuse an un-attributable submission (FR-S3.5-051).
    """
    if identity.agent is not None and identity.agent.agent_id:
        return identity.agent.agent_id
    return identity.subject


def effective_target(entry: CatalogEntry, target: Target | None) -> Target | None:
    """The environment a capability actually operates on (FR-S3.5-012/020).

    A prod-tier capability always targets ``prd`` regardless of any
    caller-supplied environment, so the ``prd`` environment-grant check in
    ``authorize`` cannot be skipped. All other tiers pass the caller's target
    through unchanged.
    """
    if entry.risk_tier in PROD_TIERS:
        return Target(
            project=target.project if target else None,
            environment=PROD_ENVIRONMENT,
            cluster=target.cluster if target else None,
        )
    return target


DESTRUCTIVE_TIER = "destructive"


def tier_denial(entry: CatalogEntry, *, explicitly_allowed: bool) -> str | None:
    """The reason a declared risk tier blocks a call, or ``None`` if it passes.

    A prod-tier capability (``mutating_prod``/``destructive``) requires the
    ``prd`` environment grant; that is enforced by pinning the effective target
    to ``prd`` (:func:`effective_target`), so the ``authorize`` environment check
    applies. ``destructive`` is additionally **fail-closed**: it is denied unless
    the policy *explicitly* allows it for the principal/tool — a blanket default
    is not enough (FR-S3.5-020, Art. X).
    """
    if entry.risk_tier == DESTRUCTIVE_TIER and not explicitly_allowed:
        return (
            f"tool '{entry.name}' is '{DESTRUCTIVE_TIER}'; it requires an explicit "
            "policy allow and is otherwise denied (fail-closed)"
        )
    return None


def authorize(identity: IdentityContext, target: Target | None, entry: CatalogEntry) -> None:
    """Coarse, fail-closed authorization for scope/tenant/environment/cluster.

    This is a fail-fast guardrail only; it does not replace platform RBAC
    (Art. II). A tool may require a distinct coarse scope (e.g. ``platform:admin``
    for ``bootstrap_platform``); the principal must hold it in ``roles``. Empty
    grants deny access to the corresponding target dimension.
    """
    if entry.required_scope is not None and entry.required_scope not in identity.roles:
        raise AuthorizationError(
            f"principal '{identity.subject}' lacks the required scope '{entry.required_scope}'"
        )

    if target is None:
        return

    if target.project is not None and target.project not in identity.tenant_grants:
        raise AuthorizationError(
            f"principal '{identity.subject}' is not authorized for project '{target.project}'"
        )
    if target.environment is not None and target.environment not in identity.environments:
        raise AuthorizationError(
            f"principal '{identity.subject}' is not authorized for environment '{target.environment}'"
        )
    if target.cluster is not None and target.cluster not in identity.clusters:
        raise AuthorizationError(
            f"principal '{identity.subject}' is not authorized for cluster '{target.cluster}'"
        )
