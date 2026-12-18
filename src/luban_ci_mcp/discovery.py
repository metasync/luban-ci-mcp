"""ArgoCD-based discovery (FR-S1-037).

Luban CI already records the project/tenant and application/registry mapping on
its ArgoCD objects, so the server learns its targets from ArgoCD rather than a
caller-supplied namespace (Art. VIII):

- AppProjects are named ``<env>-<project>``.
- Applications are named ``<env>-<project>-<app>``.
- Each Application's ``spec.destination.namespace`` resolves the registry
  namespace; the shared ``gateway`` namespace is an additional candidate.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .platform import PlatformClient

ENVIRONMENT_PREFIXES = ("snd", "prd")


@dataclass(frozen=True)
class TenantRecord:
    project: str
    environment: str | None
    appproject: str


@dataclass(frozen=True)
class ApplicationRecord:
    name: str
    namespace: str
    project: str | None
    destination_namespace: str | None
    sync_status: str | None
    health_status: str | None
    labels: dict[str, str] = field(default_factory=dict)


def split_appproject_name(name: str) -> tuple[str | None, str]:
    """``<env>-<project>`` -> ``(env, project)``; a bare name yields ``(None, name)``."""
    environment, separator, project = name.partition("-")
    if separator and environment in ENVIRONMENT_PREFIXES and project:
        return environment, project
    return None, name


def _metadata(record: dict) -> dict:
    return record.get("metadata") or {}


def _status(record: dict) -> dict:
    return record.get("status") or {}


def discover_tenants(client: PlatformClient, argocd_namespace: str) -> list[TenantRecord]:
    tenants: list[TenantRecord] = []
    for appproject in client.list_appprojects(argocd_namespace):
        name = _metadata(appproject).get("name")
        if not name:
            continue
        environment, project = split_appproject_name(name)
        tenants.append(TenantRecord(project=project, environment=environment, appproject=name))
    return tenants


def discover_applications(
    client: PlatformClient, argocd_namespace: str
) -> list[ApplicationRecord]:
    applications: list[ApplicationRecord] = []
    for application in client.list_applications(argocd_namespace):
        metadata = _metadata(application)
        name = metadata.get("name")
        if not name:
            continue
        spec = application.get("spec") or {}
        status = _status(application)
        destination = spec.get("destination") or {}
        applications.append(
            ApplicationRecord(
                name=name,
                namespace=metadata.get("namespace") or argocd_namespace,
                project=spec.get("project"),
                destination_namespace=destination.get("namespace"),
                sync_status=(status.get("sync") or {}).get("status"),
                health_status=(status.get("health") or {}).get("status"),
                labels=metadata.get("labels") or {},
            )
        )
    return applications


def registry_namespace_candidates(
    applications: list[ApplicationRecord], *, gateway_namespace: str
) -> list[str]:
    """Namespaces that may hold a ``<app>-registry`` / ``dagster-workspace`` ConfigMap.

    Derived from each Application's ``spec.destination.namespace`` plus the shared
    ``gateway`` namespace, de-duplicated and stably ordered.
    """
    candidates: list[str] = []
    for application in applications:
        namespace = application.destination_namespace
        if namespace and namespace not in candidates:
            candidates.append(namespace)
    if gateway_namespace not in candidates:
        candidates.append(gateway_namespace)
    return candidates
