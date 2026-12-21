"""The Argo-backed operation backend (FR-S2-010 … FR-S2-015 / T-S2-001 … T-S2-004).

Exercised against the in-memory ``PlatformClient`` so phase mapping, idempotency,
per-step progress, cancellation and links are proven without a cluster.
"""

from __future__ import annotations

import pytest

from luban_ci_mcp.config import Settings
from luban_ci_mcp.contracts import Target
from luban_ci_mcp.operations import ArgoOperationBackend, OperationBackend, WorkflowSubmission


def _settings(**overrides) -> Settings:
    base = {
        "audit_sink": "none",
        "default_tenants": ["demo"],
        "default_environments": ["snd"],
        "default_clusters": ["snd"],
        "operation_backend": "argo",
    }
    base.update(overrides)
    return Settings(**base)


def _backend(platform, settings: Settings | None = None) -> ArgoOperationBackend:
    return ArgoOperationBackend(
        client_for=lambda cluster: platform, settings=settings or _settings()
    )


def _submission(**overrides) -> WorkflowSubmission:
    base = {
        "tool": "setup_project",
        "template": "luban-project-setup-template",
        "namespace": "luban-ci",
        "parameters": {"project_name": "demo", "environments": '["snd", "prd"]'},
        "labels": {"luban.io/tool": "setup_project", "luban.io/requested-by": "dev"},
    }
    base.update(overrides)
    return WorkflowSubmission(**base)


def _workflow(
    name: str,
    *,
    phase: str = "Running",
    nodes: dict | None = None,
    message: str | None = None,
    labels: dict | None = None,
) -> dict:
    status: dict = {"phase": phase}
    if nodes is not None:
        status["nodes"] = nodes
    if message is not None:
        status["message"] = message
    return {
        "metadata": {"name": name, "namespace": "luban-ci", "labels": labels or {}},
        "status": status,
    }


def test_backend_satisfies_the_protocol(fake_platform) -> None:
    assert isinstance(_backend(fake_platform()), OperationBackend)


async def test_submit_creates_a_workflow_template_ref(fake_platform) -> None:
    platform = fake_platform()
    backend = _backend(platform)

    operation = await backend.submit(
        tool="setup_project", target=None, steps=["a"], submission=_submission()
    )

    creates = [call for call in platform.calls if call[0] == "create_workflow"]
    assert len(creates) == 1
    namespace, manifest = creates[0][1], creates[0][2]
    assert namespace == "luban-ci"
    assert manifest["spec"]["workflowTemplateRef"]["name"] == "luban-project-setup-template"
    # A namespaced WorkflowTemplate must not be marked cluster-scoped.
    assert "clusterScope" not in manifest["spec"]["workflowTemplateRef"]
    assert manifest["metadata"]["labels"]["luban.io/requested-by"] == "dev"
    params = manifest["spec"]["arguments"]["parameters"]
    assert params == [
        {"name": "environments", "value": '["snd", "prd"]'},
        {"name": "project_name", "value": "demo"},
    ]
    assert operation.tool == "setup_project"
    assert operation.phase == "submitted"
    assert operation.operation_id == "setup-project-00001"


async def test_submit_marks_a_cluster_scoped_template_ref(fake_platform) -> None:
    """A ClusterWorkflowTemplate ref must carry ``clusterScope`` (Argo resolves it
    cluster-wide only when set)."""
    platform = fake_platform()
    backend = _backend(platform)

    await backend.submit(
        tool="promote",
        target=None,
        steps=["promote-snd-to-prd"],
        submission=_submission(
            tool="promote",
            template="luban-promotion-template",
            cluster_scope=True,
            labels={"luban.io/tool": "promote", "luban.io/requested-by": "dev"},
        ),
    )

    creates = [call for call in platform.calls if call[0] == "create_workflow"]
    ref = creates[0][2]["spec"]["workflowTemplateRef"]
    assert ref == {"name": "luban-promotion-template", "clusterScope": True}


async def test_submit_is_idempotent_on_the_key(fake_platform) -> None:
    """FR-S2-012/AC-S2-003: a retry returns the same Operation, no second workflow."""
    platform = fake_platform()
    backend = _backend(platform)
    submission = _submission(
        labels={"luban.io/tool": "setup_project", "luban.io/idempotency-key": "k1"}
    )

    first = await backend.submit(tool="setup_project", target=None, steps=["a"], submission=submission)
    second = await backend.submit(tool="setup_project", target=None, steps=["a"], submission=submission)

    assert first.operation_id == second.operation_id
    creates = [call for call in platform.calls if call[0] == "create_workflow"]
    assert len(creates) == 1


async def test_submit_idempotency_is_scoped_by_tool(fake_platform) -> None:
    """FR-S2-012: a key reused across tools must not return a mismatched Operation."""
    platform = fake_platform()
    backend = _backend(platform)
    project = _submission(
        labels={"luban.io/tool": "setup_project", "luban.io/idempotency-key": "k1"}
    )
    app = _submission(
        tool="setup_python_app",
        labels={"luban.io/tool": "setup_python_app", "luban.io/idempotency-key": "k1"},
    )

    await backend.submit(tool="setup_project", target=None, steps=["a"], submission=project)
    second = await backend.submit(
        tool="setup_python_app", target=None, steps=["a"], submission=app
    )

    creates = [call for call in platform.calls if call[0] == "create_workflow"]
    assert len(creates) == 2
    assert second.tool == "setup_python_app"


@pytest.mark.parametrize(
    ("phase", "expected"),
    [
        ("Pending", "submitted"),
        ("", "submitted"),
        ("Running", "running"),
        ("Succeeded", "succeeded"),
        ("Failed", "failed"),
        ("Error", "failed"),
    ],
)
async def test_poll_maps_the_workflow_phase(fake_platform, phase, expected) -> None:
    platform = fake_platform(workflows={"luban-ci": [_workflow("run-1", phase=phase)]})
    backend = _backend(platform)

    operation = await backend.poll("run-1")

    assert operation.phase == expected


async def test_poll_reports_partial_when_some_nodes_succeeded(fake_platform) -> None:
    nodes = {
        "run-1-1": {"id": "run-1-1", "displayName": "prepare", "phase": "Succeeded"},
        "run-1-2": {"id": "run-1-2", "displayName": "apply", "phase": "Failed"},
    }
    platform = fake_platform(
        workflows={"luban-ci": [_workflow("run-1", phase="Failed", nodes=nodes)]}
    )
    backend = _backend(platform)

    operation = await backend.poll("run-1")

    assert operation.phase == "partial"
    assert [step.name for step in operation.steps] == ["prepare", "apply"]
    assert [step.phase for step in operation.steps] == ["succeeded", "failed"]


async def test_terminated_workflow_maps_to_cancelled(fake_platform) -> None:
    platform = fake_platform(
        workflows={
            "luban-ci": [_workflow("run-1", phase="Failed", message="workflow terminated")]
        }
    )
    backend = _backend(platform)

    assert (await backend.poll("run-1")).phase == "cancelled"


async def test_cancel_terminates_and_reports_cancelled(fake_platform) -> None:
    platform = fake_platform()
    backend = _backend(platform)
    submitted = await backend.submit(
        tool="setup_project", target=None, steps=["a"], submission=_submission()
    )

    cancelled = await backend.cancel(submitted.operation_id)

    assert any(call[0] == "terminate_workflow" for call in platform.calls)
    assert cancelled.phase == "cancelled"


async def test_result_and_poll_agree(fake_platform) -> None:
    platform = fake_platform(
        workflows={"luban-ci": [_workflow("run-1", phase="Succeeded")]}
    )
    backend = _backend(platform)

    assert (await backend.result("run-1")).phase == (await backend.poll("run-1")).phase


async def test_links_are_built_from_configuration(fake_platform) -> None:
    platform = fake_platform(
        workflows={"luban-ci": [_workflow("run-1", phase="Succeeded")]}
    )
    settings = _settings(workflow_ui_base_url="https://argo.example")
    backend = _backend(platform, settings)

    operation = await backend.poll("run-1")

    assert operation.links is not None
    assert operation.links.workflow_url == "https://argo.example/workflows/luban-ci/run-1"
    assert operation.links.logs_url == "https://argo.example/workflows/luban-ci/run-1?tab=logs"


async def test_target_is_reconstructed_from_labels(fake_platform) -> None:
    platform = fake_platform(
        workflows={
            "luban-ci": [
                _workflow(
                    "run-1",
                    phase="Succeeded",
                    labels={
                        "luban.io/project": "demo",
                        "luban.io/environment": "snd",
                        "luban.io/cluster": "prd",
                    },
                )
            ]
        }
    )
    backend = _backend(platform)

    operation = await backend.poll("run-1")

    # The resolved cluster is reconstructible from the workflow alone (FR-S4-040).
    assert operation.target == Target(project="demo", environment="snd", cluster="prd")
