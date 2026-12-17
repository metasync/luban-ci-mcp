"""Tool catalog loading and schema validation (FR-S0-072 / T-S0-012)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import luban_ci_mcp
from luban_ci_mcp.catalog import CatalogError, load_catalog

CATALOG_PATH = Path(luban_ci_mcp.__file__).parent / "tool_catalog.json"


def test_shipped_catalog_loads(schema_dir: Path) -> None:
    catalog = load_catalog(CATALOG_PATH, schema_dir)
    names = {tool.name for tool in catalog.tools}
    assert {"whoami", "get_operation"} <= names
    entry = catalog.get("get_operation")
    assert entry is not None
    assert entry.risk_tier == "read_only"
    assert entry.operation_kind == "k8s_read"
    assert entry.tenant_scoped is True


def test_catalog_get_unknown_returns_none(schema_dir: Path) -> None:
    assert load_catalog(CATALOG_PATH, schema_dir).get("nope") is None


def test_missing_catalog_rejected(tmp_path: Path, schema_dir: Path) -> None:
    with pytest.raises(CatalogError, match="tool catalog not found"):
        load_catalog(tmp_path / "missing.json", schema_dir)


def test_missing_schema_rejected(tmp_path: Path) -> None:
    with pytest.raises(CatalogError, match="catalog schema not found"):
        load_catalog(CATALOG_PATH, tmp_path)


def test_invalid_json_rejected(tmp_path: Path, schema_dir: Path) -> None:
    bad = tmp_path / "tool_catalog.json"
    bad.write_text("{not json", encoding="utf-8")
    with pytest.raises(CatalogError, match="not valid JSON"):
        load_catalog(bad, schema_dir)


def test_schema_invalid_catalog_rejected(tmp_path: Path, schema_dir: Path) -> None:
    bad = tmp_path / "tool_catalog.json"
    bad.write_text(
        json.dumps(
            {
                "catalog_version": "0.1.0",
                "tools": [
                    {
                        "name": "bogus",
                        "kind": "tool",
                        "title": "Bogus",
                        "description": "Bogus tool",
                        "risk_tier": "totally-not-a-tier",
                        "operation_kind": "inline",
                        "idempotent": True,
                        "tenant_scoped": False,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(CatalogError, match="does not satisfy the schema"):
        load_catalog(bad, schema_dir)
