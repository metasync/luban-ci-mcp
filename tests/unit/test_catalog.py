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


# -- guided flows (prompts) (FR-S7-010 … FR-S7-023 / T-S7-010) -------------

SHIPPED_PROMPTS = {
    "promote_app_to_prod",
    "onboard_dbt_code_location",
    "bootstrap_platform",
    "setup_python_app",
    "rebuild_app",
}


def test_shipped_guided_flows_are_catalogued_prompts(schema_dir: Path) -> None:
    """T-S7-010/020: the shipped flows are catalogued as ``kind: prompt`` entries."""
    catalog = load_catalog(CATALOG_PATH, schema_dir)
    prompts = catalog.prompts()
    assert {entry.name for entry in prompts} == SHIPPED_PROMPTS
    for entry in prompts:
        assert entry.kind == "prompt"
        assert entry.risk_tier == "read_only"  # guidance, not an operation
        assert entry.guides and entry.messages


def test_prompt_is_not_a_callable_and_lookup_is_kind_aware(schema_dir: Path) -> None:
    """FR-S7-010: a prompt is never dispatched through the tool pipeline.

    ``bootstrap_platform`` exists as *both* a tool and a prompt, so the callable
    lookup must resolve the tool and the prompt lookup the prompt.
    """
    catalog = load_catalog(CATALOG_PATH, schema_dir)
    tool = catalog.get("bootstrap_platform")
    assert tool is not None and tool.kind == "tool"
    prompt = catalog.get_prompt("bootstrap_platform")
    assert prompt is not None and prompt.kind == "prompt"


def test_every_guided_flow_references_only_existing_tools(schema_dir: Path) -> None:
    """FR-S7-021 / AC-S7-002: no flow guides a nonexistent tool."""
    catalog = load_catalog(CATALOG_PATH, schema_dir)
    tools = {entry.name for entry in catalog.tools if entry.kind != "prompt"}
    for entry in catalog.prompts():
        assert set(entry.guides) <= tools, f"{entry.name} guides a non-existent tool"


def _catalog_with_prompt(tmp_path: Path, **overrides) -> Path:
    entry = {
        "name": "flow",
        "kind": "prompt",
        "title": "Flow",
        "description": "A guided flow",
        "risk_tier": "read_only",
        "operation_kind": "inline",
        "idempotent": True,
        "tenant_scoped": True,
        "guides": ["whoami"],
        "arg_schema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {"project": {"type": "string"}},
        },
        "messages": [{"role": "user", "content": "Do a thing for {project}"}],
    }
    entry.update(overrides)
    path = tmp_path / "tool_catalog.json"
    path.write_text(
        json.dumps(
            {
                "catalog_version": "0.1.0",
                "tools": [
                    {
                        "name": "whoami",
                        "kind": "resource",
                        "title": "Who",
                        "description": "identity",
                        "risk_tier": "read_only",
                        "operation_kind": "inline",
                        "idempotent": True,
                        "tenant_scoped": False,
                    },
                    entry,
                ],
            }
        ),
        encoding="utf-8",
    )
    return path


def test_a_valid_prompt_loads(tmp_path: Path, schema_dir: Path) -> None:
    catalog = load_catalog(_catalog_with_prompt(tmp_path), schema_dir)
    assert catalog.get_prompt("flow") is not None


@pytest.mark.parametrize(
    ("override", "match"),
    [
        ({"risk_tier": "mutating_snd"}, "must be 'read_only'"),
        ({"guides": []}, "declares no guided tools"),
        ({"guides": ["nope"]}, "guides unknown tool"),
        ({"messages": []}, "declares no messages"),
        (
            {"messages": [{"role": "user", "content": "{undeclared}"}]},
            "undeclared argument",
        ),
    ],
)
def test_invalid_prompt_fails_to_load(
    tmp_path: Path, schema_dir: Path, override: dict, match: str
) -> None:
    """FR-S7-012/020/021/022/032: a hidden-operation or broken flow fails fast."""
    path = _catalog_with_prompt(tmp_path, **override)
    with pytest.raises(CatalogError, match=match):
        load_catalog(path, schema_dir)
