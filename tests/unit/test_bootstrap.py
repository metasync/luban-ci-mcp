"""The ``bootstrap_platform`` capability (FR-S3-020 … FR-S3-024, FR-S3-040).

Bootstrap rides the unchanged S2 submission path, so these tests prove plan/apply
parity, the bounded parameter set, idempotency, attribution labels and the
``platform:admin`` scope — all without a cluster.
"""

from __future__ import annotations

import io
import json

from luban_ci_mcp.config import Settings
from luban_ci_mcp.contracts import IdentityContext
from luban_ci_mcp.operations import ArgoOperationBackend

TEMPLATE = "luban-infra-setup-template"


def _admin_identity(**overrides) -> IdentityContext:
    base = {
        "subject": "operator",
        "kind": "human",
        "roles": ["platform:admin"],
        "tenant_grants": ["demo"],
        "environments": ["snd"],
        "clusters": ["snd"],
    }
    base.update(overrides)
    return IdentityContext(**base)


def _plain_identity(**overrides) -> IdentityContext:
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


def _argo_backend(platform, settings: Settings) -> ArgoOperationBackend:
    return ArgoOperationBackend(client_for=lambda cluster: platform, settings=settings)


# -- plan surface ------------------------------------------------------------


async def test_bootstrap_plan_targets_the_infra_template(make_runtime, fake_platform) -> None:
    """FR-S3-021/024: bounded parameters, resolved namespace, no mutation."""
    platform = fake_platform()
    runtime = make_runtime(platform=platform)

    plan = (
        await runtime.call(
            "render_plan", _admin_identity(), {"tool": "bootstrap_platform", "git_organization": "metasync"}
        )
    )["result"]

    assert plan["tool"] == "bootstrap_platform"
    assert plan["template"] == TEMPLATE
    assert plan["namespace"] == "luban-ci"
    assert plan["parameters"] == {
        "git_organization": "metasync",
        "git_provider": "azure",
        "project_name": "luban-infra",
    }
    assert plan["preconditions"] == []
    assert platform.calls == []


async def test_bootstrap_dry_run_matches_the_plan_and_submits_nothing(
    make_runtime, fake_platform
) -> None:
    """FR-S3-024/AC-S3-007: dry_run equals render_plan; nothing is submitted."""
    platform = fake_platform()
    runtime = make_runtime(platform=platform)
    arguments = {"tool": "bootstrap_platform", "git_organization": "metasync"}

    plan = (await runtime.call("render_plan", _admin_identity(), arguments))["result"]
    dry = await runtime.call(
        "bootstrap_platform", _admin_identity(), {"git_organization": "metasync", "dry_run": True}
    )

    assert dry["accepted"] is True
    assert dry["result"] == plan
    assert platform.calls == []


async def test_bootstrap_requires_a_git_organization(make_runtime, fake_platform) -> None:
    runtime = make_runtime(platform=fake_platform())

    result = await runtime.call("bootstrap_platform", _admin_identity(), {})

    assert result["accepted"] is False
    assert result["error"]["code"] == "scope_violation"


# -- submit surface ----------------------------------------------------------


async def test_bootstrap_submits_the_infra_template(make_runtime, fake_platform) -> None:
    """FR-S3-020: returns an Operation handle; the server creates no Git project."""
    runtime = make_runtime(platform=fake_platform())

    result = await runtime.call(
        "bootstrap_platform", _admin_identity(), {"git_organization": "metasync"}
    )

    assert result["accepted"] is True
    operation = result["result"]
    assert operation["tool"] == "bootstrap_platform"
    assert operation["phase"] == "submitted"
    assert [step["name"] for step in operation["steps"]] == [
        "init-ci-repo",
        "init-cd-repo",
        "write-status-marker",
    ]


async def test_bootstrap_stamps_attribution_labels(
    make_runtime, fake_platform, settings: Settings
) -> None:
    """FR-S3-020/AC-S3-009: requested-by and on-behalf-of are stamped server-side."""
    platform = fake_platform()
    runtime = make_runtime(backend=_argo_backend(platform, settings), platform=platform)

    await runtime.call(
        "bootstrap_platform",
        _admin_identity(on_behalf_of="user-1"),
        {"git_organization": "metasync"},
    )

    creates = [call for call in platform.calls if call[0] == "create_workflow"]
    assert len(creates) == 1
    labels = creates[0][2]["metadata"]["labels"]
    assert labels["luban.io/requested-by"] == "operator"
    assert labels["luban.io/on-behalf-of"] == "user-1"
    assert labels["luban.io/tool"] == "bootstrap_platform"


async def test_bootstrap_is_idempotent_on_the_key(
    make_runtime, fake_platform, settings: Settings
) -> None:
    """FR-S3-022/AC-S3-008: a retry returns the same Operation, no second workflow."""
    platform = fake_platform()
    runtime = make_runtime(backend=_argo_backend(platform, settings), platform=platform)
    arguments = {"git_organization": "metasync", "idempotency_key": "k1"}

    first = await runtime.call("bootstrap_platform", _admin_identity(), arguments)
    second = await runtime.call("bootstrap_platform", _admin_identity(), arguments)

    assert first["result"]["operation_id"] == second["result"]["operation_id"]
    creates = [call for call in platform.calls if call[0] == "create_workflow"]
    assert len(creates) == 1


# -- authorization -----------------------------------------------------------


async def test_bootstrap_without_platform_admin_is_denied_and_audited(
    make_runtime, fake_platform
) -> None:
    """FR-S3-040/AC-S3-005: the coarse platform:admin scope is required."""
    stream = io.StringIO()
    runtime = make_runtime(platform=fake_platform(), stream=stream)

    result = await runtime.call(
        "bootstrap_platform", _plain_identity(), {"git_organization": "metasync"}
    )

    assert result["accepted"] is False
    assert "platform:admin" in result["denied_reason"]
    events = _events(stream)
    assert events[-1]["tool"] == "bootstrap_platform"
    assert events[-1]["result_status"] == "denied"
