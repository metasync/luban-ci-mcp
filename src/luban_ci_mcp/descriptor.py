"""Registration-descriptor emission (FR-S5-010 … FR-S5-012).

The AIOps tool-gateway / mcp-broker consumes this machine-readable descriptor to
register luban-ci-mcp as a standard MCP upstream — declaratively, from a schema,
without per-integration code (FR-S5-011). It is derived from the tool catalog
plus server configuration and introduces no bespoke protocol: the upstream is the
server's ordinary Streamable HTTP MCP endpoint (FR-S5-010), and the catalog it
pins is the same catalog the MCP surface serves (FR-S5-012).
"""

from __future__ import annotations

import hashlib
import json

from .catalog import Catalog
from .config import Settings

# Version of the registration-descriptor contract this server emits.
DESCRIPTOR_VERSION = "2"

# The route the descriptor is published on, and the health paths it points at.
# The health endpoints already exist on the server (``server.py``); the descriptor
# simply names them so the broker wires liveness/readiness from one artifact.
DESCRIPTOR_PATH = "/descriptor"
LIVE_PATH = "/healthz"
READY_PATH = "/readyz"


def catalog_digest(catalog: Catalog) -> str:
    """The content digest (``sha256:<hex>``) of the tool catalog the server serves.

    Canonicalized (sorted keys, no insignificant whitespace) so the digest pins
    the exact catalog content the broker aggregates, regardless of formatting.
    """
    payload = json.dumps(
        catalog.model_dump(mode="json"), sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return f"sha256:{hashlib.sha256(payload).hexdigest()}"


def _transport_url(settings: Settings) -> str:
    """The full MCP endpoint URL the broker fronts (FR-S5-010).

    Prefers the configured public ``resource_server_url`` (what the broker can
    actually reach in-cluster) and otherwise falls back to the listen address —
    host + ``http_path`` — mirroring how the auth layer derives its resource URL.
    """
    base = settings.resource_server_url or f"http://{settings.host}:{settings.port}"
    return f"{base.rstrip('/')}{settings.http_path}"


def _auth(settings: Settings) -> dict[str, str]:
    """The credential scheme the broker presents (FR-S5-014).

    Bearer when OIDC is configured (the in-cluster posture); ``none`` otherwise
    (local development). Issuer/JWKS/audience are carried so the broker validates
    the token it presents rather than the server trusting broker-supplied context.
    """
    if not settings.auth_enabled:
        return {"scheme": "none"}
    auth = {"scheme": "bearer"}
    if settings.oidc_issuer:
        auth["issuer"] = settings.oidc_issuer
    if settings.oidc_jwks_url:
        auth["jwks_url"] = settings.oidc_jwks_url
    if settings.oidc_audience:
        auth["audience"] = settings.oidc_audience
    return auth


def build_registration_descriptor(settings: Settings, catalog: Catalog) -> dict:
    """Derive the descriptor the AIOps broker registers the server from.

    Everything is derived from the catalog + configuration (FR-S5-011); nothing
    is hardcoded beyond the descriptor-contract version and the server's own
    health paths. The ``prompts`` section reflects the guided-flow surface
    (FR-S7-050): because prompts are catalog entries, ``catalog.digest`` already
    pins their content, so the count is surfaced explicitly for the broker.
    """
    return {
        "descriptor_version": DESCRIPTOR_VERSION,
        "server": {"name": settings.server_name, "version": settings.version},
        "transport": {"type": "streamable-http", "url": _transport_url(settings)},
        "auth": _auth(settings),
        "catalog": {
            "version": catalog.catalog_version,
            "digest": catalog_digest(catalog),
        },
        "prompts": {"count": len(catalog.prompts())},
        "health": {"live_path": LIVE_PATH, "ready_path": READY_PATH},
    }
