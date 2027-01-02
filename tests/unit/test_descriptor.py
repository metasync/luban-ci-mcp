"""Registration-descriptor emission (FR-S5-010 … FR-S5-012 / T-S5-010).

The descriptor is what the AIOps tool-gateway / mcp-broker registers the server
from, so it must (a) validate against its own contract and (b) be *derived* from
the catalog + configuration — never a second, hand-maintained tool list.
"""

from __future__ import annotations

from luban_ci_mcp.catalog import Catalog, load_catalog
from luban_ci_mcp.config import Settings
from luban_ci_mcp.descriptor import (
    DESCRIPTOR_PATH,
    LIVE_PATH,
    READY_PATH,
    build_registration_descriptor,
    catalog_digest,
)


def _catalog(settings: Settings) -> Catalog:
    return load_catalog(settings.catalog_path, settings.schema_dir)


def test_emitted_descriptor_validates_against_its_schema(
    settings: Settings, validate, schemas: dict[str, dict]
) -> None:
    """T-S5-010 / AC-S5-009: the emitted descriptor conforms to its contract."""
    descriptor = build_registration_descriptor(settings, _catalog(settings))
    validate(descriptor, schemas["registration-descriptor.schema.json"])


def test_descriptor_is_derived_from_configuration_and_the_catalog(
    settings: Settings,
) -> None:
    """T-S5-010/012: every field traces to the catalog or server configuration."""
    catalog = _catalog(settings)
    descriptor = build_registration_descriptor(settings, catalog)

    assert descriptor["server"] == {
        "name": settings.server_name,
        "version": settings.version,
    }
    # Only the standard streamable-http MCP transport is exposed (FR-S5-010).
    assert descriptor["transport"]["type"] == "streamable-http"
    assert descriptor["transport"]["url"] == (
        f"http://{settings.host}:{settings.port}{settings.http_path}"
    )
    # No OIDC configured in the offline defaults → an unauthenticated upstream.
    assert descriptor["auth"] == {"scheme": "none"}
    # The versioned catalog reference is the same one the MCP surface serves.
    assert descriptor["catalog"]["version"] == catalog.catalog_version
    assert descriptor["catalog"]["digest"] == catalog_digest(catalog)
    # The prompt surface is reflected too (FR-S7-050).
    assert descriptor["prompts"] == {"count": len(catalog.prompts())}
    assert descriptor["health"] == {"live_path": LIVE_PATH, "ready_path": READY_PATH}
    assert DESCRIPTOR_PATH == "/descriptor"


def test_transport_url_prefers_the_public_resource_server_url(settings: Settings) -> None:
    """FR-S5-010: the broker fronts the reachable URL, not the listen address."""
    public = settings.model_copy(update={"resource_server_url": "https://ci.example"})
    descriptor = build_registration_descriptor(public, _catalog(public))
    assert descriptor["transport"]["url"] == "https://ci.example/mcp"


def test_bearer_auth_carries_the_oidc_details(validate, schemas: dict[str, dict]) -> None:
    """FR-S5-014: with OIDC enabled the descriptor names the bearer scheme."""
    secured = Settings(
        audit_sink="none",
        oidc_issuer="https://idp.example/realms/snd",
        oidc_jwks_url="https://idp.example/realms/snd/protocol/openid-connect/certs",
        oidc_audience="luban-ci-mcp",
    )
    descriptor = build_registration_descriptor(secured, _catalog(secured))
    validate(descriptor, schemas["registration-descriptor.schema.json"])
    assert descriptor["auth"] == {
        "scheme": "bearer",
        "issuer": "https://idp.example/realms/snd",
        "jwks_url": "https://idp.example/realms/snd/protocol/openid-connect/certs",
        "audience": "luban-ci-mcp",
    }


def test_catalog_digest_is_stable_and_content_addressed(settings: Settings) -> None:
    """FR-S5-012: the digest pins the served catalog, changing only with content."""
    catalog = _catalog(settings)
    digest = catalog_digest(catalog)

    assert digest == catalog_digest(catalog)  # deterministic
    assert digest.startswith("sha256:")
    assert len(digest) == len("sha256:") + 64

    other = Catalog(catalog_version=catalog.catalog_version, tools=[])
    assert catalog_digest(other) != digest
