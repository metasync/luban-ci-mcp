"""Configuration loading and fail-fast validation (FR-S0-020, FR-S0-021)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from luban_ci_mcp.config import Settings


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
