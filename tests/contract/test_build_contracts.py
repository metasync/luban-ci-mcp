"""Contract tests for the S6 build payloads (FR-S6-050, AC-S6-007).

The build status/log payloads are serialized from the ``BuildSummary`` /
``BuildHistory`` / ``BuildLogs`` Pydantic models in ``contracts.py``; these tests
prove the serialized shape validates against the authoritative JSON Schema, so
any drift fails CI (Art. VII). They also pin the reuse the S6 spec promises: the
``operation_kind: webhook`` kind is now populated by the build trigger, and the
Article IV ``Operation`` lifecycle is unchanged.
"""

from __future__ import annotations

import json
from pathlib import Path

import jsonschema

import luban_ci_mcp
from luban_ci_mcp.contracts import BuildHistory, BuildLogs, BuildSummary, Operation, utcnow

CATALOG_PATH = Path(luban_ci_mcp.__file__).parent / "tool_catalog.json"


def _def_wrapper(schema: dict, def_name: str) -> dict:
    """A schema exposing one ``$def`` at the root, mirroring a catalog ``$ref``."""
    return {
        "$schema": schema["$schema"],
        "$id": schema["$id"],
        "$defs": schema["$defs"],
        "$ref": f"#/$defs/{def_name}",
    }


def test_build_summary_validates(validate, schemas: dict[str, dict]) -> None:
    schema = schemas["build.schema.json"]
    summary = BuildSummary(
        name="demo-api-build-1",
        namespace="ci-demo",
        app="api",
        phase="Failed",
        revision="abc1234",
        run_ref="api-main",
        started_at=utcnow(),
        finished_at=utcnow(),
        failure_reason="build_failed",
        labels={"app": "api", "luban-revision": "abc1234"},
    )
    validate(summary.model_dump(mode="json", exclude_none=True), _def_wrapper(schema, "BuildSummary"))


def test_build_summary_without_failure_reason_validates(validate, schemas: dict[str, dict]) -> None:
    """``exclude_none`` drops the optional fields on a succeeded build."""
    summary = BuildSummary(name="run-1", namespace="ci-demo", app="api", phase="Succeeded")
    validate(
        summary.model_dump(mode="json", exclude_none=True),
        _def_wrapper(schemas["build.schema.json"], "BuildSummary"),
    )


def test_build_history_validates(validate, schemas: dict[str, dict]) -> None:
    history = BuildHistory(
        app="api",
        namespaces=["ci-demo"],
        items=[BuildSummary(name="run-1", namespace="ci-demo", app="api", phase="Running")],
    )
    validate(history.model_dump(mode="json", exclude_none=True), schemas["build.schema.json"])


def test_build_logs_validates(validate, schemas: dict[str, dict]) -> None:
    logs = BuildLogs(
        app="api",
        namespace="ci-demo",
        build="run-1",
        tail_lines=200,
        logs="step 1\nstep 2\n",
    )
    validate(
        logs.model_dump(mode="json", exclude_none=True),
        _def_wrapper(schemas["build.schema.json"], "BuildLogs"),
    )


def test_build_logs_rejects_a_zero_bound(validate, schemas: dict[str, dict]) -> None:
    """FR-S6-022: a build log payload always carries a bound of at least one line."""
    logs = BuildLogs(app="api", namespace="ci-demo", build="run-1", tail_lines=0, logs="").model_dump(
        mode="json", exclude_none=True
    )
    validator = jsonschema.Draft202012Validator(
        _def_wrapper(schemas["build.schema.json"], "BuildLogs")
    )
    assert list(validator.iter_errors(logs))


def test_the_webhook_operation_kind_is_populated() -> None:
    """AC-S6-007: the reserved ``webhook`` kind is now used by the build trigger."""
    catalog = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    kinds = {tool["operation_kind"] for tool in catalog["tools"]}
    assert "webhook" in kinds
    trigger = next(tool for tool in catalog["tools"] if tool["operation_kind"] == "webhook")
    assert trigger["name"] == "rebuild_app"
    assert trigger["risk_tier"] == "mutating_snd"


def test_operation_lifecycle_is_unchanged(validate, schemas: dict[str, dict]) -> None:
    """AC-S6-007: the Article IV ``Operation`` contract is reused, not changed."""
    operation = Operation(
        operation_id="rebuild-app-00001",
        tool="rebuild_app",
        phase="submitted",
        submitted_at=utcnow(),
    )
    validate(operation.model_dump(mode="json", exclude_none=True), schemas["operation.schema.json"])
