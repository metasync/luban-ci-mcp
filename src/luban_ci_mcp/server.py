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
from .descriptor import DESCRIPTOR_PATH, build_registration_descriptor
from .identity import (
    KeycloakTokenVerifier,
    build_identity_context,
    set_caller_token,
)
from .prompts import build_prompt

logger = logging.getLogger(__name__)

WHOAMI_URI = "luban://whoami"
PLATFORM_STATUS_URI = "luban://platform/status"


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
        roles=list(settings.default_roles),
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
        set_caller_token(None)
        return _dev_identity(settings)
    # Retain this request's bearer token so a per-cluster `oidc` request can
    # forward the caller's own token — never a shared broad credential
    # (FR-S4-030/031, Art. V). Cleared for the next request by Runtime.call.
    set_caller_token(token.token)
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
            issuer_url=settings.oidc_issuer_url or settings.oidc_issuer,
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

    # -- S3 readiness resource (FR-S3-010/012) ---------------------------
    # The resource and the tool share one handler, so they can never disagree.

    @server.resource(
        PLATFORM_STATUS_URI,
        name="platform_status",
        title="Platform status",
        description=(
            "Whether the Luban platform infrastructure is bootstrapped, and how "
            "that was resolved."
        ),
        mime_type="application/json",
    )
    async def platform_status_resource() -> str:
        identity = _current_identity(settings)
        payload = await runtime.call("platform_status", identity, {})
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

    @server.tool(
        name="platform_status",
        title="Platform status",
        description=(
            "Report whether the Luban platform infrastructure is bootstrapped, "
            "resolved server-side from a status marker or workflow history. Never "
            "silently 'true': the source and confidence are reported."
        ),
    )
    async def platform_status() -> dict:
        identity = _current_identity(settings)
        return await runtime.call("platform_status", identity, {})

    # -- S2 sandbox write surface (FR-S2-030 … FR-S2-041) ----------------
    # Every write is dispatched through the same Runtime.call() pipeline (Art. I)
    # and returns an asynchronous Operation. The target namespace and cluster are
    # resolved server-side; the caller supplies only bounded business parameters.

    async def _invoke_write(
        name: str,
        *,
        project: str | None = None,
        environment: str | None = None,
        cluster: str | None = None,
        dry_run: bool = False,
        idempotency_key: str | None = None,
        **params: Any,
    ) -> dict:
        identity = _current_identity(settings)
        target = {
            key: value
            for key, value in (
                ("project", project),
                ("environment", environment),
                ("cluster", cluster),
            )
            if value is not None
        }
        arguments: dict[str, Any] = {key: value for key, value in params.items() if value is not None}
        if target:
            arguments["target"] = target
        if dry_run:
            arguments["dry_run"] = True
        if idempotency_key is not None:
            arguments["idempotency_key"] = idempotency_key
        return await runtime.call(name, identity, arguments)

    @server.tool(
        name="render_plan",
        title="Render plan",
        description=(
            "Return the exact workflow a submit capability would run (template, "
            "namespace, parameters, attribution labels) without mutating anything. "
            "In-process and deterministic; the 'plan' half of plan/apply."
        ),
    )
    async def render_plan(
        tool: str,
        project: str | None = None,
        project_name: str | None = None,
        environment: str | None = None,
        cluster: str | None = None,
        app_name: str | None = None,
        environments: list[str] | None = None,
        git_organization: str | None = None,
        git_provider: str | None = None,
        admin_group: str | None = None,
        developer_group: str | None = None,
        registry_visibility: str | None = None,
        setup_source_repo: str | None = None,
        register_in_gateway: str | None = None,
        dagster_platform_project: str | None = None,
        dagster_platform_app: str | None = None,
        dagster_gateway_project: str | None = None,
        dagster_gateway_app: str | None = None,
        platform_access_groups: str | None = None,
        default_env: str | None = None,
        idempotency_key: str | None = None,
    ) -> dict:
        return await _invoke_write(
            "render_plan",
            project=project,
            environment=environment,
            cluster=cluster,
            idempotency_key=idempotency_key,
            tool=tool,
            project_name=project_name,
            app_name=app_name,
            environments=environments,
            git_organization=git_organization,
            git_provider=git_provider,
            admin_group=admin_group,
            developer_group=developer_group,
            registry_visibility=registry_visibility,
            setup_source_repo=setup_source_repo,
            register_in_gateway=register_in_gateway,
            dagster_platform_project=dagster_platform_project,
            dagster_platform_app=dagster_platform_app,
            dagster_gateway_project=dagster_gateway_project,
            dagster_gateway_app=dagster_gateway_app,
            platform_access_groups=platform_access_groups,
            default_env=default_env,
        )

    @server.tool(
        name="bootstrap_platform",
        title="Bootstrap platform",
        description=(
            "Submit the org-scoped platform bring-up workflow (init-ci-repo, "
            "init-cd-repo, write-status-marker) that creates the shared "
            "infra-ci/infra-cd repositories and writes the platform-status marker. "
            "One-time per organization and idempotent; requires the platform:admin "
            "scope. Returns an Operation."
        ),
    )
    async def bootstrap_platform(
        git_organization: str | None = None,
        git_provider: str | None = None,
        project_name: str | None = None,
        dry_run: bool = False,
        idempotency_key: str | None = None,
    ) -> dict:
        return await _invoke_write(
            "bootstrap_platform",
            dry_run=dry_run,
            idempotency_key=idempotency_key,
            git_organization=git_organization,
            git_provider=git_provider,
            project_name=project_name,
        )

    @server.tool(
        name="setup_project",
        title="Set up project",
        description=(
            "Submit the project-setup workflow (Git repo, Harbor project, CI infra, "
            "ArgoCD project, namespaces). Returns an Operation."
        ),
    )
    async def setup_project(
        project: str,
        environments: list[str] | None = None,
        environment: str | None = None,
        git_organization: str | None = None,
        git_provider: str | None = None,
        admin_group: str | None = None,
        developer_group: str | None = None,
        registry_visibility: str | None = None,
        cluster: str | None = None,
        dry_run: bool = False,
        idempotency_key: str | None = None,
    ) -> dict:
        return await _invoke_write(
            "setup_project",
            project=project,
            environment=environment,
            cluster=cluster,
            dry_run=dry_run,
            idempotency_key=idempotency_key,
            environments=environments,
            git_organization=git_organization,
            git_provider=git_provider,
            admin_group=admin_group,
            developer_group=developer_group,
            registry_visibility=registry_visibility,
        )

    @server.tool(
        name="setup_python_app",
        title="Set up Python application",
        description=(
            "Submit the Python-application setup workflow (GitOps repo, ArgoCD app, "
            "source repo). Returns an Operation."
        ),
    )
    async def setup_python_app(
        project: str,
        app_name: str,
        environment: str | None = None,
        git_organization: str | None = None,
        git_provider: str | None = None,
        setup_source_repo: str | None = None,
        cluster: str | None = None,
        dry_run: bool = False,
        idempotency_key: str | None = None,
    ) -> dict:
        return await _invoke_write(
            "setup_python_app",
            project=project,
            environment=environment,
            cluster=cluster,
            dry_run=dry_run,
            idempotency_key=idempotency_key,
            app_name=app_name,
            git_organization=git_organization,
            git_provider=git_provider,
            setup_source_repo=setup_source_repo,
        )

    @server.tool(
        name="setup_dagster_platform",
        title="Set up Dagster platform",
        description=(
            "Submit the Dagster-platform setup workflow (GitOps repo, protected auth, "
            "ArgoCD app, optional gateway registration). Returns an Operation."
        ),
    )
    async def setup_dagster_platform(
        project: str,
        app_name: str | None = None,
        environment: str | None = None,
        git_organization: str | None = None,
        git_provider: str | None = None,
        setup_source_repo: str | None = None,
        register_in_gateway: str | None = None,
        dagster_gateway_project: str | None = None,
        dagster_gateway_app: str | None = None,
        platform_access_groups: str | None = None,
        cluster: str | None = None,
        dry_run: bool = False,
        idempotency_key: str | None = None,
    ) -> dict:
        return await _invoke_write(
            "setup_dagster_platform",
            project=project,
            environment=environment,
            cluster=cluster,
            dry_run=dry_run,
            idempotency_key=idempotency_key,
            app_name=app_name,
            git_organization=git_organization,
            git_provider=git_provider,
            setup_source_repo=setup_source_repo,
            register_in_gateway=register_in_gateway,
            dagster_gateway_project=dagster_gateway_project,
            dagster_gateway_app=dagster_gateway_app,
            platform_access_groups=platform_access_groups,
        )

    @server.tool(
        name="setup_dagster_gateway",
        title="Set up Dagster gateway",
        description=(
            "Submit the Dagster-gateway setup workflow (GitOps repo, protected auth, "
            "ArgoCD app). Returns an Operation."
        ),
    )
    async def setup_dagster_gateway(
        project: str,
        app_name: str | None = None,
        environment: str | None = None,
        git_organization: str | None = None,
        git_provider: str | None = None,
        cluster: str | None = None,
        dry_run: bool = False,
        idempotency_key: str | None = None,
    ) -> dict:
        return await _invoke_write(
            "setup_dagster_gateway",
            project=project,
            environment=environment,
            cluster=cluster,
            dry_run=dry_run,
            idempotency_key=idempotency_key,
            app_name=app_name,
            git_organization=git_organization,
            git_provider=git_provider,
        )

    @server.tool(
        name="setup_dagster_code_location",
        title="Set up Dagster code location",
        description=(
            "Submit the Dagster code-location setup workflow (GitOps repo, ArgoCD app, "
            "code-location registration). Returns an Operation."
        ),
    )
    async def setup_dagster_code_location(
        project: str,
        app_name: str,
        environment: str | None = None,
        git_organization: str | None = None,
        git_provider: str | None = None,
        setup_source_repo: str | None = None,
        dagster_platform_project: str | None = None,
        dagster_platform_app: str | None = None,
        cluster: str | None = None,
        dry_run: bool = False,
        idempotency_key: str | None = None,
    ) -> dict:
        return await _invoke_write(
            "setup_dagster_code_location",
            project=project,
            environment=environment,
            cluster=cluster,
            dry_run=dry_run,
            idempotency_key=idempotency_key,
            app_name=app_name,
            git_organization=git_organization,
            git_provider=git_provider,
            setup_source_repo=setup_source_repo,
            dagster_platform_project=dagster_platform_project,
            dagster_platform_app=dagster_platform_app,
        )

    @server.tool(
        name="setup_dagster_dbt_code_location",
        title="Set up dbt/StarRocks code location",
        description=(
            "Submit the dbt/StarRocks code-location setup workflow (GitOps repo, ArgoCD "
            "app, code-location registration, dbt target). Returns an Operation."
        ),
    )
    async def setup_dagster_dbt_code_location(
        project: str,
        app_name: str,
        environment: str | None = None,
        git_organization: str | None = None,
        git_provider: str | None = None,
        setup_source_repo: str | None = None,
        default_env: str | None = None,
        dagster_platform_project: str | None = None,
        dagster_platform_app: str | None = None,
        cluster: str | None = None,
        dry_run: bool = False,
        idempotency_key: str | None = None,
    ) -> dict:
        return await _invoke_write(
            "setup_dagster_dbt_code_location",
            project=project,
            environment=environment,
            cluster=cluster,
            dry_run=dry_run,
            idempotency_key=idempotency_key,
            app_name=app_name,
            git_organization=git_organization,
            git_provider=git_provider,
            setup_source_repo=setup_source_repo,
            default_env=default_env,
            dagster_platform_project=dagster_platform_project,
            dagster_platform_app=dagster_platform_app,
        )

    @server.tool(
        name="register_location",
        title="Register code location",
        description=(
            "Submit the thin register-location workflow to (re-)register a Dagster code "
            "location with its platform. The Git mutation happens inside the workflow; "
            "the server never shells out. Returns an Operation."
        ),
    )
    async def register_location(
        project: str,
        app_name: str,
        environment: str | None = None,
        git_organization: str | None = None,
        git_provider: str | None = None,
        dagster_platform_project: str | None = None,
        dagster_platform_app: str | None = None,
        cluster: str | None = None,
        dry_run: bool = False,
        idempotency_key: str | None = None,
    ) -> dict:
        return await _invoke_write(
            "register_location",
            project=project,
            environment=environment,
            cluster=cluster,
            dry_run=dry_run,
            idempotency_key=idempotency_key,
            app_name=app_name,
            git_organization=git_organization,
            git_provider=git_provider,
            dagster_platform_project=dagster_platform_project,
            dagster_platform_app=dagster_platform_app,
        )

    @server.tool(
        name="register_platform",
        title="Register platform",
        description=(
            "Submit the thin register-platform workflow to register a Dagster platform "
            "with the gateway. The Git mutation happens inside the workflow; the server "
            "never shells out. Returns an Operation."
        ),
    )
    async def register_platform(
        project: str,
        app_name: str | None = None,
        environment: str | None = None,
        git_organization: str | None = None,
        git_provider: str | None = None,
        dagster_gateway_project: str | None = None,
        dagster_gateway_app: str | None = None,
        platform_access_groups: str | None = None,
        cluster: str | None = None,
        dry_run: bool = False,
        idempotency_key: str | None = None,
    ) -> dict:
        return await _invoke_write(
            "register_platform",
            project=project,
            environment=environment,
            cluster=cluster,
            dry_run=dry_run,
            idempotency_key=idempotency_key,
            app_name=app_name,
            git_organization=git_organization,
            git_provider=git_provider,
            dagster_gateway_project=dagster_gateway_project,
            dagster_gateway_app=dagster_gateway_app,
            platform_access_groups=platform_access_groups,
        )

    # -- S3.5 production promotion (FR-S3.5-010 … FR-S3.5-015) -----------
    # The snd→prd promotion rides the unchanged S2 submission path (Art. I/III)
    # and returns an Operation. The effective environment is fixed to `prd`, so
    # the caller must hold a `prd` environment grant; no environment parameter is
    # exposed (FR-S3.5-011/012).

    @server.tool(
        name="promote",
        title="Promote application to production",
        description=(
            "Submit the snd-to-prd promotion workflow (luban-promotion-template) for "
            "an application of a project. The server triggers the promotion and "
            "returns an Operation; the Git mutation and production rollout happen "
            "inside the workflow under its own ServiceAccount. Requires a prd "
            "environment grant."
        ),
    )
    async def promote(
        project: str,
        app_name: str,
        cluster: str | None = None,
        git_organization: str | None = None,
        git_provider: str | None = None,
        dry_run: bool = False,
        idempotency_key: str | None = None,
    ) -> dict:
        return await _invoke_write(
            "promote",
            project=project,
            cluster=cluster,
            dry_run=dry_run,
            idempotency_key=idempotency_key,
            app_name=app_name,
            git_organization=git_organization,
            git_provider=git_provider,
        )

    # -- S6 build operations (FR-S6-020 … FR-S6-051) ---------------------
    # An application's CI build stream is read and (re)triggered through the same
    # Runtime.call() pipeline (Art. I). The CI namespace, cluster, repository URL
    # and credential secret are all resolved server-side; the caller supplies only
    # the app name (and, for a rebuild, an optional ref or prior build). The
    # trigger re-emits the CI dispatcher entry point — never kpack (Art. III).

    @server.tool(
        name="list_builds",
        title="List builds",
        description=(
            "List an application's CI build runs (its build stream) within the "
            "caller's tenant scope, resolved server-side from the app's CI "
            "namespaces. History is best-effort; each build carries its phase, "
            "revision and a machine-readable failure reason on failure."
        ),
    )
    async def list_builds(
        app: str,
        cluster: str | None = None,
        limit: int | None = None,
    ) -> dict:
        identity = _current_identity(settings)
        return await runtime.call(
            "list_builds", identity, _arguments(app=app, cluster=cluster, limit=limit)
        )

    @server.tool(
        name="get_build",
        title="Get build",
        description=(
            "Return a single CI build run of an application by name, within the "
            "caller's tenant scope, with its phase and a machine-readable failure "
            "reason when it failed. Resolved server-side from the app's CI build "
            "stream."
        ),
    )
    async def get_build(app: str, build: str, cluster: str | None = None) -> dict:
        identity = _current_identity(settings)
        return await runtime.call(
            "get_build", identity, _arguments(app=app, build=build, cluster=cluster)
        )

    @server.tool(
        name="get_build_logs",
        title="Get build logs",
        description=(
            "Return a build's logs, bounded to a tail with a server-side cap, so a "
            "failure can be diagnosed without an unbounded payload. Resolved "
            "server-side from the app's CI build stream within the caller's tenant "
            "scope."
        ),
    )
    async def get_build_logs(
        app: str,
        build: str,
        cluster: str | None = None,
        tail_lines: int | None = None,
    ) -> dict:
        identity = _current_identity(settings)
        return await runtime.call(
            "get_build_logs",
            identity,
            _arguments(app=app, build=build, cluster=cluster, tail_lines=tail_lines),
        )

    @server.tool(
        name="rebuild_app",
        title="Rebuild application",
        description=(
            "Re-emit the CI webhook/dispatcher path for an application to rebuild "
            "its image, optionally at a git ref or retrying a prior build's "
            "revision. The repository URL, provider, credential secret and CI "
            "namespace are resolved server-side. Returns an Operation; the server "
            "never submits kpack and inherits the dispatcher's supersede/dedup."
        ),
    )
    async def rebuild_app(
        project: str,
        app: str,
        ref: str | None = None,
        build: str | None = None,
        cluster: str | None = None,
        dry_run: bool = False,
        idempotency_key: str | None = None,
    ) -> dict:
        return await _invoke_write(
            "rebuild_app",
            project=project,
            cluster=cluster,
            dry_run=dry_run,
            idempotency_key=idempotency_key,
            app=app,
            ref=ref,
            build=build,
        )

    # -- S7 guided flows (prompts) (FR-S7-010 … FR-S7-032) ---------------
    # Every catalogued flow (kind: prompt) is served as an MCP prompt. The render
    # path routes through Runtime.render_prompt, so the prompt surface inherits
    # the one governed pipeline (audit + span, bounded args) and adds no bypass;
    # a prompt returns guidance only and performs no operation (FR-S7-010/030/031).
    # Adding or removing a flow is a catalog change, not a code change
    # (FR-S7-020/023); the surface is gated by configuration (FR-S7-041).
    if settings.prompts_enabled:
        def _resolve_identity() -> IdentityContext:
            return _current_identity(settings)

        for _entry in runtime.catalog.prompts():
            server.add_prompt(build_prompt(_entry, runtime, _resolve_identity))

    @server.custom_route("/healthz", methods=["GET"])
    async def healthz(request: Request) -> JSONResponse:  # noqa: ARG001
        return JSONResponse({"status": "ok", "version": settings.version})

    @server.custom_route("/readyz", methods=["GET"])
    async def readyz(request: Request) -> JSONResponse:  # noqa: ARG001
        return JSONResponse({"status": "ready"})

    # -- S5 registration descriptor (FR-S5-010 … FR-S5-012) --------------
    # The AIOps tool-gateway / mcp-broker reads this to register the server as a
    # standard MCP upstream, declaratively. Like the health routes it carries no
    # caller data, so it is public — the broker has no token yet when it reads it.
    @server.custom_route(DESCRIPTOR_PATH, methods=["GET"])
    async def descriptor(request: Request) -> JSONResponse:  # noqa: ARG001
        return JSONResponse(build_registration_descriptor(settings, runtime.catalog))

    return server
