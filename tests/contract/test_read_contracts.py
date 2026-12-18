"""Contract tests for the S1 read payloads (FR-S1-050, AC-S1-005 / T-S1-010…014, T-S1-051).

Each payload the read surface emits is serialized from a Pydantic model in
``contracts.py``; these tests prove the serialized shape validates against the
authoritative JSON Schemas, so any drift fails CI (Art. VII).
"""

from __future__ import annotations

import json
from pathlib import Path

import jsonschema

import luban_ci_mcp
from luban_ci_mcp.contracts import (
    ApplicationInventory,
    ApplicationSummary,
    ClusterConfig,
    CodeLocationEntry,
    CodeLocationRegistry,
    PlatformRegistry,
    Tenant,
    TenantInventory,
    WorkflowHistory,
    WorkflowSummary,
    utcnow,
)

CATALOG_PATH = Path(luban_ci_mcp.__file__).parent / "tool_catalog.json"


def _def_wrapper(schema: dict, def_name: str) -> dict:
    """A schema exposing one ``$def`` at the root, mirroring a catalog ``$ref``."""
    return {
        "$schema": schema["$schema"],
        "$id": schema["$id"],
        "$defs": schema["$defs"],
        "$ref": f"#/$defs/{def_name}",
    }


def test_workflow_history_and_summary_validate(validate, schemas: dict[str, dict]) -> None:
    schema = schemas["workflow-summary.schema.json"]
    summary = WorkflowSummary(
        name="demo-run-1",
        namespace="ci-demo",
        phase="Succeeded",
        started_at=utcnow(),
        finished_at=utcnow(),
        labels={"luban.io/project": "demo"},
    )

    validate(summary.model_dump(mode="json", exclude_none=True), _def_wrapper(schema, "WorkflowSummary"))
    validate(
        WorkflowHistory(items=[summary], retention_window_hours=24).model_dump(
            mode="json", exclude_none=True
        ),
        schema,
    )


def test_application_inventory_and_summary_validate(validate, schemas: dict[str, dict]) -> None:
    schema = schemas["application-summary.schema.json"]
    summary = ApplicationSummary(
        name="snd-demo-api",
        namespace="argocd",
        project="snd-demo",
        destination_namespace="snd-demo",
        sync_status="Synced",
        health_status="Healthy",
    )

    validate(
        summary.model_dump(mode="json", exclude_none=True),
        _def_wrapper(schema, "ApplicationSummary"),
    )
    validate(
        ApplicationInventory(items=[summary]).model_dump(mode="json", exclude_none=True),
        schema,
    )


def test_platform_registry_payload_validates(validate, schemas: dict[str, dict]) -> None:
    registry = PlatformRegistry(
        source="dagster-gateway-registry",
        namespace="gateway",
        platforms=[{"name": "payments", "version": "1.2.3"}],
    )
    validate(registry.model_dump(mode="json", exclude_none=True), schemas["platform-registry.schema.json"])


def test_code_location_registry_payload_validates(validate, schemas: dict[str, dict]) -> None:
    registry = CodeLocationRegistry(
        source="dagster-workspace",
        namespace="snd-demo",
        code_locations=[CodeLocationEntry(name="payments", load_from=["python_module:payments"])],
    )
    validate(
        registry.model_dump(mode="json", exclude_none=True),
        schemas["code-location-registry.schema.json"],
    )


def test_tenant_inventory_and_tenant_validate(validate, schemas: dict[str, dict]) -> None:
    schema = schemas["tenant.schema.json"]
    tenant = Tenant(
        project="demo",
        environments=["snd"],
        namespaces=["ci-demo", "snd-demo"],
        appproject="snd-demo",
    )

    validate(tenant.model_dump(mode="json", exclude_none=True), _def_wrapper(schema, "Tenant"))
    validate(
        TenantInventory(items=[tenant]).model_dump(mode="json", exclude_none=True),
        schema,
    )


def test_cluster_config_payload_validates(validate, schemas: dict[str, dict]) -> None:
    config = ClusterConfig(source="luban-config", cluster="snd", values={"cluster_name": "snd"})
    validate(config.model_dump(mode="json", exclude_none=True), schemas["cluster-config.schema.json"])


def test_every_catalog_result_ref_points_to_a_shipped_schema(schemas: dict[str, dict]) -> None:
    """AC-S1-005: no catalog entry references a schema that is not shipped."""
    catalog = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    for tool in catalog["tools"]:
        result_schema = tool.get("result_schema") or {}
        ref = result_schema.get("$ref")
        if ref is None:
            continue
        file_name = ref.split("#", 1)[0]
        assert file_name in schemas, f"{tool['name']} references a missing schema '{file_name}'"
        jsonschema.Draft202012Validator.check_schema(schemas[file_name])
