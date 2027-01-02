"""Configuration loading and fail-fast validation (FR-S0-020, FR-S0-021)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from luban_ci_mcp.capabilities import build_runtime
from luban_ci_mcp.config import Settings
from luban_ci_mcp.ratelimit import InProcessRateLimitStore, RedisRateLimitStore


def test_defaults_are_local_and_unauthenticated(settings: Settings) -> None:
    assert settings.server_name == "luban-ci-mcp"
    assert settings.transport == "stdio"
    assert settings.auth_enabled is False
    assert settings.catalog_path.exists()
    assert settings.schema_dir.exists()


def test_missing_catalog_fails_fast(tmp_path) -> None:
    with pytest.raises(ValidationError) as excinfo:
        Settings(catalog_path=tmp_path / "does-not-exist.json")
    assert "tool catalog not found" in str(excinfo.value)


def test_jwks_without_issuer_fails_fast() -> None:
    with pytest.raises(ValidationError) as excinfo:
        Settings(oidc_jwks_url="https://idp.example/realms/snd/jwks", oidc_issuer=None)
    assert "OIDC_ISSUER" in str(excinfo.value)


def test_auth_enabled_requires_schema_dir(tmp_path) -> None:
    with pytest.raises(ValidationError) as excinfo:
        Settings(
            oidc_jwks_url="https://idp.example/realms/snd/jwks",
            oidc_issuer="https://idp.example/realms/snd",
            schema_dir=tmp_path / "no-schemas",
        )
    assert "schema directory not found" in str(excinfo.value)


def test_local_config_requires_a_policy_document(tmp_path) -> None:
    with pytest.raises(ValidationError) as excinfo:
        Settings(policy_provider="local-config", policy_path=tmp_path / "absent.json")
    assert "policy document not found" in str(excinfo.value)


def test_allow_all_provider_does_not_require_a_policy_document(tmp_path) -> None:
    settings = Settings(policy_provider="allow-all", policy_path=tmp_path / "absent.json")
    assert settings.policy_provider == "allow-all"


def test_default_policy_provider_is_local_config_with_a_shipped_document(settings) -> None:
    assert settings.policy_provider == "local-config"
    assert settings.policy_path.exists()


def test_rate_limit_defaults_are_conservative(settings) -> None:
    assert settings.rate_limit_window_seconds == 60.0
    assert settings.rate_limit_max_writes == 20


@pytest.mark.parametrize(
    "kwargs",
    [{"rate_limit_window_seconds": 0}, {"rate_limit_max_writes": -1}],
)
def test_invalid_rate_limit_settings_are_rejected(kwargs: dict) -> None:
    with pytest.raises(ValidationError):
        Settings(**kwargs)


# -- S8 shared rate-limit store (FR-S8-030/050) -----------------------------


def test_rate_limit_store_defaults_to_in_process(settings: Settings) -> None:
    """FR-S8-030/050: the shared store is opt-in; the default is in-process."""
    assert settings.rate_limit_store == "in-process"
    assert settings.rate_limit_redis_url is None
    assert settings.rate_limit_redis_prefix == "luban-ci-mcp:ratelimit:"


def test_selecting_the_redis_store_requires_a_url() -> None:
    """FR-S8-050: no hardcoded endpoint — selecting redis without one fails fast."""
    with pytest.raises(ValidationError) as excinfo:
        Settings(rate_limit_store="redis")
    assert "RATE_LIMIT_REDIS_URL" in str(excinfo.value)


def test_the_rate_limit_store_is_environment_driven(monkeypatch) -> None:
    """FR-S8-050: the shared store, its URL and prefix all come from configuration."""
    monkeypatch.setenv("LUBAN_CI_MCP_RATE_LIMIT_STORE", "redis")
    monkeypatch.setenv("LUBAN_CI_MCP_RATE_LIMIT_REDIS_URL", "redis://redis:6379/0")
    monkeypatch.setenv("LUBAN_CI_MCP_RATE_LIMIT_REDIS_PREFIX", "tenant:rl:")

    settings = Settings()

    assert settings.rate_limit_store == "redis"
    assert settings.rate_limit_redis_url == "redis://redis:6379/0"
    assert settings.rate_limit_redis_prefix == "tenant:rl:"


def test_build_runtime_defaults_to_the_in_process_store(settings: Settings) -> None:
    """FR-S8-030/050: unset, the limiter keeps the in-process store."""
    runtime = build_runtime(settings)
    assert isinstance(runtime.limiter._store, InProcessRateLimitStore)


def test_build_runtime_selects_the_shared_store(settings: Settings) -> None:
    """FR-S8-030: configuration — not code — chooses the store behind the limiter."""
    config = settings.model_copy(
        update={"rate_limit_store": "redis", "rate_limit_redis_url": "redis://redis:6379/0"}
    )
    runtime = build_runtime(config)
    assert isinstance(runtime.limiter._store, RedisRateLimitStore)


def test_auth_enabled_when_jwks_present() -> None:
    settings = Settings(
        oidc_jwks_url="https://idp.example/realms/snd/jwks",
        oidc_issuer="https://idp.example/realms/snd",
    )
    assert settings.auth_enabled is True


@pytest.mark.parametrize("port", [0, 70000])
def test_invalid_port_rejected(port: int) -> None:
    with pytest.raises(ValidationError):
        Settings(port=port)


# -- S4 multi-cluster (FR-S4-061) -------------------------------------------


def test_cluster_settings_defaults_are_safe(settings: Settings) -> None:
    """FR-S4-061: the registry key and per-cluster auth mode are configuration."""
    assert settings.cluster_registry_key == "cluster_registry"
    assert settings.cluster_default_auth == "impersonate"


def test_cluster_settings_are_environment_driven(monkeypatch) -> None:
    monkeypatch.setenv("LUBAN_CI_MCP_CLUSTER_REGISTRY_KEY", "clusters")
    monkeypatch.setenv("LUBAN_CI_MCP_CLUSTER_DEFAULT_AUTH", "oidc")
    settings = Settings()
    assert settings.cluster_registry_key == "clusters"
    assert settings.cluster_default_auth == "oidc"


def test_cluster_default_auth_rejects_an_unknown_mode() -> None:
    with pytest.raises(ValidationError):
        Settings(cluster_default_auth="kerberos")


# -- S5 AIOps integration settings (FR-S5-061) ------------------------------


def test_s5_settings_defaults_are_safe(settings: Settings) -> None:
    """FR-S5-061: the S5 seams default to the self-contained, offline posture —
    no policy-center endpoint/token, no degrade, local in-memory approvals."""
    assert settings.policy_center_endpoint is None
    assert settings.policy_center_token is None
    assert settings.policy_center_timeout_seconds == 5.0
    assert settings.policy_center_degrade_to_local_config is False
    assert settings.approval_provider == "in-memory"
    assert settings.approval_endpoint is None
    assert settings.approval_timeout_seconds == 3600.0


def test_s5_settings_are_environment_driven(monkeypatch) -> None:
    """FR-S5-061: the provider, endpoint, auth and timeouts all come from
    configuration (prefix ``LUBAN_CI_MCP_``) — nothing is hardcoded."""
    monkeypatch.setenv("LUBAN_CI_MCP_POLICY_PROVIDER", "policy-center")
    monkeypatch.setenv("LUBAN_CI_MCP_POLICY_CENTER_ENDPOINT", "https://pc.example/policy/evaluate")
    monkeypatch.setenv("LUBAN_CI_MCP_POLICY_CENTER_TOKEN", "svc-token")
    monkeypatch.setenv("LUBAN_CI_MCP_POLICY_CENTER_TIMEOUT_SECONDS", "2.5")
    monkeypatch.setenv("LUBAN_CI_MCP_POLICY_CENTER_DEGRADE_TO_LOCAL_CONFIG", "true")
    monkeypatch.setenv("LUBAN_CI_MCP_APPROVAL_PROVIDER", "policy-center")
    monkeypatch.setenv("LUBAN_CI_MCP_APPROVAL_ENDPOINT", "https://pc.example/approvals")
    monkeypatch.setenv("LUBAN_CI_MCP_APPROVAL_TIMEOUT_SECONDS", "600")

    settings = Settings()

    assert settings.policy_provider == "policy-center"
    assert settings.policy_center_endpoint == "https://pc.example/policy/evaluate"
    assert settings.policy_center_token == "svc-token"
    assert settings.policy_center_timeout_seconds == 2.5
    assert settings.policy_center_degrade_to_local_config is True
    assert settings.approval_provider == "policy-center"
    assert settings.approval_endpoint == "https://pc.example/approvals"
    assert settings.approval_timeout_seconds == 600.0


def test_selecting_the_policy_center_provider_requires_an_endpoint() -> None:
    """FR-S5-061: there is no hardcoded endpoint — selecting the provider without
    one fails fast rather than falling back to a built-in URL."""
    with pytest.raises(ValidationError) as excinfo:
        Settings(policy_provider="policy-center")
    assert "POLICY_CENTER_ENDPOINT" in str(excinfo.value)


def test_selecting_the_policy_center_approval_provider_requires_an_endpoint() -> None:
    with pytest.raises(ValidationError) as excinfo:
        Settings(approval_provider="policy-center")
    assert "APPROVAL_ENDPOINT" in str(excinfo.value)


def test_settings_select_the_delegating_providers() -> None:
    """FR-S5-061: configuration — not code — chooses the delegating providers."""
    config = Settings(
        policy_provider="policy-center",
        policy_center_endpoint="https://pc.example/policy/evaluate",
        approval_provider="policy-center",
        approval_endpoint="https://pc.example/approvals",
    )
    runtime = build_runtime(config)
    assert runtime.policy.name == "policy-center"
    assert runtime.approvals.name == "policy-center"


# -- S6 build surface settings (FR-S6-051) ----------------------------------


def test_build_settings_defaults_are_safe(settings: Settings) -> None:
    """FR-S6-051: the build stream, dispatcher entry point and log cap are all
    configuration with safe defaults — nothing is hardcoded in a handler."""
    assert settings.build_app_label == "app"
    assert settings.build_revision_label == "luban-revision"
    assert settings.build_supersede_key_label == "luban-supersede-key"
    assert settings.build_dispatch_template == "luban-pipeline-dispatcher-template"
    assert settings.build_git_creds_secret == "github-creds"
    assert settings.build_default_git_ref == "refs/heads/main"
    assert settings.build_log_default_lines == 200
    assert settings.build_log_max_lines == 2000


def test_build_settings_are_environment_driven(monkeypatch) -> None:
    """FR-S6-051: the entry point, log cap and labels come from configuration."""
    monkeypatch.setenv("LUBAN_CI_MCP_BUILD_DISPATCH_TEMPLATE", "tenant-dispatcher")
    monkeypatch.setenv("LUBAN_CI_MCP_BUILD_LOG_DEFAULT_LINES", "50")
    monkeypatch.setenv("LUBAN_CI_MCP_BUILD_LOG_MAX_LINES", "500")
    monkeypatch.setenv("LUBAN_CI_MCP_BUILD_APP_LABEL", "tenant-app")

    settings = Settings()

    assert settings.build_dispatch_template == "tenant-dispatcher"
    assert settings.build_log_default_lines == 50
    assert settings.build_log_max_lines == 500
    assert settings.build_app_label == "tenant-app"


def test_build_log_default_must_not_exceed_the_max() -> None:
    """FR-S6-022: the default tail can never exceed the server-side cap."""
    with pytest.raises(ValidationError) as excinfo:
        Settings(build_log_default_lines=5000, build_log_max_lines=2000)
    assert "BUILD_LOG_DEFAULT_LINES" in str(excinfo.value)
