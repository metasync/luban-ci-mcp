"""Read capabilities (FR-S1-030 … FR-S1-035, FR-S1-040) / T-S1-020 … T-S1-025.

Every read is driven through ``Runtime.call`` against an in-memory
``PlatformClient`` so the tenant narrowing, cluster resolution and error
envelopes are exercised exactly as they are in production.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from luban_ci_mcp.contracts import IdentityContext
from luban_ci_mcp.platform import RBACDenied

ARGOCD = "argocd"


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


def _workflow(name: str, *, phase: str = "Succeeded", started_at: str | None = None) -> dict:
    started_at = started_at or datetime.now(timezone.utc).isoformat()
    return {
        "metadata": {"name": name, "labels": {"workflows.argoproj.io/phase": phase}},
        "status": {"phase": phase, "startedAt": started_at, "finishedAt": started_at},
    }


def _application(name: str, *, project: str, destination_namespace: str) -> dict:
    return {
        "metadata": {"name": name, "namespace": ARGOCD},
        "spec": {"project": project, "destination": {"namespace": destination_namespace}},
        "status": {"sync": {"status": "Synced"}, "health": {"status": "Healthy"}},
    }


def _scoped_application() -> dict:
    return _application("snd-demo-api", project="snd-demo", destination_namespace="snd-demo")


# -- workflow runs -----------------------------------------------------------


async def test_list_workflow_runs_spans_ci_and_system_namespaces(make_runtime, fake_platform) -> None:
    platform = fake_platform(
        workflows={
            "ci-demo": [_workflow("demo-run-1")],
            "luban-ci": [_workflow("system-run-1", phase="Running")],
            "ci-other": [_workflow("other-run-1")],
        }
    )
    runtime = make_runtime(platform=platform)

    result = await runtime.call("list_workflow_runs", _identity(), {})

    assert result["accepted"] is True
    summary = result["result"]
    assert summary["retention_window_hours"] == 24
    assert summary["best_effort"] is True
    assert sorted(item["name"] for item in summary["items"]) == ["demo-run-1", "system-run-1"]


async def test_list_workflow_runs_filters_by_phase(make_runtime, fake_platform) -> None:
    platform = fake_platform(
        workflows={"ci-demo": [_workflow("ok", phase="Succeeded"), _workflow("bad", phase="Failed")]}
    )
    runtime = make_runtime(platform=platform)

    result = await runtime.call("list_workflow_runs", _identity(), {"phase": "Failed"})

    assert [item["name"] for item in result["result"]["items"]] == ["bad"]


async def test_list_workflow_runs_filters_by_time_window(make_runtime, fake_platform) -> None:
    now = datetime.now(timezone.utc)
    platform = fake_platform(
        workflows={
            "ci-demo": [
                _workflow("recent", started_at=now.isoformat()),
                _workflow("stale", started_at=(now - timedelta(hours=48)).isoformat()),
            ]
        }
    )
    runtime = make_runtime(platform=platform)

    result = await runtime.call("list_workflow_runs", _identity(), {"since_hours": 24})

    assert [item["name"] for item in result["result"]["items"]] == ["recent"]


async def test_list_workflow_runs_rejects_a_namespace_outside_scope(
    make_runtime, fake_platform
) -> None:
    """FR-S1-040: naming another tenant's namespace fails closed."""
    runtime = make_runtime(platform=fake_platform())

    result = await runtime.call("list_workflow_runs", _identity(), {"namespace": "ci-other"})

    assert result["accepted"] is False
    assert result["error"]["code"] == "scope_violation"


async def test_get_workflow_run_searches_the_callers_namespaces(
    make_runtime, fake_platform
) -> None:
    platform = fake_platform(workflows={"ci-demo": [_workflow("demo-run-1")]})
    runtime = make_runtime(platform=platform)

    result = await runtime.call("get_workflow_run", _identity(), {"name": "demo-run-1"})

    assert result["accepted"] is True
    assert result["result"]["name"] == "demo-run-1"
    assert result["result"]["namespace"] == "ci-demo"


async def test_get_workflow_run_outside_scope_is_not_found(make_runtime, fake_platform) -> None:
    platform = fake_platform(workflows={"ci-other": [_workflow("other-run-1")]})
    runtime = make_runtime(platform=platform)

    result = await runtime.call("get_workflow_run", _identity(), {"name": "other-run-1"})

    assert result["accepted"] is False
    assert result["error"]["code"] == "not_found"


# -- applications & tenants --------------------------------------------------


async def test_list_applications_is_narrowed_to_the_tenant_scope(
    make_runtime, fake_platform
) -> None:
    platform = fake_platform(
        applications={
            ARGOCD: [
                _scoped_application(),
                _application("snd-other-api", project="snd-other", destination_namespace="snd-other"),
            ]
        }
    )
    runtime = make_runtime(platform=platform)

    result = await runtime.call("list_applications", _identity(), {})

    assert [item["name"] for item in result["result"]["items"]] == ["snd-demo-api"]


async def test_list_tenants_is_narrowed_to_the_tenant_scope(make_runtime, fake_platform) -> None:
    platform = fake_platform(
        appprojects={ARGOCD: [{"metadata": {"name": "snd-demo"}}, {"metadata": {"name": "snd-other"}}]}
    )
    runtime = make_runtime(platform=platform)

    result = await runtime.call("list_tenants", _identity(), {})

    assert result["result"]["items"] == [
        {
            "project": "demo",
            "environments": ["snd"],
            "namespaces": ["ci-demo", "snd-demo"],
            "appproject": "snd-demo",
        }
    ]


# -- registries --------------------------------------------------------------


async def test_get_platform_registry_reads_the_discovered_configmap(
    make_runtime, fake_platform
) -> None:
    registry = json.dumps({"platforms": [{"name": "payments", "version": "1.2.3"}]})
    platform = fake_platform(
        applications={ARGOCD: [_scoped_application()]},
        configmaps={
            ("gateway", "dagster-gateway-registry"): {"data": {"registry.json": registry}}
        },
    )
    runtime = make_runtime(platform=platform)

    result = await runtime.call("get_platform_registry", _identity(), {})

    assert result["result"] == {
        "source": "dagster-gateway-registry",
        "namespace": "gateway",
        "platforms": [{"name": "payments", "version": "1.2.3"}],
    }


async def test_get_code_location_registry_parses_workspace_yaml(
    make_runtime, fake_platform
) -> None:
    workspace = "load_from:\n  - python_module: payments.definitions\n  - python_file: /app/repo.py\n"
    platform = fake_platform(
        applications={ARGOCD: [_scoped_application()]},
        configmaps={("snd-demo", "dagster-workspace"): {"data": {"workspace.yaml": workspace}}},
    )
    runtime = make_runtime(platform=platform)

    result = await runtime.call("get_code_location_registry", _identity(), {})

    registry = result["result"]
    assert registry["source"] == "dagster-workspace"
    assert registry["namespace"] == "snd-demo"
    assert registry["code_locations"][0]["name"] == "payments.definitions"
    assert registry["code_locations"][0]["load_from"] == ["python_module:payments.definitions"]
    assert registry["code_locations"][1]["load_from"] == ["python_file:/app/repo.py"]


async def test_get_cluster_config_merges_app_type_configmaps(
    make_runtime, fake_platform, settings
) -> None:
    platform = fake_platform(
        configmaps={
            ("luban-ci", "luban-config"): {"data": {"cluster_name": "snd"}},
            ("luban-ci", "payments-config"): {"data": {"payments_enabled": "true"}},
        }
    )
    runtime = make_runtime(
        platform=platform,
        settings=settings.model_copy(
            update={"platform_app_type_configmaps": ["payments-config"]}
        ),
    )

    result = await runtime.call("get_cluster_config", _identity(), {})

    config = result["result"]
    assert config["scope"] == "cluster"
    assert config["reconstruction"] is True
    assert config["cluster"] == "snd"
    assert config["values"] == {"cluster_name": "snd", "payments_enabled": "true"}


# -- failures ----------------------------------------------------------------


async def test_platform_failure_is_returned_as_a_failed_envelope(
    make_runtime, fake_platform
) -> None:
    """FR-S1-022: a denied read fails closed with a distinct, audited code."""

    class _Denied(fake_platform):
        def list_workflows(self, namespace: str, *, label_selector=None) -> list[dict]:  # noqa: ARG002
            raise RBACDenied("forbidden")

    runtime = make_runtime(platform=_Denied())

    result = await runtime.call("list_workflow_runs", _identity(), {})

    assert result == {
        "accepted": False,
        "error": {"code": "rbac_denied", "message": "forbidden"},
    }


async def test_a_cluster_the_caller_is_not_granted_is_denied(
    make_runtime, fake_platform
) -> None:
    """AC-S4-007: a caller-supplied cluster outside the caller's grants is denied.

    The single pipeline runs the coarse cluster-grant check before any handler, so
    an unauthorized cluster never reaches a read (FR-S4-013/014, Art. I/VIII).
    """
    platform = fake_platform(cluster_registry={"snd": "https://snd", "prd": "https://prd"})
    runtime = make_runtime(platform=platform)

    result = await runtime.call("list_tenants", _identity(), {"cluster": "prd"})

    assert result["accepted"] is False
    assert "cluster 'prd'" in result["denied_reason"]
    assert platform.calls == []


async def test_a_granted_but_unregistered_cluster_is_unreachable(
    make_runtime, fake_platform
) -> None:
    """AC-S4-004: a granted cluster absent from the registry fails closed."""
    platform = fake_platform(cluster_registry={"prd": "https://prd"})
    runtime = make_runtime(platform=platform)

    result = await runtime.call("list_tenants", _identity(clusters=["snd"]), {"cluster": "snd"})

    assert result["accepted"] is False
    assert result["error"]["code"] == "cluster_unreachable"


async def test_a_read_routes_to_the_requested_cluster(
    make_runtime, fake_platform, fake_platform_factory
) -> None:
    """AC-S4-001/006: an authorized, registered cluster routes to its own client."""
    # The home client stands in for `snd`; `prd` gets its own client so routing is
    # observable — a read for `prd` must never touch the home client.
    home = fake_platform()
    prd = fake_platform()
    factory = fake_platform_factory(
        registry={"snd": "https://snd", "prd": "https://prd"},
        home=home,
        clients={"prd": prd},
    )
    runtime = make_runtime(platform_factory=factory)

    await runtime.call(
        "list_applications", _identity(clusters=["snd", "prd"]), {"cluster": "prd"}
    )

    assert any(call[0] == "list_applications" for call in prd.calls)
    assert all(call[0] != "list_applications" for call in home.calls)
