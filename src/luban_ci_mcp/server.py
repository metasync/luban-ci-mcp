"""MCP server assembly: both transports share this one server (Art. I)."""

from __future__ import annotations

import json
import logging
from typing import Any

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver import MCPServer
from starlette.requests import Request
from starlette.responses import JSONResponse

from .capabilities import Runtime, build_runtime
from .config import Settings
from .contracts import IdentityContext
from .identity import KeycloakTokenVerifier, build_identity_context

logger = logging.getLogger(__name__)

WHOAMI_URI = "luban://whoami"


def _arguments(**values: Any) -> dict[str, Any]:
    """Drop unset (``None``) arguments so handlers see only what the caller sent."""
    return {key: value for key, value in values.items() if value is not None}


def _dev_identity(settings: Settings) -> IdentityContext:
    """Identity used when authentication is disabled (local development only)."""
    return IdentityContext(
        subject="local-dev",
        kind="service",
        display_name="local development",
        auth_method="oidc",
        roles=["local"],
        tenant_grants=list(settings.default_tenants),
        environments=list(settings.default_environments),
        clusters=list(settings.default_clusters),
    )


def _current_identity(settings: Settings) -> IdentityContext:
    token = get_access_token()
    if token is None:
        if settings.auth_enabled:  # pragma: no cover - auth layer rejects first
            raise RuntimeError("authenticated request reached the handler without a token")
        logger.warning("authentication disabled: using a local development identity")
        return _dev_identity(settings)
    return build_identity_context(token, settings)


def build_server(settings: Settings, *, runtime: Runtime | None = None) -> MCPServer:
    runtime = runtime or build_runtime(settings)

    auth_kwargs: dict = {}
    if settings.auth_enabled:
        auth_kwargs["token_verifier"] = KeycloakTokenVerifier(
            jwks_url=settings.oidc_jwks_url,
            issuer=settings.oidc_issuer,
            audience=settings.oidc_audience,
        )
        auth_kwargs["auth"] = AuthSettings(
            issuer_url=settings.oidc_issuer,
            resource_server_url=settings.resource_server_url
            or f"http://{settings.host}:{settings.port}",
            validate_token_resource=False,
        )

    server = MCPServer(
        name=settings.server_name,
        version=settings.version,
        instructions=(
            "Governed surface for Luban CI operations. Every call is authorized, "
            "audited and traced."
        ),
        **auth_kwargs,
    )

    @server.resource(
        WHOAMI_URI,
        name="whoami",
        title="Who am I",
        description="Return the authenticated caller's identity context.",
        mime_type="application/json",
    )
    async def whoami() -> str:
        identity = _current_identity(settings)
        payload = await runtime.call("whoami", identity, {})
        return json.dumps(payload["result"], sort_keys=True)

    @server.tool(
        name="get_operation",
        title="Get operation",
        description=(
            "Return the state of an asynchronous operation by id, including "
            "per-step progress and partial-failure details."
        ),
    )
    async def get_operation(operation_id: str) -> dict:
        identity = _current_identity(settings)
        return await runtime.call("get_operation", identity, {"operation_id": operation_id})

    # -- S1 read surface (FR-S1-030 … FR-S1-037) -------------------------
    # Every read is dispatched through the same Runtime.call() pipeline, so it
    # inherits policy, tenant narrowing, audit and tracing (Art. I, IX).

    @server.tool(
        name="list_workflow_runs",
        title="List workflow runs",
        description=(
            "List Argo workflow runs within the caller's tenant scope. History is "
            "best-effort: the response echoes the TTL-bounded retention window."
        ),
    )
    async def list_workflow_runs(
        cluster: str | None = None,
        namespace: str | None = None,
        phase: str | None = None,
        label_selector: str | None = None,
        since_hours: float | None = None,
    ) -> dict:
        identity = _current_identity(settings)
        return await runtime.call(
            "list_workflow_runs",
            identity,
            _arguments(
                cluster=cluster,
                namespace=namespace,
                phase=phase,
                label_selector=label_selector,
                since_hours=since_hours,
            ),
        )

    @server.tool(
        name="get_workflow_run",
        title="Get workflow run",
        description=(
            "Return a single Argo workflow run by name within the caller's tenant scope."
        ),
    )
    async def get_workflow_run(
        name: str, namespace: str | None = None, cluster: str | None = None
    ) -> dict:
        identity = _current_identity(settings)
        return await runtime.call(
            "get_workflow_run",
            identity,
            _arguments(name=name, namespace=namespace, cluster=cluster),
        )

    @server.tool(
        name="list_applications",
        title="List applications",
        description=(
            "List ArgoCD applications within the caller's tenant scope with sync "
            "and health status."
        ),
    )
    async def list_applications(cluster: str | None = None) -> dict:
        identity = _current_identity(settings)
        return await runtime.call("list_applications", identity, _arguments(cluster=cluster))

    @server.tool(
        name="list_tenants",
        title="List tenants",
        description=(
            "List Luban tenants (projects) derived from ArgoCD AppProjects, narrowed "
            "to the caller's tenant scope."
        ),
    )
    async def list_tenants(cluster: str | None = None) -> dict:
        identity = _current_identity(settings)
        return await runtime.call("list_tenants", identity, _arguments(cluster=cluster))

    @server.tool(
        name="get_platform_registry",
        title="Get platform registry",
        description=(
            "Return the gateway `<app>-registry` payload (registered Dagster "
            "platforms), discovered via ArgoCD."
        ),
    )
    async def get_platform_registry(cluster: str | None = None) -> dict:
        identity = _current_identity(settings)
        return await runtime.call(
            "get_platform_registry", identity, _arguments(cluster=cluster)
        )

    @server.tool(
        name="get_code_location_registry",
        title="Get code-location registry",
        description=(
            "Return the platform `dagster-workspace` payload (code locations and "
            "their load_from entries), discovered via ArgoCD."
        ),
    )
    async def get_code_location_registry(cluster: str | None = None) -> dict:
        identity = _current_identity(settings)
        return await runtime.call(
            "get_code_location_registry", identity, _arguments(cluster=cluster)
        )

    @server.tool(
        name="get_cluster_config",
        title="Get cluster configuration",
        description=(
            "Return the reconstructed cluster-scope configuration (luban-config plus "
            "app-type ConfigMaps). Explicitly a reconstruction, not a source of truth."
        ),
    )
    async def get_cluster_config(cluster: str | None = None) -> dict:
        identity = _current_identity(settings)
        return await runtime.call("get_cluster_config", identity, _arguments(cluster=cluster))

    @server.custom_route("/healthz", methods=["GET"])
    async def healthz(request: Request) -> JSONResponse:  # noqa: ARG001
        return JSONResponse({"status": "ok", "version": settings.version})

    @server.custom_route("/readyz", methods=["GET"])
    async def readyz(request: Request) -> JSONResponse:  # noqa: ARG001
        return JSONResponse({"status": "ready"})

    return server
