"""Per-principal identity & mandatory attribution (FR-S3.5-050/051, AC-S3.5-007).

Every agent authenticates as a *distinct* ``agent:<name>`` principal, is keyed
and rate-limited independently, and every submission carries its own
``requested-by`` / ``on-behalf-of``. A submission that would lack attribution is
refused rather than submitted anonymously.
"""

from __future__ import annotations

import io
import json

from conftest import FakePlatformFactory
from mcp.server.auth.provider import AccessToken
from opentelemetry import trace

from luban_ci_mcp.capabilities import Runtime
from luban_ci_mcp.catalog import load_catalog
from luban_ci_mcp.contracts import AgentIdentity, IdentityContext
from luban_ci_mcp.identity import build_identity_context, principal_key
from luban_ci_mcp.observability import AuditEmitter
from luban_ci_mcp.operations import ArgoOperationBackend
from luban_ci_mcp.policies import AllowAllPolicy
from luban_ci_mcp.ratelimit import RateLimiter

TARGET = {"project": "demo"}
REQUESTED_BY = "luban.io/requested-by"
ON_BEHALF_OF = "luban.io/on-behalf-of"


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _agent(name: str, **overrides) -> IdentityContext:
    base = {
        "subject": f"service-account:{name}",
        "kind": "agent",
        "agent": AgentIdentity(agent_id=f"agent:{name}", name=name),
        "tenant_grants": ["demo"],
        "environments": ["snd", "prd"],
        "clusters": ["snd"],
    }
    base.update(overrides)
    return IdentityContext(**base)


def _runtime(settings, *, stream, limiter=None, platform=None) -> Runtime:
    return Runtime(
        settings=settings,
        catalog=load_catalog(settings.catalog_path, settings.schema_dir),
        backend=ArgoOperationBackend(client_for=lambda cluster: platform, settings=settings),
        policy=AllowAllPolicy(),
        audit=AuditEmitter("stderr", stream=stream),
        tracer=trace.get_tracer("luban-ci-mcp-tests"),
        limiter=limiter,
        platform_factory=FakePlatformFactory(home=platform) if platform is not None else None,
    )


def _events(stream: io.StringIO) -> list[dict]:
    return [json.loads(line) for line in stream.getvalue().splitlines() if line]


# --- the principal key (FR-S3.5-050) ---------------------------------------


def test_an_agent_is_keyed_by_its_distinct_agent_id() -> None:
    assert principal_key(_agent("alpha")) == "agent:alpha"
    assert principal_key(_agent("beta")) == "agent:beta"


def test_a_non_agent_is_keyed_by_its_subject() -> None:
    human = IdentityContext(subject="user-1", kind="human")
    assert principal_key(human) == "user-1"


def test_a_principal_with_neither_is_keyed_empty() -> None:
    assert principal_key(IdentityContext(subject="", kind="service")) == ""


# --- independent rate limiting (FR-S3.5-050, AC-S3.5-007) ------------------


async def test_two_agents_are_rate_limited_independently(settings, fake_platform) -> None:
    """AC-S3.5-007: one agent exhausting its limit does not throttle another."""
    platform = fake_platform()
    limiter = RateLimiter(window_seconds=60, max_requests=1, clock=_Clock())
    runtime = _runtime(settings, stream=io.StringIO(), limiter=limiter, platform=platform)

    alpha_first = await runtime.call("promote", _agent("alpha"), {"target": TARGET, "app_name": "a"})
    alpha_second = await runtime.call(
        "promote", _agent("alpha"), {"target": TARGET, "app_name": "a"}
    )
    beta_first = await runtime.call("promote", _agent("beta"), {"target": TARGET, "app_name": "b"})

    assert alpha_first["accepted"] is True
    assert alpha_second["accepted"] is False
    assert "rate limit exceeded" in alpha_second["denied_reason"]
    assert beta_first["accepted"] is True  # beta is keyed independently
    assert [call[0] for call in platform.calls].count("create_workflow") == 2


# --- mandatory attribution (FR-S3.5-051) -----------------------------------


async def test_an_unattributable_submission_is_refused(settings, fake_platform) -> None:
    """FR-S3.5-051: a principal with no ``requested-by`` is refused, not submitted."""
    stream = io.StringIO()
    platform = fake_platform()
    runtime = _runtime(settings, stream=stream, platform=platform)
    anonymous = IdentityContext(
        subject="",
        kind="service",
        tenant_grants=["demo"],
        environments=["snd", "prd"],
        clusters=["snd"],
    )

    result = await runtime.call("promote", anonymous, {"target": TARGET, "app_name": "api"})

    assert result["accepted"] is False
    assert "attribution" in result["error"]["message"]
    assert [call[0] for call in platform.calls].count("create_workflow") == 0


async def test_a_write_records_its_principal_and_attribution_labels(
    settings, fake_platform
) -> None:
    """FR-S3.5-050/051: the submission is attributed and the principal is audited."""
    stream = io.StringIO()
    platform = fake_platform()
    runtime = _runtime(settings, stream=stream, platform=platform)

    result = await runtime.call("promote", _agent("alpha"), {"target": TARGET, "app_name": "api"})

    assert result["accepted"] is True
    manifest = next(call[2] for call in platform.calls if call[0] == "create_workflow")
    labels = manifest["metadata"]["labels"]
    assert labels[REQUESTED_BY] == "agent:alpha"

    (event,) = _events(stream)
    assert event["principal"]["agent_id"] == "agent:alpha"
    assert event["principal"]["kind"] == "agent"


async def test_on_behalf_of_is_attributed_and_audited(settings, fake_platform) -> None:
    """FR-S3.5-051: an agent acting on behalf of a user carries both labels."""
    stream = io.StringIO()
    platform = fake_platform()
    runtime = _runtime(settings, stream=stream, platform=platform)
    identity = _agent("alpha", on_behalf_of="user-42")

    result = await runtime.call("promote", identity, {"target": TARGET, "app_name": "api"})

    assert result["accepted"] is True
    manifest = next(call[2] for call in platform.calls if call[0] == "create_workflow")
    labels = manifest["metadata"]["labels"]
    assert labels[REQUESTED_BY] == "agent:alpha"
    assert labels[ON_BEHALF_OF] == "user-42"

    (event,) = _events(stream)
    assert event["principal"]["on_behalf_of"] == "user-42"


# --- identity resolved from a delegated broker token (FR-S5-040/041) --------


def _delegated_broker_token(*, human: str, agent: str, **claim_overrides) -> AccessToken:
    """An AIOps identity-broker **delegated** token: ``sub`` is the human, the
    acting agent/service rides the RFC 8693 ``act`` claim, and the human's
    ``groups``/``roles`` are copied verbatim (no ``on_behalf_of`` claim)."""
    claims = {
        "sub": human,
        "username": "ada",
        "groups": ["luban-dev"],
        "roles": ["operator"],
        "act": {"sub": agent},
    }
    claims.update(claim_overrides)
    return AccessToken(
        token="brokered",
        client_id="",
        scopes=[],
        expires_at=None,
        subject=human,
        claims=claims,
    )


async def test_a_delegated_broker_token_is_attributed_to_the_agent_and_its_human(
    settings, fake_platform
) -> None:
    """FR-S5-040/041: an agent's delegated broker token resolves end-to-end to a
    distinct ``agent:<act.sub>`` principal whose submission is stamped
    ``requested-by`` and whose human is carried as ``on-behalf-of`` in both labels
    and the audit trail."""
    stream = io.StringIO()
    platform = fake_platform()
    runtime = _runtime(settings, stream=stream, platform=platform)
    identity = build_identity_context(
        _delegated_broker_token(
            human="user-42", agent="triage-agent", luban_environments=["snd", "prd"]
        ),
        settings,
    )

    assert principal_key(identity) == "agent:triage-agent"

    result = await runtime.call("promote", identity, {"target": TARGET, "app_name": "api"})

    assert result["accepted"] is True
    manifest = next(call[2] for call in platform.calls if call[0] == "create_workflow")
    labels = manifest["metadata"]["labels"]
    assert labels[REQUESTED_BY] == "agent:triage-agent"
    assert labels[ON_BEHALF_OF] == "user-42"

    (event,) = _events(stream)
    assert event["principal"]["agent_id"] == "agent:triage-agent"
    assert event["principal"]["on_behalf_of"] == "user-42"
