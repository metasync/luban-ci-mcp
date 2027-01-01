"""The approval path (S5, FR-S5-030 … FR-S5-034, AC-S5-003).

A ``require_approval`` decision **holds** the call behind a distinct ``Approval``
handle and submits nothing until the approval is granted. The handle is managed
by an ``ApprovalProvider`` — the self-contained ``in-memory`` provider (the
default) or one mediated by the AIOps ``policy-center``.
"""

from __future__ import annotations

import io
import json
import urllib.error
from datetime import timedelta

import pytest

from luban_ci_mcp.approvals import (
    ApprovalError,
    InMemoryApprovalProvider,
    PolicyCenterApprovalProvider,
)
from luban_ci_mcp.contracts import IdentityContext, Target, utcnow
from luban_ci_mcp.operations import ArgoOperationBackend
from luban_ci_mcp.policies import PolicyDecision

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


class _RequireApprovalPolicy:
    name = "test-approvals"

    def decide(self, *, identity, tool, target):
        return PolicyDecision(
            outcome="require_approval",
            provider=self.name,
            reason="promotion requires approval",
        )


def _events(stream: io.StringIO) -> list[dict]:
    return [json.loads(line) for line in stream.getvalue().splitlines() if line]


# --- the in-memory provider -------------------------------------------------


def test_a_request_creates_a_pending_handle() -> None:
    provider = InMemoryApprovalProvider()

    approval = provider.request(
        tool="promote", requested_by="agent:promoter", idempotency_key="k", reason="why"
    )

    assert approval.status == "pending"
    assert approval.approval_id == "approval-000001"
    assert approval.tool == "promote"
    assert approval.requested_by == "agent:promoter"
    assert approval.reason == "why"
    assert approval.expires_at is not None


def test_a_repeat_request_returns_the_same_handle() -> None:
    """FR-S5-031 / §8 decision 11: a retry dedupes to one pending approval."""
    provider = InMemoryApprovalProvider()

    first = provider.request(tool="promote", requested_by="agent:x", idempotency_key="k")
    second = provider.request(tool="promote", requested_by="agent:x", idempotency_key="k")

    assert second is first
    assert second.approval_id == first.approval_id


def test_decide_grants_and_records_the_approver() -> None:
    provider = InMemoryApprovalProvider()
    approval = provider.request(tool="promote", requested_by="agent:x", idempotency_key="k")

    decided = provider.decide(
        approval.approval_id, approved=True, approver="human:ada", reason="looks good"
    )

    assert decided.status == "approved"
    assert decided.approver == "human:ada"
    assert decided.reason == "looks good"
    assert decided.decided_at is not None


def test_decide_denies_and_records_the_reason() -> None:
    provider = InMemoryApprovalProvider()
    approval = provider.request(tool="promote", requested_by="agent:x", idempotency_key="k")

    decided = provider.decide(
        approval.approval_id, approved=False, approver="human:ada", reason="not today"
    )

    assert decided.status == "denied"
    assert decided.reason == "not today"


def test_an_unknown_approval_cannot_be_decided() -> None:
    provider = InMemoryApprovalProvider()
    with pytest.raises(ApprovalError):
        provider.decide("approval-999999", approved=True, approver="human:ada")


def test_a_settled_approval_cannot_be_decided_again() -> None:
    provider = InMemoryApprovalProvider()
    approval = provider.request(tool="promote", requested_by="agent:x", idempotency_key="k")
    provider.decide(approval.approval_id, approved=True, approver="human:ada")

    with pytest.raises(ApprovalError):
        provider.decide(approval.approval_id, approved=True, approver="human:bob")


def test_a_pending_approval_expires_once_its_ttl_elapses() -> None:
    """FR-S5-032: an un-granted approval expires rather than granting silently."""
    provider = InMemoryApprovalProvider(ttl_seconds=3600)
    approval = provider.request(tool="promote", requested_by="agent:x", idempotency_key="k")
    approval.expires_at = utcnow() - timedelta(seconds=1)  # fast-forward past the TTL

    assert provider.get(approval.approval_id).status == "expired"


# --- the policy-center provider ---------------------------------------------


def test_the_policy_center_provider_posts_and_parses_the_handle() -> None:
    calls: list[tuple] = []

    def http(method, url, payload):
        calls.append((method, url, payload))
        return {
            "approval_id": "ap-1",
            "status": "pending",
            "tool": "promote",
            "requested_by": "agent:x",
            "created_at": "2026-12-26T00:00:00Z",
        }

    provider = PolicyCenterApprovalProvider(endpoint="http://policy-center", http=http)

    handle = provider.request(
        tool="promote",
        target=Target(project="demo", environment="prd"),
        requested_by="agent:x",
        idempotency_key="k",
    )

    assert handle.approval_id == "ap-1"
    assert calls[0][0] == "POST"
    assert calls[0][1] == "http://policy-center/approvals"
    assert calls[0][2]["idempotency_key"] == "k"


def test_the_policy_center_provider_looks_a_handle_up() -> None:
    def http(method, url, payload):
        assert method == "GET"
        return {
            "approval_id": "ap-1",
            "status": "approved",
            "tool": "promote",
            "requested_by": "agent:x",
            "created_at": "2026-12-26T00:00:00Z",
        }

    provider = PolicyCenterApprovalProvider(endpoint="http://policy-center", http=http)

    handle = provider.get("ap-1")

    assert handle.status == "approved"


def test_the_policy_center_provider_fails_closed_on_a_transport_error() -> None:
    """A transport failure is normalized to ``ApprovalError`` (fail-closed)."""

    def http(method, url, payload):
        raise urllib.error.URLError("connection refused")

    provider = PolicyCenterApprovalProvider(endpoint="http://policy-center", http=http)

    with pytest.raises(ApprovalError):
        provider.request(tool="promote", requested_by="agent:x", idempotency_key="k")


def test_the_policy_center_provider_fails_closed_on_a_malformed_handle() -> None:
    """A response that does not match the handle schema is ``ApprovalError``."""

    def http(method, url, payload):
        return {"approval_id": "ap-1"}  # missing required fields

    provider = PolicyCenterApprovalProvider(endpoint="http://policy-center", http=http)

    with pytest.raises(ApprovalError):
        provider.get("ap-1")


def test_the_policy_center_provider_lookup_fails_closed() -> None:
    """The lookup path is guarded too (it sits outside the request guard)."""

    def http(method, url, payload):
        raise urllib.error.URLError("timed out")

    provider = PolicyCenterApprovalProvider(endpoint="http://policy-center", http=http)

    with pytest.raises(ApprovalError):
        provider.get("ap-1")


# --- the pipeline holds, grants and settles (FR-S5-030 … FR-S5-034) ---------


def _argo_runtime(make_runtime, settings, platform, *, stream):
    """A runtime whose backend actually submits (via ``platform.create_workflow``).

    The default mock backend never touches the platform, so a submission would be
    unobservable; the Argo-backed backend makes "nothing is submitted until grant"
    a real assertion (mirrors ``test_audit``).
    """
    return make_runtime(
        policy=_RequireApprovalPolicy(),
        stream=stream,
        platform=platform,
        settings=settings,
        backend=ArgoOperationBackend(client_for=lambda cluster: platform, settings=settings),
    )


async def test_a_required_approval_holds_the_call_and_submits_nothing(
    make_runtime, settings, fake_platform
) -> None:
    platform = fake_platform()
    stream = io.StringIO()
    runtime = _argo_runtime(make_runtime, settings, platform, stream=stream)

    result = await runtime.call("promote", _identity(), {"target": TARGET, "app_name": "api"})

    assert result["accepted"] is False
    assert result["approval"]["status"] == "pending"
    # Nothing was submitted: the backing operation is created only post-grant.
    assert all(call[0] != "create_workflow" for call in platform.calls)
    (event,) = _events(stream)
    assert event["result_status"] == "approval_pending"
    assert event["approval_id"] == result["approval"]["approval_id"]


async def test_a_repeat_hold_returns_the_same_approval(make_runtime, fake_platform) -> None:
    runtime = make_runtime(policy=_RequireApprovalPolicy(), platform=fake_platform())
    args = {"target": TARGET, "app_name": "api"}

    first = await runtime.call("promote", _identity(), args)
    second = await runtime.call("promote", _identity(), args)

    assert second["approval"]["approval_id"] == first["approval"]["approval_id"]


async def test_a_granted_approval_lets_the_call_proceed(
    make_runtime, settings, fake_platform
) -> None:
    platform = fake_platform()
    stream = io.StringIO()
    runtime = _argo_runtime(make_runtime, settings, platform, stream=stream)
    args = {"target": TARGET, "app_name": "api"}

    held = await runtime.call("promote", _identity(), args)
    approval_id = held["approval"]["approval_id"]
    runtime.approvals.decide(approval_id, approved=True, approver="human:ada")

    granted = await runtime.call("promote", _identity(), args)

    assert granted["accepted"] is True
    assert granted["result"]["operation_id"]
    assert any(call[0] == "create_workflow" for call in platform.calls)
    events = _events(stream)
    assert events[0]["result_status"] == "approval_pending"
    assert events[1]["result_status"] == "succeeded"
    assert events[1]["approval_id"] == approval_id
    assert "approval" in events[1]["reason"]


async def test_a_denied_approval_denies_the_call(
    make_runtime, settings, fake_platform
) -> None:
    platform = fake_platform()
    stream = io.StringIO()
    runtime = _argo_runtime(make_runtime, settings, platform, stream=stream)
    args = {"target": TARGET, "app_name": "api"}

    held = await runtime.call("promote", _identity(), args)
    approval_id = held["approval"]["approval_id"]
    runtime.approvals.decide(
        approval_id, approved=False, approver="human:ada", reason="not today"
    )

    denied = await runtime.call("promote", _identity(), args)

    assert denied["accepted"] is False
    assert denied["denied_reason"] == "not today"
    assert all(call[0] != "create_workflow" for call in platform.calls)
    events = _events(stream)
    assert events[1]["result_status"] == "denied"
    assert events[1]["approval_id"] == approval_id


async def test_an_expired_approval_denies_the_call(
    make_runtime, settings, fake_platform
) -> None:
    platform = fake_platform()
    stream = io.StringIO()
    runtime = _argo_runtime(make_runtime, settings, platform, stream=stream)
    args = {"target": TARGET, "app_name": "api"}

    held = await runtime.call("promote", _identity(), args)
    approval_id = held["approval"]["approval_id"]
    # Fast-forward the handle past its TTL without granting it.
    runtime.approvals.get(approval_id).expires_at = utcnow() - timedelta(seconds=1)

    expired = await runtime.call("promote", _identity(), args)

    assert expired["accepted"] is False
    assert all(call[0] != "create_workflow" for call in platform.calls)
    events = _events(stream)
    assert events[1]["result_status"] == "denied"
    assert events[1]["approval_id"] == approval_id


class _UnreachableApprovalProvider:
    """An ``ApprovalProvider`` whose transport is down (policy-center unreachable)."""

    name = "policy-center"

    def request(self, **kwargs):
        raise ApprovalError("policy-center approval create failed: unreachable")

    def get(self, approval_id):
        raise ApprovalError("policy-center approval lookup failed: unreachable")


async def test_an_unreachable_approval_provider_denies_the_call(
    make_runtime, settings, fake_platform
) -> None:
    """FR-S5-030: a provider that cannot be reached fails closed — nothing submits."""
    platform = fake_platform()
    stream = io.StringIO()
    runtime = make_runtime(
        policy=_RequireApprovalPolicy(),
        stream=stream,
        platform=platform,
        settings=settings,
        backend=ArgoOperationBackend(client_for=lambda cluster: platform, settings=settings),
        approvals=_UnreachableApprovalProvider(),
    )

    result = await runtime.call("promote", _identity(), {"target": TARGET, "app_name": "api"})

    assert result["accepted"] is False
    assert "approval unavailable" in result["denied_reason"]
    assert all(call[0] != "create_workflow" for call in platform.calls)
    (event,) = _events(stream)
    assert event["result_status"] == "denied"
