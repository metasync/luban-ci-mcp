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
    resource_server_url: str | None = None

    # --- Paths ---
    catalog_path: Path = Field(default_factory=_default_catalog_path)
    schema_dir: Path = Field(default_factory=_default_schema_dir)

    # --- Tenancy fallbacks (used when the token carries no explicit grants) ---
    default_tenants: list[str] = Field(default_factory=list)
    default_environments: list[Literal["snd", "prd"]] = Field(default_factory=list)
    default_clusters: list[str] = Field(default_factory=list)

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
        if self.auth_enabled and not self.schema_dir.exists():
            raise ValueError(
                f"schema directory not found: {self.schema_dir} "
                "(set LUBAN_CI_MCP_SCHEMA_DIR in the container image)"
            )
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
