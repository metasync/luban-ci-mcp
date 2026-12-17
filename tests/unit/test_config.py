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
