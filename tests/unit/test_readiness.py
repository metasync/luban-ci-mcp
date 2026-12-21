"""Platform readiness resolution and the project-write precondition (S3).

Exercised against the in-memory ``PlatformClient`` so marker-first resolution,
the workflow-history fallback, the fail-fast precondition and its never-over-block
guarantee are all proven without a cluster (FR-S3-010 … FR-S3-032).
"""

from __future__ import annotations

import io
import json

import pytest

from luban_ci_mcp.contracts import IdentityContext
from luban_ci_mcp.operations import TOOL_LABEL, MockOperationBackend
from luban_ci_mcp.platform import RBACDenied, parse_cluster_registry
from luban_ci_mcp.readiness import (
    BOOTSTRAP_TOOL,
    PLATFORM_NOT_BOOTSTRAPPED,
    PlatformNotBootstrapped,
    require_platform_ready,
    resolve_platform_status,
)

TARGET = {"project": "demo", "environment": "snd", "cluster": "snd"}
MARKER = ("luban-ci", "luban-platform-status")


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


def _bootstrap_workflow(phase: str) -> dict:
    return {
        "metadata": {"name": "bootstrap-run-1", "labels": {TOOL_LABEL: BOOTSTRAP_TOOL}},
        "status": {"phase": phase},
    }


class _UnreadableClient:
    """A client whose status reads always fail (an outage, not an absent marker)."""

    def get_configmap(self, namespace: str, name: str) -> dict:
        raise RBACDenied("cannot read the status marker")

    def list_workflows(self, namespace: str, *, label_selector: str | None = None) -> list:
        raise RBACDenied("cannot list workflows")

    def cluster_registry(self) -> dict:
        return parse_cluster_registry({"snd": "https://snd.example"})


class _RecordingBackend(MockOperationBackend):
    """A mock backend that counts ``submit`` calls so 'submitted nothing' is provable."""

    def __init__(self) -> None:
        super().__init__()
        self.submits = 0

    async def submit(self, **kwargs):  # noqa: ANN003
        self.submits += 1
        return await super().submit(**kwargs)


# -- resolution --------------------------------------------------------------


def test_marker_present_is_authoritative(make_runtime, bootstrapped_platform) -> None:
    """FR-S3-011: a present marker resolves to true/authoritative with its data."""
    runtime = make_runtime(platform=bootstrapped_platform())

    status = resolve_platform_status(runtime)

    assert status.bootstrapped is True
    assert status.source == "marker"
    assert status.confidence == "authoritative"
    assert status.git_organization == "metasync"
    assert status.infra_ci_repo == "luban-infra-ci"
    assert status.infra_cd_repo == "luban-infra-cd"
    assert status.bootstrapped_at is not None


def test_history_fallback_reports_heuristic_true(make_runtime, fake_platform) -> None:
    """FR-S3-011: without a marker, a succeeded bootstrap workflow is heuristic-true."""
    platform = fake_platform(workflows={"luban-ci": [_bootstrap_workflow("Succeeded")]})
    runtime = make_runtime(platform=platform)

    status = resolve_platform_status(runtime)

    assert status.bootstrapped is True
    assert status.source == "workflow_history"
    assert status.confidence == "heuristic"


def test_inconclusive_state_resolves_to_false(make_runtime, fake_platform) -> None:
    """FR-S3-011/AC-S3-001: no marker and no succeeded bootstrap → false, never silent-true."""
    platform = fake_platform(workflows={"luban-ci": [_bootstrap_workflow("Running")]})
    runtime = make_runtime(platform=platform)

    status = resolve_platform_status(runtime)

    assert status.bootstrapped is False
    assert status.source == "workflow_history"
    assert status.confidence == "heuristic"


def test_history_ignores_a_workflow_that_has_not_succeeded(make_runtime, fake_platform) -> None:
    platform = fake_platform(
        workflows={"luban-ci": [_bootstrap_workflow("Failed"), _bootstrap_workflow("Running")]}
    )
    runtime = make_runtime(platform=platform)

    assert resolve_platform_status(runtime).bootstrapped is False


# -- capability surface ------------------------------------------------------


async def test_platform_status_capability_is_deterministic(make_runtime, fake_platform) -> None:
    """FR-S3-010/012: the payload is bounded and identical for identical state."""
    runtime = make_runtime(platform=fake_platform())

    first = await runtime.call("platform_status", _identity(), {})
    second = await runtime.call("platform_status", _identity(), {})

    assert first["accepted"] is True
    assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)
    assert first["result"] == {
        "bootstrapped": False,
        "source": "workflow_history",
        "confidence": "heuristic",
    }


# -- precondition ------------------------------------------------------------


def test_require_platform_ready_raises_on_conclusive_false(make_runtime, fake_platform) -> None:
    """FR-S3-030: a conclusive not-bootstrapped state blocks, naming the tool."""
    runtime = make_runtime(platform=fake_platform())

    with pytest.raises(PlatformNotBootstrapped) as exc:
        require_platform_ready(runtime, "setup_project")

    assert exc.value.code == PLATFORM_NOT_BOOTSTRAPPED
    assert "bootstrap_platform" in str(exc.value)


def test_require_platform_ready_proceeds_when_unreadable(make_runtime) -> None:
    """FR-S3-031: an unreadable signal never over-blocks — it advises and proceeds."""
    runtime = make_runtime(platform=_UnreadableClient())

    require_platform_ready(runtime, "setup_project")  # does not raise


async def test_setup_project_before_bootstrap_submits_nothing(make_runtime, fake_platform) -> None:
    """AC-S3-004/FR-S3-030: the apply path fails fast and records no submit."""
    backend = _RecordingBackend()
    runtime = make_runtime(backend=backend, platform=fake_platform())

    result = await runtime.call("setup_project", _identity(), {"target": TARGET})

    assert result["accepted"] is False
    assert result["error"]["code"] == PLATFORM_NOT_BOOTSTRAPPED
    assert BOOTSTRAP_TOOL in result["error"]["message"]
    assert backend.submits == 0


async def test_setup_project_after_bootstrap_proceeds(make_runtime, bootstrapped_platform) -> None:
    backend = _RecordingBackend()
    runtime = make_runtime(backend=backend, platform=bootstrapped_platform())

    result = await runtime.call("setup_project", _identity(), {"target": TARGET})

    assert result["accepted"] is True
    assert backend.submits == 1


async def test_heuristic_readiness_proceeds_with_an_audit_advisory(
    make_runtime, fake_platform
) -> None:
    """FR-S3-031: heuristic-true proceeds and annotates the audit event."""
    stream = io.StringIO()
    backend = _RecordingBackend()
    platform = fake_platform(workflows={"luban-ci": [_bootstrap_workflow("Succeeded")]})
    runtime = make_runtime(backend=backend, platform=platform, stream=stream)

    result = await runtime.call("setup_project", _identity(), {"target": TARGET})

    assert result["accepted"] is True
    assert backend.submits == 1
    events = _events(stream)
    assert events[-1]["advisory"] is not None


async def test_render_plan_declares_the_precondition_without_a_cluster_call(
    make_runtime, fake_platform
) -> None:
    """FR-S3-032/AC-S3-007: the plan surfaces the precondition, needs no readiness probe."""
    platform = fake_platform()
    runtime = make_runtime(platform=platform)

    plan = (
        await runtime.call(
            "render_plan", _identity(), {"tool": "setup_project", "target": {"project": "demo"}}
        )
    )["result"]

    preconditions = plan["preconditions"]
    assert [p["name"] for p in preconditions] == ["platform_bootstrapped"]
    assert preconditions[0]["enforced"] is True
    assert BOOTSTRAP_TOOL in preconditions[0]["remedy"]
    assert platform.calls == []
