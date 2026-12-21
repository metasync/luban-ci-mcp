"""Audit hardening (FR-S3.5-060 … FR-S3.5-062, AC-S3.5-006).

Every invocation emits exactly one audit event — allow, deny, require_approval,
rate_limited or error — carrying the risk tier, decision provenance, an arguments
digest and the trace id. No secret is ever written; only the digest. An
operational event is correlated with its ``operation_id``, and a policy or
rate-limit denial carries none.
"""

from __future__ import annotations

import io
import json

from conftest import FakePlatformFactory
from opentelemetry import trace

from luban_ci_mcp.capabilities import Runtime
from luban_ci_mcp.catalog import load_catalog
from luban_ci_mcp.contracts import IdentityContext
from luban_ci_mcp.observability import AuditEmitter, arguments_digest
from luban_ci_mcp.operations import ArgoOperationBackend
from luban_ci_mcp.policies import AllowAllPolicy, LocalConfigPolicy
from luban_ci_mcp.ratelimit import RateLimiter

TARGET = {"project": "demo"}


def _identity(**overrides) -> IdentityContext:
    base = {
        "subject": "agent:promoter",
        "kind": "agent",
        "tenant_grants": ["demo"],
        "environments": ["snd", "prd"],
        "clusters": ["snd"],
    }
    base.update(overrides)
    return IdentityContext(**base)


def _runtime(settings, *, stream, policy=None, limiter=None, platform=None) -> Runtime:
    return Runtime(
        settings=settings,
        catalog=load_catalog(settings.catalog_path, settings.schema_dir),
        backend=ArgoOperationBackend(client_for=lambda cluster: platform, settings=settings),
        policy=policy or AllowAllPolicy(),
        audit=AuditEmitter("stderr", stream=stream),
        tracer=trace.get_tracer("luban-ci-mcp-tests"),
        limiter=limiter,
        platform_factory=FakePlatformFactory(home=platform) if platform is not None else None,
    )


def _events(stream: io.StringIO) -> list[dict]:
    return [json.loads(line) for line in stream.getvalue().splitlines() if line]


def _policy(default: str, **rule) -> LocalConfigPolicy:
    return LocalConfigPolicy.from_dict(
        {"policy_version": "test", "default_outcome": default, "rules": [rule]}
    )


# --- exactly one event per outcome (FR-S3.5-060) ---------------------------


async def test_one_event_for_an_allowed_read(settings) -> None:
    stream = io.StringIO()
    runtime = _runtime(settings, stream=stream)

    await runtime.call("whoami", _identity(), {})

    (event,) = _events(stream)
    assert event["result_status"] == "succeeded"
    assert event["risk_tier"] == "read_only"
    assert event["decision"]["provider"] == "allow-all"
    assert event["arguments_digest"]
    assert event["trace_id"]


async def test_one_event_for_a_policy_denial(settings) -> None:
    stream = io.StringIO()
    policy = _policy("allow", id="deny-promote", outcome="deny", match={"tools": ["promote"]})
    runtime = _runtime(settings, stream=stream, policy=policy)

    result = await runtime.call("promote", _identity(), {"target": TARGET, "app_name": "api"})

    assert result["accepted"] is False
    (event,) = _events(stream)
    assert event["result_status"] == "denied"
    assert event["decision"]["outcome"] == "deny"
    assert event["decision"]["matched_rule"] == "deny-promote"  # provenance
    assert event["risk_tier"] == "mutating_prod"


async def test_one_event_for_a_require_approval_denial(settings) -> None:
    stream = io.StringIO()
    policy = _policy(
        "allow",
        id="approve-promote",
        outcome="require_approval",
        match={"tools": ["promote"]},
        reason="promotion requires approval",
    )
    runtime = _runtime(settings, stream=stream, policy=policy)

    result = await runtime.call("promote", _identity(), {"target": TARGET, "app_name": "api"})

    assert result["accepted"] is False
    assert result["denied_reason"] == "promotion requires approval"
    (event,) = _events(stream)
    assert event["result_status"] == "denied"
    assert event["decision"]["matched_rule"] == "approve-promote"
    assert event["reason"] == "promotion requires approval"


async def test_one_event_for_a_rate_limited_denial(settings, fake_platform) -> None:
    stream = io.StringIO()
    platform = fake_platform()
    limiter = RateLimiter(window_seconds=60, max_requests=1, clock=lambda: 1000.0)
    runtime = _runtime(settings, stream=stream, limiter=limiter, platform=platform)

    await runtime.call("promote", _identity(), {"target": TARGET, "app_name": "api"})
    denied = await runtime.call("promote", _identity(), {"target": TARGET, "app_name": "api"})

    assert denied["accepted"] is False
    events = _events(stream)
    assert len(events) == 2  # exactly one per invocation
    assert events[1]["result_status"] == "rate_limited"
    assert "rate limit exceeded" in events[1]["reason"]


# --- no secrets, only a digest (FR-S3.5-061) -------------------------------


async def test_audit_records_only_a_digest_not_secret_values(settings) -> None:
    stream = io.StringIO()
    runtime = _runtime(settings, stream=stream)
    secret = "s3cr3t-token-value"
    arguments = {"project": "demo", "operator_token": secret}

    await runtime.call("whoami", _identity(), arguments)

    (event,) = _events(stream)
    assert secret not in json.dumps(event)
    assert event["arguments_digest"] == arguments_digest(arguments)


# --- operation correlation (FR-S3.5-062) -----------------------------------


async def test_operational_event_correlates_with_its_operation_id(
    settings, fake_platform
) -> None:
    stream = io.StringIO()
    runtime = _runtime(settings, stream=stream, platform=fake_platform())

    result = await runtime.call("promote", _identity(), {"target": TARGET, "app_name": "api"})

    operation_id = result["result"]["operation_id"]
    (event,) = _events(stream)
    assert event["operation_id"] == operation_id


async def test_a_policy_denial_carries_no_operation_id(settings) -> None:
    stream = io.StringIO()
    policy = _policy("deny", id="deny-all", outcome="deny", match={})
    runtime = _runtime(settings, stream=stream, policy=policy)

    await runtime.call("promote", _identity(), {"target": TARGET, "app_name": "api"})

    (event,) = _events(stream)
    assert "operation_id" not in event


async def test_a_rate_limit_denial_carries_no_operation_id(settings, fake_platform) -> None:
    stream = io.StringIO()
    limiter = RateLimiter(window_seconds=60, max_requests=1, clock=lambda: 1000.0)
    runtime = _runtime(
        settings, stream=stream, limiter=limiter, platform=fake_platform()
    )

    await runtime.call("promote", _identity(), {"target": TARGET, "app_name": "api"})
    await runtime.call("promote", _identity(), {"target": TARGET, "app_name": "api"})

    events = _events(stream)
    assert events[0]["operation_id"]  # succeeded → correlated
    assert "operation_id" not in events[1]  # rate_limited → none
