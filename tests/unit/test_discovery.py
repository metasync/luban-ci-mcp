"""ArgoCD-based discovery (FR-S1-037 / T-S1-027)."""

from __future__ import annotations

from luban_ci_mcp.discovery import (
    discover_applications,
    discover_tenants,
    registry_namespace_candidates,
    split_appproject_name,
)

ARGOCD = "argocd"


def _appproject(name: str, namespace: str = ARGOCD) -> dict:
    return {"metadata": {"name": name, "namespace": namespace}}


def _application(
    name: str,
    *,
    project: str,
    destination_namespace: str,
    sync: str = "Synced",
    health: str = "Healthy",
) -> dict:
    return {
        "metadata": {"name": name, "namespace": ARGOCD, "labels": {"luban.io/env": "snd"}},
        "spec": {"project": project, "destination": {"namespace": destination_namespace}},
        "status": {"sync": {"status": sync}, "health": {"status": health}},
    }


def test_split_appproject_name_reads_the_environment_prefix() -> None:
    assert split_appproject_name("snd-payments") == ("snd", "payments")
    assert split_appproject_name("prd-payments") == ("prd", "payments")
    assert split_appproject_name("payments") == (None, "payments")


def test_discover_tenants_derives_project_and_environment(fake_platform) -> None:
    client = fake_platform(
        appprojects={ARGOCD: [_appproject("snd-payments"), _appproject("prd-demo")]}
    )

    tenants = discover_tenants(client, ARGOCD)

    assert [(t.project, t.environment, t.appproject) for t in tenants] == [
        ("payments", "snd", "snd-payments"),
        ("demo", "prd", "prd-demo"),
    ]


def test_discover_applications_projects_spec_and_status(fake_platform) -> None:
    client = fake_platform(
        applications={
            ARGOCD: [
                _application(
                    "snd-payments-api",
                    project="snd-payments",
                    destination_namespace="snd-payments",
                    sync="OutOfSync",
                    health="Degraded",
                )
            ]
        }
    )

    records = discover_applications(client, ARGOCD)

    assert len(records) == 1
    record = records[0]
    assert record.name == "snd-payments-api"
    assert record.project == "snd-payments"
    assert record.destination_namespace == "snd-payments"
    assert record.sync_status == "OutOfSync"
    assert record.health_status == "Degraded"


def test_registry_candidates_use_destination_namespaces_plus_gateway(fake_platform) -> None:
    client = fake_platform(
        applications={
            ARGOCD: [
                _application("snd-a", project="snd-a", destination_namespace="snd-a"),
                _application("prd-b", project="prd-b", destination_namespace="snd-a"),
            ]
        }
    )
    records = discover_applications(client, ARGOCD)

    candidates = registry_namespace_candidates(records, gateway_namespace="gateway")

    assert candidates == ["snd-a", "gateway"]
