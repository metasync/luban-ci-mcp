"""Tool catalog loading and schema validation (FR-S0-072)."""

from __future__ import annotations

import json
from pathlib import Path

import jsonschema
from pydantic import BaseModel, ConfigDict, Field

CATALOG_SCHEMA_FILE = "tool-catalog.schema.json"

# Risk tiers whose capabilities always operate on production. The runtime pins
# such a capability's effective environment to ``prd`` (so its ``prd`` grant is
# enforced); a catalog that scopes one elsewhere is therefore inconsistent and is
# rejected at load time (FR-S3.5-012/020, Art. X).
PROD_TIERS = frozenset({"mutating_prod", "destructive"})


class CatalogError(Exception):
    """Raised when the catalog is missing, unreadable, or schema-invalid."""


class CatalogEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    kind: str
    title: str
    description: str
    risk_tier: str
    operation_kind: str
    requires_approval: bool = False
    idempotent: bool
    tenant_scoped: bool
    environment_scope: str = "none"
    required_scope: str | None = None
    mutates: list[str] = Field(default_factory=list)
    arg_schema: dict | None = None
    result_schema: dict | None = None


class Catalog(BaseModel):
    model_config = ConfigDict(extra="forbid")

    catalog_version: str
    tools: list[CatalogEntry]

    def get(self, name: str) -> CatalogEntry | None:
        return next((t for t in self.tools if t.name == name), None)


def validate_risk_tier(entry: CatalogEntry) -> None:
    """Reject a prod/destructive entry that contradicts its declared tier.

    A ``mutating_prod``/``destructive`` capability operates on production, so it
    must declare ``environment_scope: 'prd'``; the runtime pins its effective
    environment to ``prd`` regardless (FR-S3.5-012/020). An entry scoped
    elsewhere would be silently unenforced, so loading fails fast (Art. VII/X).
    """
    if entry.risk_tier in PROD_TIERS and entry.environment_scope != "prd":
        raise CatalogError(
            f"tool '{entry.name}' declares risk tier '{entry.risk_tier}' but "
            f"environment_scope '{entry.environment_scope}'; a prod-tier tool must "
            "be scoped to 'prd'"
        )


def load_catalog(catalog_path: Path, schema_dir: Path) -> Catalog:
    """Load and validate the tool catalog.

    Invalid catalogs are rejected at startup (FR-S0-012) so a misconfiguration
    fails fast rather than silently exposing the wrong surface.
    """
    if not catalog_path.exists():
        raise CatalogError(f"tool catalog not found: {catalog_path}")
    schema_file = schema_dir / CATALOG_SCHEMA_FILE
    if not schema_file.exists():
        raise CatalogError(f"catalog schema not found: {schema_file}")

    try:
        document = json.loads(catalog_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise CatalogError(f"tool catalog is not valid JSON: {exc}") from exc

    schema = json.loads(schema_file.read_text(encoding="utf-8"))
    try:
        jsonschema.validate(instance=document, schema=schema)
    except jsonschema.ValidationError as exc:
        raise CatalogError(f"tool catalog does not satisfy the schema: {exc.message}") from exc

    try:
        catalog = Catalog.model_validate(document)
    except Exception as exc:  # pragma: no cover - schema validation should catch this first
        raise CatalogError(f"tool catalog could not be parsed: {exc}") from exc

    for entry in catalog.tools:
        validate_risk_tier(entry)
    return catalog
