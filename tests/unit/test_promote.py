"""The ``promote`` capability (FR-S3.5-010 … FR-S3.5-015).

Promotion rides the unchanged S2 submission path, so these tests prove plan/apply
parity, the bounded parameter set, the ``prd`` environment gate, idempotency and
attribution — all without a cluster.
"""

from __future__ import annotations

import io
import json

from luban_ci_mcp.config import Settings
from luban_ci_mcp.contracts import IdentityContext
from luban_ci_mcp.operations import ArgoOperationBackend, MockOperationBackend

TEMPLATE = "luban-promotion-template"
TARGET = {"project": "demo"}


def _identity(**overrides) -> IdentityContext:
    """A principal granted both sandbox and prod in the demo tenant."""
    base = {
        "subject": "dev",
        "kind": "service",
        "tenant_grants": ["demo"],
        "environments": ["snd", "prd"],
        "clusters": ["snd"],
    }
    base.update(overrides)
    return IdentityContext(**base)


def _events(stream: io.StringIO) -> list[dict]:
    return [json.loads(line) for line in stream.getvalue().splitlines() if line]


def _argo_backend(platform, settings: Settings) -> ArgoOperationBackend:
    return ArgoOperationBackend(client_for=lambda cluster: platform, settings=settings)


# -- plan surface ------------------------------------------------------------


async def test_promote_plan_targets_the_promotion_template(make_runtime, fake_platform) -> None:
    """FR-S3.5-010/011: bounded parameters, resolved namespace, no mutation."""
    platform = fake_platform()
    runtime = make_runtime(platform=platform)

    plan = (
        await runtime.call(
            "render_plan", _identity(), {"tool": "promote", "target": TARGET, "app_name": "api"}
        )
    )["result"]

    assert plan["tool"] == "promote"
    assert plan["template"] == TEMPLATE
    assert plan["namespace"] == "luban-ci"
    assert plan["cluster"] == "snd"
    assert plan["parameters"] == {
        "project_name": "demo",
        "app_name": "api",
        "git_organization": "",
        "git_provider": "azure",
    }
    # The template takes no environment parameter; the environment is *not* a
    # caller-supplied value (FR-S3.5-011).
    assert "environment" not in plan["parameters"]
    assert platform.calls == []


async def test_promote_plan_pins_the_environment_to_prd(make_runtime, fake_platform) -> None:
    """FR-S3.5-012: the effective environment is prd, reflected in the plan."""
    runtime = make_runtime(platform=fake_platform())

    plan = (
        await runtime.call(
            "render_plan", _identity(), {"tool": "promote", "target": TARGET, "app_name": "api"}
        )
    )["result"]

    assert plan["labels"]["luban.io/environment"] == "prd"
    assert plan["target"] == {"project": "demo", "environment": "prd"}


async def test_promote_dry_run_matches_the_plan_and_submits_nothing(
    make_runtime, fake_platform
) -> None:
    """FR-S3.5-015/AC-S3.5-008: dry_run equals render_plan; nothing is submitted."""
    platform = fake_platform()
    runtime = make_runtime(platform=platform)
    arguments = {"tool": "promote", "target": TARGET, "app_name": "api"}

    plan = (await runtime.call("render_plan", _identity(), arguments))["result"]
    dry = await runtime.call(
        "promote", _identity(), {"target": TARGET, "app_name": "api", "dry_run": True}
    )

    assert dry["accepted"] is True
    assert dry["result"] == plan
    assert platform.calls == []


async def test_promote_plan_is_deterministic(make_runtime, fake_platform) -> None:
    """FR-S3.5-015: identical inputs yield byte-identical plans."""
    runtime = make_runtime(platform=fake_platform())
    arguments = {"tool": "promote", "target": TARGET, "app_name": "api"}

    first = await runtime.call("render_plan", _identity(), arguments)
    second = await runtime.call("render_plan", _identity(), arguments)

    assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)


# -- submit surface ----------------------------------------------------------


async def test_promote_submits_and_returns_an_operation(make_runtime, fake_platform) -> None:
    """FR-S3.5-010: returns an Operation handle; the server mutates no Git."""
    runtime = make_runtime(backend=MockOperationBackend(), platform=fake_platform())

    result = await runtime.call("promote", _identity(), {"target": TARGET, "app_name": "api"})

    assert result["accepted"] is True
    operation = result["result"]
    assert operation["tool"] == "promote"
    assert operation["phase"] == "submitted"
    assert [step["name"] for step in operation["steps"]] == ["promote-snd-to-prd"]


async def test_promote_stamps_attribution_labels(
    make_runtime, fake_platform, settings: Settings
) -> None:
    """FR-S3.5-014/AC-S3.5-009: requested-by/on-behalf-of + prd env are stamped."""
    platform = fake_platform()
    runtime = make_runtime(backend=_argo_backend(platform, settings), platform=platform)

    await runtime.call(
        "promote",
        _identity(on_behalf_of="user-1"),
        {"target": TARGET, "app_name": "api"},
    )

    creates = [call for call in platform.calls if call[0] == "create_workflow"]
    assert len(creates) == 1
    # The promotion template is a ClusterWorkflowTemplate: the ref must be
    # cluster-scoped or Argo looks it up in the submit namespace and fails.
    assert creates[0][2]["spec"]["workflowTemplateRef"] == {
        "name": TEMPLATE,
        "clusterScope": True,
    }
    labels = creates[0][2]["metadata"]["labels"]
    assert labels["luban.io/requested-by"] == "dev"
    assert labels["luban.io/on-behalf-of"] == "user-1"
    assert labels["luban.io/tool"] == "promote"
    assert labels["luban.io/project"] == "demo"
    assert labels["luban.io/environment"] == "prd"


async def test_promote_is_idempotent_on_the_key(
    make_runtime, fake_platform, settings: Settings
) -> None:
    """FR-S3.5-014/AC-S3.5-009: a retry returns the same Operation, no second workflow."""
    platform = fake_platform()
    runtime = make_runtime(backend=_argo_backend(platform, settings), platform=platform)
    arguments = {"target": TARGET, "app_name": "api", "idempotency_key": "k1"}

    first = await runtime.call("promote", _identity(), arguments)
    second = await runtime.call("promote", _identity(), arguments)

    assert first["result"]["operation_id"] == second["result"]["operation_id"]
    creates = [call for call in platform.calls if call[0] == "create_workflow"]
    assert len(creates) == 1


# -- authorization -----------------------------------------------------------


async def test_promote_without_a_prd_grant_is_denied_and_audited(
    make_runtime, fake_platform
) -> None:
    """FR-S3.5-012/AC-S3.5-002: no prd grant → denied, audited, nothing submitted."""
    platform = fake_platform()
    stream = io.StringIO()
    runtime = make_runtime(platform=platform, stream=stream)

    result = await runtime.call(
        "promote", _identity(environments=["snd"]), {"target": TARGET, "app_name": "api"}
    )

    assert result["accepted"] is False
    assert "environment 'prd'" in result["denied_reason"]
    assert platform.calls == []
    events = _events(stream)
    assert len(events) == 1
    assert events[-1]["tool"] == "promote"
    assert events[-1]["result_status"] == "denied"
    assert events[-1]["risk_tier"] == "mutating_prod"
