"""Identity resolution and coarse authorization (FR-S0-030 … FR-S0-034)."""

from __future__ import annotations

import base64
import time

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from luban_ci_mcp.catalog import CatalogEntry
from luban_ci_mcp.config import Settings
from luban_ci_mcp.contracts import IdentityContext, Target
from luban_ci_mcp.identity import (
    AuthorizationError,
    KeycloakTokenVerifier,
    authorize,
    build_identity_context,
)

ISSUER = "https://idp.example/realms/snd"
AUDIENCE = "luban-ci-mcp"


def _b64u(value: int) -> str:
    raw = value.to_bytes((value.bit_length() + 7) // 8, "big")
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _keypair(kid: str = "test-kid"):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    numbers = key.public_key().public_numbers()
    jwks = {
        "keys": [
            {
                "kty": "RSA",
                "kid": kid,
                "use": "sig",
                "alg": "RS256",
                "n": _b64u(numbers.n),
                "e": _b64u(numbers.e),
            }
        ]
    }
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    return pem, jwks, kid


def _claims(**overrides) -> dict:
    now = int(time.time())
    claims = {
        "iss": ISSUER,
        "aud": AUDIENCE,
        "iat": now,
        "exp": now + 300,
        "sub": "user-1",
    }
    claims.update(overrides)
    return claims


def _sign(pem, claims: dict, kid: str) -> str:
    return jwt.encode(claims, pem, algorithm="RS256", headers={"kid": kid})


def _verifier(jwks: dict, *, issuer: str = ISSUER, audience: str | None = AUDIENCE):
    return KeycloakTokenVerifier(jwks_url=None, issuer=issuer, audience=audience, jwks=jwks)


async def test_human_token_resolves_human_context(settings: Settings) -> None:
    pem, jwks, kid = _keypair()
    token = _sign(
        pem,
        _claims(
            preferred_username="ada",
            groups=["luban-dev"],
            luban_roles=["developer"],
            luban_tenants=["demo"],
            luban_environments=["snd"],
            luban_clusters=["snd"],
        ),
        kid,
    )

    access_token = await _verifier(jwks).verify_token(token)
    assert access_token is not None

    context = build_identity_context(access_token, settings)
    assert context.kind == "human"
    assert context.subject == "user-1"
    assert context.display_name == "ada"
    assert context.auth_method == "oidc"
    assert context.roles == ["developer"]
    assert context.tenant_grants == ["demo"]
    assert context.environments == ["snd"]
    assert context.clusters == ["snd"]
    assert context.agent is None


async def test_roles_fall_back_to_the_broker_roles_claim(settings: Settings) -> None:
    """The AIOps identity-broker emits `roles`; accept it when `luban_roles` is absent."""
    pem, jwks, kid = _keypair()
    token = _sign(pem, _claims(sub="user-1", roles=["platform-admin"]), kid)

    context = build_identity_context(await _verifier(jwks).verify_token(token), settings)

    assert context.roles == ["platform-admin"]


async def test_luban_roles_takes_precedence_over_the_role_claim(settings: Settings) -> None:
    pem, jwks, kid = _keypair()
    token = _sign(
        pem, _claims(sub="user-1", luban_roles=["developer"], roles=["platform-admin"]), kid
    )

    context = build_identity_context(await _verifier(jwks).verify_token(token), settings)

    assert context.roles == ["developer"]


async def test_agent_token_resolves_distinct_principal(settings: Settings) -> None:
    pem, jwks, kid = _keypair()
    token = _sign(
        pem,
        _claims(sub="service-account-triage", azp="triage-agent", luban_principal_kind="agent"),
        kid,
    )

    context = build_identity_context(await _verifier(jwks).verify_token(token), settings)
    assert context.kind == "agent"
    assert context.agent is not None
    assert context.agent.agent_id == "agent:triage-agent"
    assert context.auth_method == "client_credentials"


async def test_agent_inferred_from_client_without_user_markers(settings: Settings) -> None:
    pem, jwks, kid = _keypair()
    token = _sign(pem, _claims(sub="sa-triage", azp="triage-agent"), kid)

    context = build_identity_context(await _verifier(jwks).verify_token(token), settings)
    assert context.kind == "agent"
    assert context.agent is not None
    assert context.agent.agent_id == "agent:triage-agent"


async def test_on_behalf_of_is_preserved(settings: Settings) -> None:
    pem, jwks, kid = _keypair()
    token = _sign(
        pem,
        _claims(
            sub="sa-triage",
            azp="triage-agent",
            luban_principal_kind="agent",
            luban_on_behalf_of="user-1",
        ),
        kid,
    )

    context = build_identity_context(await _verifier(jwks).verify_token(token), settings)
    assert context.on_behalf_of == "user-1"


async def test_delegated_broker_token_resolves_a_distinct_agent_and_on_behalf_of(
    settings: Settings,
) -> None:
    """FR-S5-040/041: the AIOps identity-broker's delegated token (RFC 8693 ``act``)
    resolves to a distinct agent principal with the human on ``on_behalf_of``.

    The delegated token carries the human's ``groups``/``roles`` and the human as
    ``sub``, so without reading ``act`` it would mis-resolve as a human — losing
    the agent and the on-behalf-of.
    """
    pem, jwks, kid = _keypair()
    token = _sign(
        pem,
        _claims(
            sub="user-1",
            username="ada",
            groups=["luban-dev"],
            roles=["operator"],
            act={"sub": "agent-platform"},
        ),
        kid,
    )

    context = build_identity_context(await _verifier(jwks).verify_token(token), settings)

    assert context.kind == "agent"
    assert context.agent is not None
    assert context.agent.agent_id == "agent:agent-platform"
    assert context.on_behalf_of == "user-1"
    assert context.auth_method == "client_credentials"
    assert context.roles == ["operator"]
    assert context.display_name == "ada"


async def test_explicit_on_behalf_of_claim_wins_over_the_delegated_subject(
    settings: Settings,
) -> None:
    pem, jwks, kid = _keypair()
    token = _sign(
        pem,
        _claims(sub="user-1", act={"sub": "agent-platform"}, luban_on_behalf_of="user-7"),
        kid,
    )

    context = build_identity_context(await _verifier(jwks).verify_token(token), settings)
    assert context.on_behalf_of == "user-7"


async def test_grants_fall_back_to_settings_defaults(settings: Settings) -> None:
    pem, jwks, kid = _keypair()
    token = _sign(pem, _claims(groups=["luban-dev"]), kid)
    context = build_identity_context(await _verifier(jwks).verify_token(token), settings)
    assert context.tenant_grants == settings.default_tenants
    assert context.environments == settings.default_environments


async def test_token_signed_by_another_key_is_rejected() -> None:
    _, jwks, kid = _keypair()
    other_pem, _, _ = _keypair(kid=kid)
    token = _sign(other_pem, _claims(), kid)
    assert await _verifier(jwks).verify_token(token) is None


async def test_expired_token_is_rejected() -> None:
    pem, jwks, kid = _keypair()
    token = _sign(pem, _claims(exp=int(time.time()) - 10), kid)
    assert await _verifier(jwks).verify_token(token) is None


async def test_wrong_audience_is_rejected() -> None:
    pem, jwks, kid = _keypair()
    token = _sign(pem, _claims(aud="some-other-api"), kid)
    assert await _verifier(jwks).verify_token(token) is None


async def test_wrong_issuer_is_rejected() -> None:
    pem, jwks, kid = _keypair()
    token = _sign(pem, _claims(iss="https://evil.example/realms/snd"), kid)
    assert await _verifier(jwks).verify_token(token) is None


async def test_unknown_kid_is_rejected() -> None:
    pem, jwks, _ = _keypair()
    token = _sign(pem, _claims(), "some-other-kid")
    assert await _verifier(jwks).verify_token(token) is None


async def test_garbage_token_is_rejected() -> None:
    _, jwks, _ = _keypair()
    assert await _verifier(jwks).verify_token("not-a-jwt") is None


def _identity(**overrides) -> IdentityContext:
    base = {
        "subject": "user-1",
        "kind": "human",
        "tenant_grants": ["demo"],
        "environments": ["snd"],
        "clusters": ["snd"],
    }
    base.update(overrides)
    return IdentityContext(**base)


def _entry() -> CatalogEntry:
    return CatalogEntry(
        name="get_operation",
        kind="tool",
        title="Get operation",
        description="d",
        risk_tier="read_only",
        operation_kind="k8s_read",
        idempotent=True,
        tenant_scoped=True,
        environment_scope="any",
    )


def test_authorize_allows_within_scope() -> None:
    authorize(_identity(), Target(project="demo", environment="snd", cluster="snd"), _entry())


def test_authorize_is_a_noop_without_target() -> None:
    authorize(_identity(tenant_grants=[]), None, _entry())


def test_authorize_denies_unlisted_project() -> None:
    with pytest.raises(AuthorizationError, match="not authorized for project"):
        authorize(_identity(), Target(project="other"), _entry())


def test_authorize_denies_unlisted_environment() -> None:
    with pytest.raises(AuthorizationError, match="not authorized for environment"):
        authorize(_identity(), Target(environment="prd"), _entry())


def test_authorize_denies_unlisted_cluster() -> None:
    with pytest.raises(AuthorizationError, match="not authorized for cluster"):
        authorize(_identity(), Target(cluster="prd-cluster"), _entry())


def test_authorize_denies_when_grants_are_empty() -> None:
    with pytest.raises(AuthorizationError):
        authorize(_identity(tenant_grants=[]), Target(project="demo"), _entry())
