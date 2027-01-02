"""Write capabilities and the shared plan/apply renderer (FR-S2-030 … FR-S2-041).

Every write is driven through ``Runtime.call`` against the mock backend and an
in-memory ``PlatformClient``, so plan/apply parity, attribution, idempotency
surface, tenant isolation and the no-shell-out guarantee are exercised exactly as
they are in production — without a cluster.
"""

from __future__ import annotations

import io
import json
import os
import subprocess

import pytest

from luban_ci_mcp.contracts import IdentityContext
from luban_ci_mcp.operations import MockOperationBackend
from luban_ci_mcp.writes import derived_idempotency_key

TARGET = {"project": "demo", "environment": "snd", "cluster": "snd"}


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


# -- plan surface ------------------------------------------------------------


async def test_render_plan_returns_the_submission_without_a_workflow_call(
    make_runtime, fake_platform
) -> None:
    """FR-S2-030: in-process plan; no workflow submission, no mutation."""
    platform = fake_platform()
    runtime = make_runtime(platform=platform)

    result = await runtime.call(
        "render_plan", _identity(), {"tool": "setup_project", "target": {"project": "demo"}}
    )

    assert result["accepted"] is True
    plan = result["result"]
    assert plan["tool"] == "setup_project"
    assert plan["operation_kind"] == "argo_workflow"
    assert plan["template"] == "luban-project-setup-template"
    assert plan["namespace"] == "luban-ci"
    assert plan["cluster"] == "snd"
    assert plan["parameters"]["project_name"] == "demo"
    assert platform.calls == []


async def test_render_plan_is_deterministic(make_runtime, fake_platform) -> None:
    """FR-S2-031: identical inputs yield byte-identical plans."""
    runtime = make_runtime(platform=fake_platform())
    arguments = {"tool": "setup_dagster_platform", "target": {"project": "demo"}, "app_name": "plat"}

    first = await runtime.call("render_plan", _identity(), arguments)
    second = await runtime.call("render_plan", _identity(), arguments)

    assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)


async def test_dry_run_returns_the_same_plan_and_submits_nothing(
    make_runtime, fake_platform
) -> None:
    """FR-S2-032: plan/apply parity; a dry run records no create call."""
    platform = fake_platform()
    runtime = make_runtime(platform=platform)
    target = {"project": "demo"}

    plan = (
        await runtime.call("render_plan", _identity(), {"tool": "setup_project", "target": target})
    )["result"]
    dry = await runtime.call("setup_project", _identity(), {"target": target, "dry_run": True})

    assert dry["accepted"] is True
    assert dry["result"] == plan
    assert platform.calls == []


@pytest.mark.parametrize(
    ("tool", "template"),
    [
        ("setup_project", "luban-project-setup-template"),
        ("setup_python_app", "luban-python-app-setup-template"),
        ("setup_dagster_platform", "luban-dagster-platform-setup-template"),
        ("setup_dagster_gateway", "luban-dagster-gateway-setup-template"),
        ("setup_dagster_code_location", "luban-dagster-code-location-setup-template"),
        (
            "setup_dagster_dbt_code_location",
            "luban-dagster-dbt-starrocks-code-location-setup-template",
        ),
        ("register_location", "register-location-template"),
        ("register_platform", "register-platform-template"),
    ],
)
async def test_every_write_plans_its_template(make_runtime, fake_platform, tool, template) -> None:
    """FR-S2-033 … FR-S2-038: each capability maps to the right template."""
    runtime = make_runtime(platform=fake_platform())

    plan = (
        await runtime.call(
            "render_plan",
            _identity(),
            {"tool": tool, "target": {"project": "demo"}, "app_name": "api"},
        )
    )["result"]

    assert plan["template"] == template


async def test_render_plan_stamps_attribution_and_idempotency_labels(
    make_runtime, fake_platform
) -> None:
    """FR-S2-012: attribution + idempotency labels are server-stamped."""
    runtime = make_runtime(platform=fake_platform())
    identity = _identity(on_behalf_of="user-1")

    plan = (
        await runtime.call(
            "render_plan",
            identity,
            {
                "tool": "setup_project",
                "target": {"project": "demo", "environment": "snd"},
                "idempotency_key": "abc-123",
            },
        )
    )["result"]

    labels = plan["labels"]
    assert labels["luban.io/requested-by"] == "dev"
    assert labels["luban.io/on-behalf-of"] == "user-1"
    assert labels["luban.io/tool"] == "setup_project"
    assert labels["luban.io/project"] == "demo"
    assert labels["luban.io/environment"] == "snd"
    assert labels["luban.io/idempotency-key"] == "abc-123"


async def test_render_plan_derives_the_idempotency_key_when_none_is_given(
    make_runtime, fake_platform
) -> None:
    """FR-S8-032: the key is required-or-derived — never silently optional."""
    runtime = make_runtime(platform=fake_platform())
    call = {"tool": "setup_project", "target": {"project": "demo"}}

    first = (await runtime.call("render_plan", _identity(), call))["result"]
    second = (await runtime.call("render_plan", _identity(), call))["result"]

    derived = first["labels"]["luban.io/idempotency-key"]
    assert derived  # stamped even though the caller supplied no key
    assert derived == second["labels"]["luban.io/idempotency-key"]  # stable
    # A hex digest — always a valid label value (a raw principal may contain ':').
    assert ":" not in derived


def test_derived_idempotency_key_is_stable_and_intent_scoped() -> None:
    """FR-S8-032: the derived key folds in the resolved invocation."""
    common = {
        "principal": "dev",
        "tool": "setup_project",
        "target": None,
        "cluster": "snd",
        "parameters": {"project_name": "demo"},
    }
    key = derived_idempotency_key(**common)

    assert derived_idempotency_key(**common) == key  # stable
    assert derived_idempotency_key(**{**common, "parameters": {"project_name": "x"}}) != key
    assert derived_idempotency_key(**{**common, "cluster": "prd"}) != key
    assert derived_idempotency_key(**{**common, "principal": "other"}) != key


# -- resolution & rejection --------------------------------------------------


async def test_render_plan_rejects_a_caller_supplied_namespace(
    make_runtime, fake_platform
) -> None:
    """FR-S2-013: the namespace is resolved server-side, never from the caller."""
    runtime = make_runtime(platform=fake_platform())

    result = await runtime.call(
        "render_plan",
        _identity(),
        {"tool": "setup_project", "target": {"project": "demo"}, "namespace": "kube-system"},
    )

    assert result["accepted"] is False
    assert result["error"]["code"] == "scope_violation"


async def test_write_rejects_a_cluster_that_is_not_the_resolved_one(
    make_runtime, fake_platform
) -> None:
    """FR-S2-013/AC-S2-006: a mismatched cluster fails closed as scope_violation."""
    platform = fake_platform(cluster_registry={"snd": "https://snd.example"})
    runtime = make_runtime(platform=platform)

    result = await runtime.call(
        "setup_project",
        _identity(clusters=["snd", "prd"]),
        {"target": {"project": "demo", "cluster": "prd"}},
    )

    assert result["accepted"] is False
    assert result["error"]["code"] == "scope_violation"


async def test_a_write_routes_to_the_target_cluster_and_stamps_it(
    make_runtime, fake_platform, fake_platform_factory, settings
) -> None:
    """FR-S4-020/021/040: a write for cluster *B* lands on *B*, labelled with *B*."""
    from luban_ci_mcp.operations import ArgoOperationBackend

    home = fake_platform()
    prd = fake_platform()
    factory = fake_platform_factory(
        registry={"snd": "https://snd.example", "prd": "https://prd.example"},
        home=home,
        clients={"prd": prd},
    )
    active = settings.model_copy(update={"operation_backend": "argo"})
    runtime = make_runtime(
        settings=active,
        backend=ArgoOperationBackend(client_for=factory.client_for, settings=active),
        platform_factory=factory,
    )

    result = await runtime.call(
        "setup_python_app",
        _identity(clusters=["snd", "prd"]),
        {"target": {"project": "demo", "cluster": "prd"}, "app_name": "api"},
    )

    assert result["accepted"] is True
    creates = [call for call in prd.calls if call[0] == "create_workflow"]
    assert len(creates) == 1
    assert creates[0][2]["metadata"]["labels"]["luban.io/cluster"] == "prd"
    assert all(call[0] != "create_workflow" for call in home.calls)
    assert result["result"]["target"]["cluster"] == "prd"


# -- submit surface ----------------------------------------------------------


async def test_write_submits_and_returns_an_operation(
    make_runtime, bootstrapped_platform
) -> None:
    """FR-S2-040: every mutating tool returns an Operation handle immediately.

    A bootstrapped platform (marker present) satisfies the S3 precondition.
    """
    backend = MockOperationBackend()
    runtime = make_runtime(backend=backend, platform=bootstrapped_platform())

    result = await runtime.call("setup_project", _identity(), {"target": TARGET})

    assert result["accepted"] is True
    operation = result["result"]
    assert operation["tool"] == "setup_project"
    assert operation["phase"] == "submitted"
    assert operation["operation_id"]
    assert [step["name"] for step in operation["steps"]] == [
        "git-project-setup",
        "harbor-project-setup",
        "ci-infra-provision",
        "argocd-project",
    ]


async def test_cross_project_submit_is_denied_and_audited(make_runtime, fake_platform) -> None:
    """AC-S2-006: a caller scoped to project X cannot submit for project Y."""
    stream = io.StringIO()
    runtime = make_runtime(platform=fake_platform(), stream=stream)

    result = await runtime.call("setup_project", _identity(), {"target": {"project": "other"}})

    assert result["accepted"] is False
    assert "not authorized" in result["denied_reason"]
    events = _events(stream)
    assert events[-1]["tool"] == "setup_project"
    assert events[-1]["result_status"] == "denied"
    assert events[-1]["target"]["project"] == "other"


async def test_write_tools_never_shell_out(make_runtime, fake_platform, monkeypatch) -> None:
    """AC-S2-007: no write path invokes a subprocess."""
    def _boom(*args, **kwargs):  # noqa: ANN002, ANN003
        raise AssertionError("a write path shelled out")

    for name in ("run", "Popen", "check_output", "check_call", "call"):
        monkeypatch.setattr(subprocess, name, _boom)
    monkeypatch.setattr(os, "system", _boom)

    runtime = make_runtime(platform=fake_platform())
    for tool in ("register_location", "register_platform"):
        result = await runtime.call(
            tool, _identity(), {"target": TARGET, "app_name": "api", "project": "demo"}
        )
        assert result["accepted"] is True


async def test_each_write_emits_one_audit_event_and_one_span(
    make_runtime, bootstrapped_platform, tracer_and_exporter
) -> None:
    """FR-S2-060/AC-S2-008: one audit event + one span per write, correlated."""
    tracer, exporter = tracer_and_exporter
    stream = io.StringIO()
    runtime = make_runtime(platform=bootstrapped_platform(), stream=stream, tracer=tracer)

    result = await runtime.call("setup_project", _identity(), {"target": TARGET})

    events = _events(stream)
    spans = exporter.get_finished_spans()
    assert len(events) == 1
    assert len(spans) == 1
    assert events[0]["tool"] == "setup_project"
    assert events[0]["operation_id"] == result["result"]["operation_id"]
    assert events[0]["trace_id"] == format(spans[0].get_span_context().trace_id, "032x")


def test_backend_is_selected_by_configuration(settings) -> None:
    """FR-S2-015: mock by default, Argo when configured; no handler branches."""
    from luban_ci_mcp.capabilities import build_runtime
    from luban_ci_mcp.operations import ArgoOperationBackend, MockOperationBackend

    assert isinstance(build_runtime(settings).backend, MockOperationBackend)
    argo = settings.model_copy(update={"operation_backend": "argo"})
    assert isinstance(build_runtime(argo).backend, ArgoOperationBackend)

