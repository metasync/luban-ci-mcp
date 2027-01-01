"""Capability runtime: policy, authorization, audit and tracing (AC-005 / T-S0-071)."""

from __future__ import annotations

import io
import json

import pytest

from luban_ci_mcp.capabilities import CapabilityNotFound
from luban_ci_mcp.contracts import IdentityContext, Target
from luban_ci_mcp.operations import MockOperationBackend, OperationNotFound
from luban_ci_mcp.policies import PolicyDecision


class _DenyPolicy:
    name = "deny-all"

    def decide(self, *, identity, tool, target):
        return PolicyDecision(outcome="deny", provider=self.name, reason="blocked by policy")


class _ApprovalPolicy:
    name = "approval"

    def decide(self, *, identity, tool, target):
        return PolicyDecision(outcome="require_approval", provider=self.name)


def _identity(**overrides) -> IdentityContext:
    base = {
        "subject": "dev",
        "kind": "service",
        "tenant_grants": ["demo"],
        "environments": ["snd"],
        "clusters": ["snd"],
    }
    base.update(overrides)
    return IdentityContext(**base)


def _events(stream: io.StringIO) -> list[dict]:
    return [json.loads(line) for line in stream.getvalue().splitlines() if line]


async def test_whoami_returns_identity(make_runtime) -> None:
    runtime = make_runtime()
    result = await runtime.call("whoami", _identity(), {})
    assert result["accepted"] is True
    assert result["result"]["subject"] == "dev"
    assert result["result"]["kind"] == "service"


async def test_get_operation_returns_schema_shaped_operation(make_runtime) -> None:
    backend = MockOperationBackend()
    operation = await backend.submit(
        tool="provision_app",
        target=Target(project="demo", environment="snd", cluster="snd"),
        steps=["prepare", "apply"],
    )
    runtime = make_runtime(backend=backend)

    result = await runtime.call("get_operation", _identity(), {"operation_id": operation.operation_id})
    assert result["accepted"] is True
    assert result["result"]["operation_id"] == operation.operation_id
    assert result["result"]["phase"] == "submitted"


async def test_unknown_capability_raises(make_runtime) -> None:
    with pytest.raises(CapabilityNotFound):
        await make_runtime().call("does_not_exist", _identity(), {})


async def test_policy_deny_short_circuits(make_runtime) -> None:
    result = await make_runtime(policy=_DenyPolicy()).call("whoami", _identity(), {})
    assert result["accepted"] is False
    assert result["denied_reason"] == "blocked by policy"


async def test_require_approval_holds_the_call_pending_an_approval(make_runtime) -> None:
    """FR-S5-030/031: ``require_approval`` holds the call; nothing is submitted."""
    result = await make_runtime(policy=_ApprovalPolicy()).call("whoami", _identity(), {})
    assert result["accepted"] is False
    assert result["approval"]["status"] == "pending"
    assert result["approval"]["tool"] == "whoami"


async def test_authorization_denies_operation_for_ungranted_tenant(make_runtime) -> None:
    backend = MockOperationBackend()
    operation = await backend.submit(
        tool="provision_app",
        target=Target(project="other-tenant"),
        steps=["prepare"],
    )
    runtime = make_runtime(backend=backend)

    result = await runtime.call("get_operation", _identity(), {"operation_id": operation.operation_id})
    assert result["accepted"] is False
    assert "not authorized" in result["denied_reason"]


async def test_operation_not_found_is_audited_and_reraises(make_runtime) -> None:
    stream = io.StringIO()
    runtime = make_runtime(stream=stream)

    with pytest.raises(OperationNotFound):
        await runtime.call("get_operation", _identity(), {"operation_id": "missing"})

    events = _events(stream)
    assert len(events) == 1
    assert events[0]["result_status"] == "error"
    assert events[0]["tool"] == "get_operation"


async def test_each_invocation_emits_exactly_one_audit_event_and_one_span(
    make_runtime, tracer_and_exporter
) -> None:
    tracer, exporter = tracer_and_exporter
    stream = io.StringIO()
    runtime = make_runtime(stream=stream, tracer=tracer)

    await runtime.call("whoami", _identity(), {})
    await runtime.call("whoami", _identity(), {})

    events = _events(stream)
    spans = exporter.get_finished_spans()
    assert len(events) == 2
    assert len(spans) == 2

    span_trace_ids = {format(span.get_span_context().trace_id, "032x") for span in spans}
    assert {event["trace_id"] for event in events} == span_trace_ids
    assert [span.name for span in spans] == ["mcp/whoami", "mcp/whoami"]


async def test_denial_is_audited_with_the_deny_decision(make_runtime, tracer_and_exporter) -> None:
    tracer, exporter = tracer_and_exporter
    stream = io.StringIO()
    runtime = make_runtime(policy=_DenyPolicy(), stream=stream, tracer=tracer)

    await runtime.call("whoami", _identity(), {})

    events = _events(stream)
    assert events[0]["result_status"] == "denied"
    assert events[0]["decision"]["outcome"] == "deny"
    assert len(exporter.get_finished_spans()) == 1
