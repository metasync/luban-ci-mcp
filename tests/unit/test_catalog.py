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


# -- risk-tier validation (FR-S3.5-020 / T-S3.5-072) -----------------------


def _catalog_with(tmp_path: Path, risk_tier: str, environment_scope: str) -> Path:
    path = tmp_path / "tool_catalog.json"
    path.write_text(
        json.dumps(
            {
                "catalog_version": "0.1.0",
                "tools": [
                    {
                        "name": "risky",
                        "kind": "tool",
                        "title": "Risky",
                        "description": "A tool whose tier is under test",
                        "risk_tier": risk_tier,
                        "operation_kind": "argo_workflow",
                        "idempotent": True,
                        "tenant_scoped": True,
                        "environment_scope": environment_scope,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    return path


def test_shipped_promote_is_a_prod_tier_tool_scoped_to_prd(schema_dir: Path) -> None:
    """T-S3.5-071/072: ``promote`` declares ``mutating_prod`` and ``prd`` scope."""
    entry = load_catalog(CATALOG_PATH, schema_dir).get("promote")
    assert entry is not None
    assert entry.risk_tier == "mutating_prod"
    assert entry.environment_scope == "prd"


@pytest.mark.parametrize("risk_tier", ["mutating_prod", "destructive"])
def test_a_prod_tier_tool_not_scoped_to_prd_is_rejected(
    tmp_path: Path, schema_dir: Path, risk_tier: str
) -> None:
    """T-S3.5-072: an unenforced (mis-scoped) prod/destructive entry fails to load."""
    bad = _catalog_with(tmp_path, risk_tier, "snd")
    with pytest.raises(CatalogError, match="must be scoped to 'prd'"):
        load_catalog(bad, schema_dir)


@pytest.mark.parametrize("risk_tier", ["mutating_prod", "destructive"])
def test_a_prod_tier_tool_scoped_to_prd_loads(
    tmp_path: Path, schema_dir: Path, risk_tier: str
) -> None:
    catalog = load_catalog(_catalog_with(tmp_path, risk_tier, "prd"), schema_dir)
    assert catalog.get("risky") is not None
