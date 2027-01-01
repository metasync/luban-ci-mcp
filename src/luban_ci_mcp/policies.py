"""Policy decisions (Art. X).

S0 shipped an allow-all stub. S3.5 adds the ``local-config`` provider, which
evaluates a declarative document into ``allow`` / ``deny`` / ``require_approval``
per (principal kind, risk tier, environment, tool). S5 adds the
``policy-center`` provider, which delegates the decision to the AIOps
``policy-center`` over a synchronous request/response, fail-closed. The seam is
unchanged, so either provider can be selected server-side without touching any
tool.
"""

from __future__ import annotations

import json
import urllib.request
from pathlib import Path
from typing import Any, Callable, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

from .catalog import CatalogEntry
from .contracts import IdentityContext, Target


class PolicyError(Exception):
    """Raised when the policy document is missing, unreadable, or invalid."""


class PolicyDecision(BaseModel):
    outcome: str  # allow | deny | require_approval
    provider: str
    reason: str | None = None
    # The id of the rule that produced the decision, when a rule matched. An
    # ``allow`` carrying a matched rule is an *explicit* allowance; a blanket
    # default (e.g. the ``allow-all`` stub) leaves it ``None`` so that
    # fail-closed tiers (``destructive``) can tell the two apart (FR-S3.5-020/031).
    matched_rule: str | None = None


class PolicyDecisionProvider(Protocol):
    def decide(
        self,
        *,
        identity: IdentityContext,
        tool: CatalogEntry,
        target: Target | None,
    ) -> PolicyDecision: ...


class AllowAllPolicy:
    """S0 stub: allow everything. Kept for local development only (FR-S3.5-030)."""

    name = "allow-all"

    def decide(
        self,
        *,
        identity: IdentityContext,
        tool: CatalogEntry,
        target: Target | None,
    ) -> PolicyDecision:
        return PolicyDecision(outcome="allow", provider=self.name, reason=None)


class PolicyMatch(BaseModel):
    """The dimensions a rule may constrain. An omitted dimension is a wildcard."""

    model_config = ConfigDict(extra="forbid")

    principal_kinds: list[str] | None = None
    risk_tiers: list[str] | None = None
    environments: list[str] | None = None
    tools: list[str] | None = None


class PolicyRule(BaseModel):
    """A single declarative rule: if ``match`` holds, apply ``outcome``."""

    model_config = ConfigDict(extra="forbid")

    id: str
    outcome: Literal["allow", "deny", "require_approval"]
    match: PolicyMatch = Field(default_factory=PolicyMatch)
    reason: str | None = None


class PolicyDocument(BaseModel):
    """The committed, config-referenced policy document (FR-S3.5-030)."""

    model_config = ConfigDict(extra="forbid")

    policy_version: str
    # Fail-closed by default: an unmatched call is denied unless a deployment
    # deliberately relaxes this (FR-S3.5-033, Art. II/X).
    default_outcome: Literal["allow", "deny", "require_approval"] = "deny"
    rules: list[PolicyRule] = Field(default_factory=list)


def _matches(
    match: PolicyMatch,
    identity: IdentityContext,
    tool: CatalogEntry,
    target: Target | None,
) -> bool:
    if match.principal_kinds is not None and identity.kind not in match.principal_kinds:
        return False
    if match.risk_tiers is not None and tool.risk_tier not in match.risk_tiers:
        return False
    if match.tools is not None and tool.name not in match.tools:
        return False
    if match.environments is not None:
        environment = target.environment if target else None
        if environment not in match.environments:
            return False
    return True


class LocalConfigPolicy:
    """A declarative, config-driven ``PolicyDecisionProvider`` (FR-S3.5-030).

    Rules are evaluated in order; the first whose ``match`` holds decides, and its
    id is recorded as provenance (``matched_rule``). With no match the document's
    ``default_outcome`` applies — ``deny`` unless a deployment overrides it — so
    the provider is fail-closed by default (FR-S3.5-033, Art. II/X). It is a
    *coarse* guard: it never replaces platform RBAC, which remains the source of
    truth for authorization (Art. II).
    """

    name = "local-config"

    def __init__(self, document: PolicyDocument) -> None:
        self._document = document

    @classmethod
    def from_file(cls, path: Path) -> LocalConfigPolicy:
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise PolicyError(f"policy document not found: {path}") from exc
        except json.JSONDecodeError as exc:
            raise PolicyError(f"policy document is not valid JSON: {exc}") from exc
        return cls.from_dict(data)

    @classmethod
    def from_dict(cls, data: dict) -> LocalConfigPolicy:
        try:
            document = PolicyDocument.model_validate(data)
        except Exception as exc:
            raise PolicyError(f"policy document is invalid: {exc}") from exc
        return cls(document)

    def decide(
        self,
        *,
        identity: IdentityContext,
        tool: CatalogEntry,
        target: Target | None,
    ) -> PolicyDecision:
        for rule in self._document.rules:
            if _matches(rule.match, identity, tool, target):
                return PolicyDecision(
                    outcome=rule.outcome,
                    provider=self.name,
                    reason=rule.reason or f"matched policy rule '{rule.id}'",
                    matched_rule=rule.id,
                )
        return PolicyDecision(
            outcome=self._document.default_outcome,
            provider=self.name,
            reason=(
                "no policy rule matched; applying the default outcome "
                f"'{self._document.default_outcome}'"
            ),
        )


# --- S5 policy-center delegation (FR-S5-020 … FR-S5-024) -------------------
#
# The provider maps a call onto the AIOps policy-center's action vocabulary
# rather than sending the raw tool: the evaluated ``action`` is a *risk-tier*
# action — the level of blast radius — and the specific tool rides the optional
# ``tool_name`` so a policy may still key on it (S5 §8, FR-S5-033). A tool's
# tier is catalog-declared, so the mapping cannot be steered by a caller.

_ACTION_BY_RISK_TIER = {
    "read_only": "luban-ci:read",
    "mutating_snd": "luban-ci:mutate",
    "mutating_infra": "luban-ci:mutate",
    "mutating_prod": "luban-ci:mutate",
    "destructive": "luban-ci:destroy",
}
# An unknown tier must not silently downgrade: it is treated as the most
# restrictive action so a catalog/schema drift fails closed (Art. VIII).
_DEFAULT_ACTION = "luban-ci:destroy"
_DECISION_OUTCOMES = frozenset({"allow", "deny", "require_approval"})


def policy_center_action(risk_tier: str) -> str:
    """The namespaced action the policy-center evaluates for a risk tier."""
    return _ACTION_BY_RISK_TIER.get(risk_tier, _DEFAULT_ACTION)


def _policy_center_request(
    identity: IdentityContext, tool: CatalogEntry, target: Target | None
) -> dict[str, Any]:
    """Build the ``POST /policy/evaluate`` body (SPEC-089, FR-S5-021)."""
    request: dict[str, Any] = {
        "action": policy_center_action(tool.risk_tier),
        "subject": identity.subject,
        "roles": list(identity.roles),
        "principal_kind": identity.kind,
        "risk_tier": tool.risk_tier,
        "tool_name": tool.name,
    }
    if identity.agent is not None:
        request["agent_role"] = identity.agent.agent_id
    if identity.on_behalf_of:
        request["on_behalf_of"] = identity.on_behalf_of
    if target is not None:
        if target.environment:
            request["environment"] = target.environment
        target_payload = {
            key: value
            for key, value in (
                ("project", target.project),
                ("environment", target.environment),
                ("cluster", target.cluster),
            )
            if value is not None
        }
        if target_payload:
            request["target"] = target_payload
    return request


def _parse_policy_center_decision(payload: Any, *, provider: str) -> PolicyDecision:
    """Translate a ``policy-decision`` (v2) response into a ``PolicyDecision``.

    ``decision`` maps onto ``outcome`` verbatim (the vocabularies already match);
    the first ``matched_rule_ids`` entry is the provenance ``matched_rule``. A
    malformed or unknown response raises, so the caller can fail closed.
    """
    if not isinstance(payload, dict):
        raise PolicyError("policy-center returned a non-object response")
    outcome = payload.get("decision")
    if outcome not in _DECISION_OUTCOMES:
        raise PolicyError(f"policy-center returned an unknown decision: {outcome!r}")
    matched = payload.get("matched_rule_ids") or []
    if not isinstance(matched, list):
        raise PolicyError("policy-center returned a non-list 'matched_rule_ids'")
    reason = payload.get("reason")
    return PolicyDecision(
        outcome=outcome,
        provider=provider,
        reason=str(reason) if reason is not None else None,
        matched_rule=str(matched[0]) if matched else None,
    )


class PolicyCenterPolicy:
    """A ``policy-center``-backed ``PolicyDecisionProvider`` (FR-S5-020).

    The decision is delegated to the AIOps ``policy-center`` over a single
    synchronous request/response with a bounded timeout, selected server-side by
    configuration (FR-S5-022/024, Art. X). It is **fail-closed**: an error,
    timeout or unreachable endpoint — or a malformed response — never yields
    ``allow``; the call is denied with a reason (audited), unless a deployment
    explicitly opted into a bounded ``local-config`` degrade (FR-S5-022). The
    provider stays a *coarse guard*: platform RBAC remains the source of truth
    (FR-S5-023, Art. II).

    ``transport`` is injectable so tests drive the provider without a live
    ``policy-center``; the default performs the HTTP POST.
    """

    name = "policy-center"

    def __init__(
        self,
        *,
        endpoint: str,
        token: str | None = None,
        timeout_seconds: float = 5.0,
        fallback: PolicyDecisionProvider | None = None,
        transport: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    ) -> None:
        self._endpoint = endpoint
        self._token = token
        self._timeout = timeout_seconds
        self._fallback = fallback
        self._transport = transport or self._http_post

    def _http_post(self, payload: dict[str, Any]) -> dict[str, Any]:
        headers = {"Content-Type": "application/json"}
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        request = urllib.request.Request(
            self._endpoint,
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=self._timeout) as response:
            body = response.read().decode("utf-8")
        return json.loads(body)

    def decide(
        self,
        *,
        identity: IdentityContext,
        tool: CatalogEntry,
        target: Target | None,
    ) -> PolicyDecision:
        payload = _policy_center_request(identity, tool, target)
        try:
            response = self._transport(payload)
            return _parse_policy_center_decision(response, provider=self.name)
        except Exception as exc:  # fail-closed: never allow on any failure
            return self._fail_closed(identity=identity, tool=tool, target=target, error=exc)

    def _fail_closed(
        self,
        *,
        identity: IdentityContext,
        tool: CatalogEntry,
        target: Target | None,
        error: Exception,
    ) -> PolicyDecision:
        detail = f"{type(error).__name__}: {error}"
        if self._fallback is not None:
            # The opt-in, bounded degrade: only reachable when a deployment
            # configured it, and the degrade is recorded on the decision so it is
            # audited each time it fires (FR-S5-022, §8 decision 7).
            degraded = self._fallback.decide(identity=identity, tool=tool, target=target)
            return PolicyDecision(
                outcome=degraded.outcome,
                provider=f"{self.name}->{degraded.provider}",
                reason=(
                    f"policy-center unavailable ({detail}); degraded to "
                    f"{degraded.provider}: {degraded.reason}"
                ),
                matched_rule=degraded.matched_rule,
            )
        return PolicyDecision(
            outcome="deny",
            provider=self.name,
            reason=f"policy-center unavailable ({detail}); denying (fail-closed)",
        )

