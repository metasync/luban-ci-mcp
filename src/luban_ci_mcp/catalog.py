"""Tool catalog loading and schema validation (FR-S0-072)."""

from __future__ import annotations

import json
from pathlib import Path

import jsonschema
from pydantic import BaseModel, ConfigDict, Field

CATALOG_SCHEMA_FILE = "tool-catalog.schema.json"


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
        return Catalog.model_validate(document)
    except Exception as exc:  # pragma: no cover - schema validation should catch this first
        raise CatalogError(f"tool catalog could not be parsed: {exc}") from exc
