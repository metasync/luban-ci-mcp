"""Runtime configuration for luban-ci-mcp.

All settings are environment-driven (prefix ``LUBAN_CI_MCP_``) so the same image
runs unchanged in dev and in-cluster. No cluster, tenant, or environment value is
hardcoded (FR-S0-020).
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from . import __version__


def _default_catalog_path() -> Path:
    return Path(__file__).parent / "tool_catalog.json"


def _default_schema_dir() -> Path:
    """Locate the authoritative schemas.

    Schemas live in ``<repo>/shared/contracts/schemas`` (single source of truth,
    Art. VII). In a container image the directory is copied and pointed at via
    ``LUBAN_CI_MCP_SCHEMA_DIR``.
    """
    candidate = Path(__file__).resolve().parents[2] / "shared" / "contracts" / "schemas"
    return candidate


def _default_policy_path() -> Path:
    return Path(__file__).parent / "policy.json"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="LUBAN_CI_MCP_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    server_name: str = "luban-ci-mcp"
    version: str = __version__

    transport: Literal["stdio", "streamable-http"] = "stdio"
    host: str = "127.0.0.1"
    port: int = Field(default=8000, ge=1, le=65535)
    http_path: str = "/mcp"

    # --- Identity / OIDC (FR-S0-030/031) ---
    # When `oidc_jwks_url` is set, bearer authentication is enforced.
    oidc_issuer: str | None = None
    oidc_jwks_url: str | None = None
    oidc_audience: str | None = None
    # The authorization-server URL advertised in the OAuth metadata. Defaults to
    # `oidc_issuer`; set it when the issuer is not itself a URL (e.g. the AIOps
    # identity-broker's `luban-identity-broker` string) — the verifier still
    # matches `oidc_issuer` exactly (FR-S5-040).
    oidc_issuer_url: str | None = None
    resource_server_url: str | None = None

    # --- Paths ---
    catalog_path: Path = Field(default_factory=_default_catalog_path)
    schema_dir: Path = Field(default_factory=_default_schema_dir)

    # --- S3.5 run-time authorization (FR-S3.5-030 … FR-S3.5-033) ---
    # Which PolicyDecisionProvider is live. `local-config` evaluates the committed
    # declarative policy document; `policy-center` delegates the decision to the
    # AIOps policy-center (S5, fail-closed); `allow-all` is the S0 stub (local
    # development only). Selected server-side — no handler branches on it
    # (FR-S3.5-032, FR-S5-020).
    policy_provider: Literal["allow-all", "local-config", "policy-center"] = "local-config"
    # The committed, config-referenced policy document. Server-side configuration
    # only — never caller-supplied (Art. VIII). Required when `local-config` is
    # live, and when the policy-center degrade is enabled.
    policy_path: Path = Field(default_factory=_default_policy_path)

    # --- S5 policy-center delegation (FR-S5-020 … FR-S5-024) ---
    # The policy-center `POST /policy/evaluate` endpoint the provider calls. The
    # credential is a service identity, never caller-supplied (Art. V/VIII).
    policy_center_endpoint: str | None = None
    policy_center_token: str | None = None
    # Bounded timeout on the synchronous decision call (FR-S5-022).
    policy_center_timeout_seconds: float = Field(default=5.0, gt=0)
    # Off by default: a policy-center failure denies (fail-closed). When a
    # deployment opts in, it degrades to `local-config` — bounded and audited
    # each time it fires (FR-S5-022, §8 decision 7).
    policy_center_degrade_to_local_config: bool = False

    # --- S5 approval path (FR-S5-030 … FR-S5-034) ---
    # Which ApprovalProvider holds a `require_approval` call: the self-contained
    # `in-memory` provider (the default) or the AIOps policy-center (SPEC-089).
    approval_provider: Literal["in-memory", "policy-center"] = "in-memory"
    # Base URL of the policy-center approval API; required when the policy-center
    # approval provider is live.
    approval_endpoint: str | None = None
    # How long a pending approval stays grantable before it expires.
    approval_timeout_seconds: float = Field(default=3600.0, gt=0)

    # --- S3.5 per-principal rate limiting (FR-S3.5-040 … FR-S3.5-042) ---
    # Per-(principal, tool) limits applied to write tiers before submit; read-only
    # calls and `dry_run` are not throttled. `rate_limit_max_writes` of 0 disables
    # the limiter (an explicit deployment choice); the defaults are conservative.
    rate_limit_window_seconds: float = Field(default=60.0, gt=0)
    rate_limit_max_writes: int = Field(default=20, ge=0)
    # S8 shared store behind the limiter (FR-S8-030/050): `in-process` is the
    # default (single-replica/dev, unchanged behaviour); `redis` makes the limit
    # hold across replicas. The URL is required when the shared store is selected;
    # the prefix lets one Redis back several deployments.
    rate_limit_store: Literal["in-process", "redis"] = "in-process"
    rate_limit_redis_url: str | None = None
    rate_limit_redis_prefix: str = "luban-ci-mcp:ratelimit:"

    # --- Tenancy fallbacks (used when the token carries no explicit grants) ---
    default_tenants: list[str] = Field(default_factory=list)
    default_environments: list[Literal["snd", "prd"]] = Field(default_factory=list)
    default_clusters: list[str] = Field(default_factory=list)

    # --- S1 read surface (FR-S1-030 … FR-S1-037) ---
    # Namespaces the read client discovers from/talks to. All are configuration,
    # never caller-supplied (Art. VIII).
    platform_argocd_namespace: str = "argocd"
    platform_gateway_namespace: str = "gateway"
    platform_luban_config_namespace: str = "luban-ci"
    platform_luban_config_name: str = "luban-config"
    # Gateway application whose `<app>-registry` ConfigMap records platforms.
    platform_registry_app: str = "dagster-gateway"
    platform_code_location_configmap: str = "dagster-workspace"
    # App-type ConfigMaps layered on top of `luban-config` when reconstructing
    # the cluster-scope configuration.
    platform_app_type_configmaps: list[str] = Field(default_factory=list)
    # Workflow reads happen in `ci-*` namespaces plus this system namespace.
    workflow_namespace_prefix: str = "ci-"
    workflow_system_namespace: str = "luban-ci"
    # Upper bound of the (TTL-bounded) workflow retention window, echoed to callers.
    workflow_retention_window_hours: int = Field(default=24, ge=0)

    # --- S2 sandbox write surface (FR-S2-010 … FR-S2-015, FR-S2-030 … FR-S2-041) ---
    # Which OperationBackend is live. Tests/local runs keep the mock; production
    # selects the Argo-backed backend. No handler branches on this (FR-S2-015).
    operation_backend: Literal["mock", "argo"] = "mock"
    # Namespace the submitted Workflow objects are created in. Resolved server-side
    # from configuration — a caller-supplied namespace is rejected (FR-S2-013).
    # WorkflowTemplates are namespaced, so submissions must land beside them.
    workflow_submit_namespace: str = "luban-ci"
    # Attribution + idempotency labels stamped on every submitted workflow
    # (FR-S2-012). Label keys are configuration so a deployment can align them
    # with the platform's conventions.
    attribution_requested_by_label: str = "luban.io/requested-by"
    attribution_on_behalf_of_label: str = "luban.io/on-behalf-of"
    idempotency_label: str = "luban.io/idempotency-key"
    # Optional Argo Workflows UI base URL; when set, submissions expose
    # `links.workflow_url`/`links.logs_url` (FR-S2-011).
    workflow_ui_base_url: str | None = None

    # --- S6 build surface (FR-S6-020 … FR-S6-051) ---
    # The labels a CI build run carries, so an app's build stream is resolvable
    # server-side (FR-S6-020). Label keys are configuration so a deployment can
    # align them with the CI conventions.
    build_app_label: str = "app"
    build_revision_label: str = "luban-revision"
    build_supersede_key_label: str = "luban-supersede-key"
    # Bounded logs (FR-S6-022): the tail a caller gets by default, and the hard
    # server-side cap no caller value can exceed.
    build_log_default_lines: int = Field(default=200, ge=1)
    build_log_max_lines: int = Field(default=2000, ge=1)
    # The CI **dispatcher entry point** the trigger re-emits — the same
    # WorkflowTemplate the GitHub sensor drives (FR-S6-011/051). Resolved
    # server-side from configuration; no caller value can override it.
    build_dispatch_template: str = "luban-pipeline-dispatcher-template"
    # The Git credential Secret the dispatcher consumes; a server-side name, never
    # a caller value (FR-S6-042/051).
    build_git_creds_secret: str = "github-creds"
    # The git ref a rebuild falls back to when the caller names none.
    build_default_git_ref: str = "refs/heads/main"

    # --- S7 guided flows (prompts) (FR-S7-041) ---
    # Whether the MCP prompt surface is advertised. Enabled by default (the flows
    # are guidance only and add no capability); a deployment may switch it off.
    # The flows themselves are catalog entries, never hardcoded here.
    prompts_enabled: bool = True

    # --- S4 multi-cluster (FR-S4-010 … FR-S4-041) ---
    # The `luban-config` ConfigMap key holding the cluster registry (name →
    # descriptor). The registry is configuration, never caller-supplied
    # (FR-S4-010, Art. VIII).
    cluster_registry_key: str = "cluster_registry"
    # Default per-cluster auth mode when a descriptor does not declare one:
    # `impersonate` (the server SA impersonates the caller) or `oidc` (forward the
    # caller's bearer token). `impersonate` is the safe default — it needs no
    # trusting-cluster OIDC setup (FR-S4-030/031).
    cluster_default_auth: Literal["oidc", "impersonate"] = "impersonate"

    # --- S3 platform bootstrap & readiness (FR-S3-010 … FR-S3-042) ---
    # The platform-maintained status marker ConfigMap. Its presence is the
    # authoritative readiness signal (FR-S3-011); it is read from the Luban CI
    # namespace (`platform_luban_config_namespace`).
    platform_status_configmap: str = "luban-platform-status"
    # The `platform:admin` scope a principal must hold to run `bootstrap_platform`
    # (FR-S3-040). Enforced as a coarse guard; platform RBAC stays the truth.
    platform_admin_scope: str = "platform:admin"
    # Bounded, config-derived defaults for the org-scoped bring-up (FR-S3-021).
    bootstrap_default_git_provider: str = "azure"
    bootstrap_project_name: str = "luban-infra"
    bootstrap_default_git_organization: str = ""
    # Roles applied to the local-development identity when authentication is
    # disabled, so the `platform:admin` scope can be exercised locally (FR-S3-040).
    default_roles: list[str] = Field(default_factory=list)

    # --- Observability (FR-S0-061) ---
    otel_service_name: str = "luban-ci-mcp"
    otel_exporter_otlp_endpoint: str | None = None
    audit_sink: Literal["stderr", "stdout", "none"] = "stderr"

    @property
    def auth_enabled(self) -> bool:
        return bool(self.oidc_jwks_url)

    @model_validator(mode="after")
    def _validate(self) -> "Settings":
        if self.auth_enabled and not self.oidc_issuer:
            raise ValueError(
                "LUBAN_CI_MCP_OIDC_ISSUER is required when LUBAN_CI_MCP_OIDC_JWKS_URL is set"
            )
        if not self.catalog_path.exists():
            raise ValueError(f"tool catalog not found: {self.catalog_path}")
        if self.policy_provider == "local-config" and not self.policy_path.exists():
            raise ValueError(f"policy document not found: {self.policy_path}")
        if self.policy_provider == "policy-center":
            if not self.policy_center_endpoint:
                raise ValueError(
                    "LUBAN_CI_MCP_POLICY_CENTER_ENDPOINT is required when "
                    "LUBAN_CI_MCP_POLICY_PROVIDER is 'policy-center'"
                )
            if self.policy_center_degrade_to_local_config and not self.policy_path.exists():
                raise ValueError(f"policy document not found: {self.policy_path}")
        if self.approval_provider == "policy-center" and not self.approval_endpoint:
            raise ValueError(
                "LUBAN_CI_MCP_APPROVAL_ENDPOINT is required when "
                "LUBAN_CI_MCP_APPROVAL_PROVIDER is 'policy-center'"
            )
        if self.auth_enabled and not self.schema_dir.exists():
            raise ValueError(
                f"schema directory not found: {self.schema_dir} "
                "(set LUBAN_CI_MCP_SCHEMA_DIR in the container image)"
            )
        if self.rate_limit_store == "redis" and not self.rate_limit_redis_url:
            raise ValueError(
                "LUBAN_CI_MCP_RATE_LIMIT_REDIS_URL is required when "
                "LUBAN_CI_MCP_RATE_LIMIT_STORE is 'redis'"
            )
        if self.build_log_default_lines > self.build_log_max_lines:
            raise ValueError(
                "LUBAN_CI_MCP_BUILD_LOG_DEFAULT_LINES must not exceed "
                "LUBAN_CI_MCP_BUILD_LOG_MAX_LINES"
            )
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
