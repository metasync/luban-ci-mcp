"""Read capability handlers (FR-S1-030 … FR-S1-037).

Each handler is registered in the catalog and dispatched through ``Runtime.call``
so policy, authorization, audit and tracing are inherited from S0. The cluster is
resolved server-side on every read (FR-S1-021); results are narrowed to the
caller's tenant scope (FR-S1-040).
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import yaml

from .contracts import (
    ApplicationInventory,
    ApplicationSummary,
    ClusterConfig,
    CodeLocationEntry,
    CodeLocationRegistry,
    IdentityContext,
    PlatformRegistry,
    Target,
    Tenant,
    TenantInventory,
    WorkflowHistory,
    WorkflowSummary,
)
from .discovery import (
    ApplicationRecord,
    discover_applications,
    discover_tenants,
    registry_namespace_candidates,
)
from .platform import PlatformClient, PlatformError, TargetNotFound, TargetRejected, resolve_cluster
from .readiness import platform_status
from .tenancy import TenantScope, project_to_namespaces

if TYPE_CHECKING:  # pragma: no cover
    from .capabilities import Runtime


def _target(arguments: dict[str, Any]) -> Target | None:
    raw = arguments.get("target")
    return Target.model_validate(raw) if isinstance(raw, dict) else None


def _resolve_cluster(runtime: "Runtime", identity: IdentityContext, arguments: dict) -> str:
    requested = arguments.get("cluster")
    if requested is None:
        target = _target(arguments)
        requested = target.cluster if target else None
    return resolve_cluster(
        identity_clusters=identity.clusters,
        registry=runtime.cluster_registry(),
        requested=requested,
    )


def _workflow_namespaces(runtime: "Runtime", scope: TenantScope, arguments: dict) -> list[str]:
    allowed = {
        namespace
        for namespace in scope.allowed_namespaces()
        if namespace.startswith(runtime.settings.workflow_namespace_prefix)
    }
    allowed.add(runtime.settings.workflow_system_namespace)
    requested = arguments.get("namespace")
    if requested is not None:
        if requested not in allowed:
            raise TargetRejected(f"namespace '{requested}' is outside the caller's scope")
        return [requested]
    return sorted(allowed)


def _workflow_summary(workflow: dict, namespace: str) -> WorkflowSummary:
    metadata = workflow.get("metadata") or {}
    status = workflow.get("status") or {}
    return WorkflowSummary(
        name=metadata.get("name") or "",
        namespace=namespace,
        phase=status.get("phase") or "Unknown",
        started_at=status.get("startedAt"),
        finished_at=status.get("finishedAt"),
        message=status.get("message"),
        labels=metadata.get("labels") or {},
    )


def _find_configmap(client: PlatformClient, namespaces: list[str], name: str) -> tuple[str, dict]:
    """Return ``(namespace, configmap)`` for the first namespace that has it."""
    for namespace in namespaces:
        try:
            return namespace, client.get_configmap(namespace, name)
        except TargetNotFound:
            continue
    raise TargetNotFound(f"ConfigMap '{name}' was not found in {namespaces or 'any namespace'}")


async def list_workflow_runs(
    runtime: "Runtime", identity: IdentityContext, arguments: dict
) -> dict:
    """FR-S1-030: list workflow runs (best-effort history) within tenant scope."""
    cluster = _resolve_cluster(runtime, identity, arguments)
    scope = TenantScope.from_identity(identity)
    namespaces = _workflow_namespaces(runtime, scope, arguments)
    phase = arguments.get("phase")
    since_hours = arguments.get("since_hours")
    label_selector = arguments.get("label_selector")

    from datetime import datetime, timedelta, timezone

    cutoff = (
        datetime.now(timezone.utc) - timedelta(hours=since_hours)
        if isinstance(since_hours, (int, float))
        else None
    )

    client = runtime.platform_client(cluster)
    items: list[WorkflowSummary] = []
    for namespace in namespaces:
        for workflow in client.list_workflows(namespace, label_selector=label_selector):
            summary = _workflow_summary(workflow, namespace)
            if phase is not None and summary.phase.lower() != str(phase).lower():
                continue
            if cutoff is not None and summary.started_at is not None:
                if summary.started_at < cutoff:
                    continue
            items.append(summary)

    history = WorkflowHistory(
        items=items,
        retention_window_hours=runtime.settings.workflow_retention_window_hours,
    )
    return history.model_dump(mode="json", exclude_none=True)


async def get_workflow_run(runtime: "Runtime", identity: IdentityContext, arguments: dict) -> dict:
    """FR-S1-030: fetch a single workflow run within tenant scope."""
    cluster = _resolve_cluster(runtime, identity, arguments)
    scope = TenantScope.from_identity(identity)
    namespaces = _workflow_namespaces(runtime, scope, arguments)
    name = str(arguments.get("name") or "")
    if not name:
        raise TargetRejected("a workflow 'name' is required")
    client = runtime.platform_client(cluster)
    namespace = arguments.get("namespace")
    if namespace is not None:
        summary = _workflow_summary(client.get_workflow(namespace, name), namespace)
        return summary.model_dump(mode="json", exclude_none=True)
    for candidate in namespaces:
        try:
            workflow = client.get_workflow(candidate, name)
        except TargetNotFound:
            continue
        summary = _workflow_summary(workflow, candidate)
        return summary.model_dump(mode="json", exclude_none=True)
    raise TargetNotFound(f"workflow '{name}' was not found in the caller's scope")


def _application_summary(record: ApplicationRecord) -> ApplicationSummary:
    return ApplicationSummary(
        name=record.name,
        namespace=record.namespace,
        project=record.project,
        destination_namespace=record.destination_namespace,
        sync_status=record.sync_status,
        health_status=record.health_status,
    )


def _scoped_applications(
    runtime: "Runtime", identity: IdentityContext, cluster: str
) -> list[ApplicationRecord]:
    records = discover_applications(
        runtime.platform_client(cluster), runtime.settings.platform_argocd_namespace
    )
    scope = TenantScope.from_identity(identity)
    return [record for record in records if scope.allows_namespace(record.destination_namespace or "")]


async def list_applications(
    runtime: "Runtime", identity: IdentityContext, arguments: dict
) -> dict:
    """FR-S1-031: list ArgoCD applications (tenant-scoped) with sync/health."""
    cluster = _resolve_cluster(runtime, identity, arguments)
    inventory = ApplicationInventory(
        items=[
            _application_summary(record)
            for record in _scoped_applications(runtime, identity, cluster)
        ]
    )
    return inventory.model_dump(mode="json", exclude_none=True)


async def list_tenants(runtime: "Runtime", identity: IdentityContext, arguments: dict) -> dict:
    """FR-S1-034 / FR-S1-037: tenants derived from AppProjects, tenant-scoped."""
    cluster = _resolve_cluster(runtime, identity, arguments)
    scope = TenantScope.from_identity(identity)
    tenants: list[Tenant] = []
    for record in discover_tenants(
        runtime.platform_client(cluster), runtime.settings.platform_argocd_namespace
    ):
        if record.project not in scope.projects:
            continue
        tenants.append(
            Tenant(
                project=record.project,
                environments=[record.environment] if record.environment else [],
                namespaces=project_to_namespaces(record.project, record.environment),
                appproject=record.appproject,
            )
        )
    inventory = TenantInventory(items=tenants)
    return inventory.model_dump(mode="json", exclude_none=True)


async def get_platform_registry(
    runtime: "Runtime", identity: IdentityContext, arguments: dict
) -> dict:
    """FR-S1-032: read the gateway ``<app>-registry`` ConfigMap (via discovery)."""
    cluster = _resolve_cluster(runtime, identity, arguments)
    client = runtime.platform_client(cluster)
    candidates = registry_namespace_candidates(
        _scoped_applications(runtime, identity, cluster),
        gateway_namespace=runtime.settings.platform_gateway_namespace,
    )
    source = f"{runtime.settings.platform_registry_app}-registry"
    namespace, config_map = _find_configmap(client, candidates, source)
    data = config_map.get("data") or {}
    platforms = _parse_json(data.get("registry.json") or "{}").get("platforms", [])
    registry = PlatformRegistry(source=source, namespace=namespace, platforms=list(platforms))
    return registry.model_dump(mode="json", exclude_none=True)


async def get_code_location_registry(
    runtime: "Runtime", identity: IdentityContext, arguments: dict
) -> dict:
    """FR-S1-033: read the platform ``dagster-workspace`` ConfigMap (via discovery)."""
    cluster = _resolve_cluster(runtime, identity, arguments)
    client = runtime.platform_client(cluster)
    candidates = registry_namespace_candidates(
        _scoped_applications(runtime, identity, cluster),
        gateway_namespace=runtime.settings.platform_gateway_namespace,
    )
    source = runtime.settings.platform_code_location_configmap
    namespace, config_map = _find_configmap(client, candidates, source)
    data = config_map.get("data") or {}
    document = _parse_yaml(data.get("workspace.yaml") or "")
    code_locations = [
        CodeLocationEntry(
            name=str(entry.get("name") or entry.get("python_module") or f"location-{index}"),
            load_from=[str(value) for value in _load_from_strings(entry)],
        )
        for index, entry in enumerate(document.get("load_from") or [])
    ]
    registry = CodeLocationRegistry(
        source=source, namespace=namespace, code_locations=code_locations
    )
    return registry.model_dump(mode="json", exclude_none=True)


async def get_cluster_config(
    runtime: "Runtime", identity: IdentityContext, arguments: dict
) -> dict:
    """FR-S1-035: reconstruct the cluster-scope configuration from ConfigMaps."""
    cluster = _resolve_cluster(runtime, identity, arguments)
    client = runtime.platform_client(cluster)
    settings = runtime.settings
    base = client.get_configmap(settings.platform_luban_config_namespace, settings.platform_luban_config_name)
    values: dict[str, Any] = dict(base.get("data") or {})
    for name in settings.platform_app_type_configmaps:
        try:
            config_map = client.get_configmap(settings.platform_luban_config_namespace, name)
        except TargetNotFound:
            continue
        values.update(config_map.get("data") or {})
    config = ClusterConfig(source=settings.platform_luban_config_name, cluster=cluster, values=values)
    return config.model_dump(mode="json", exclude_none=True)


def _load_from_strings(entry: dict[str, Any]) -> list[str]:
    if "python_module" in entry:
        return [f"python_module:{entry['python_module']}"]
    if "python_file" in entry:
        return [f"python_file:{entry['python_file']}"]
    if "grpc_server" in entry:
        return [f"grpc_server:{entry['grpc_server'].get('host')}:{entry['grpc_server'].get('port')}"]
    return [str(entry)]


def _parse_json(text: str) -> dict[str, Any]:
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        return {}
    return value if isinstance(value, dict) else {}


def _parse_yaml(text: str) -> dict[str, Any]:
    try:
        value = yaml.safe_load(text)
    except yaml.YAMLError:
        return {}
    return value if isinstance(value, dict) else {}


READ_HANDLERS: dict[str, Any] = {
    "list_workflow_runs": list_workflow_runs,
    "get_workflow_run": get_workflow_run,
    "list_applications": list_applications,
    "list_tenants": list_tenants,
    "get_platform_registry": get_platform_registry,
    "get_code_location_registry": get_code_location_registry,
    "get_cluster_config": get_cluster_config,
    "platform_status": platform_status,
}

__all__ = ["READ_HANDLERS", "PlatformError"]
