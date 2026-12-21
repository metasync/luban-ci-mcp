"""Contract tests (AC-008 / T-S0-070).

Every payload the server emits is serialized from a Pydantic model in
``contracts.py``; these tests prove those payloads validate against the
authoritative JSON Schemas in ``shared/contracts/schemas``. Any drift fails CI.
"""

from __future__ import annotations

import json
from pathlib import Path

import jsonschema
import pytest

import luban_ci_mcp
from luban_ci_mcp.contracts import (
    AgentIdentity,
    AuditEvent,
    Decision,
    IdentityContext,
    Operation,
    OperationError,
    OperationLinks,
    OperationStep,
    Principal,
    Target,
    utcnow,
)

CATALOG_PATH = Path(luban_ci_mcp.__file__).parent / "tool_catalog.json"


def test_every_shipped_schema_is_valid_2020_12(schemas: dict[str, dict]) -> None:
    assert schemas, "no schemas discovered under shared/contracts/schemas"
    for name, schema in schemas.items():
        jsonschema.Draft202012Validator.check_schema(schema)
        assert name.endswith(".schema.json")


def test_shipped_catalog_validates_against_its_schema(schemas: dict[str, dict]) -> None:
    document = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    jsonschema.validate(document, schemas["tool-catalog.schema.json"])


def test_identity_context_payloads_validate(validate, schemas: dict[str, dict]) -> None:
    schema = schemas["identity-context.schema.json"]

    human = IdentityContext(
        subject="user-1",
        kind="human",
        display_name="Ada",
        auth_method="oidc",
        groups=["luban-dev"],
        roles=["developer"],
        tenant_grants=["demo"],
        environments=["snd"],
        clusters=["snd"],
    )
    agent = IdentityContext(
        subject="agent:triage",
        kind="agent",
        auth_method="client_credentials",
        agent=AgentIdentity(agent_id="agent:triage", name="triage", owner="platform"),
        tenant_grants=["demo"],
        on_behalf_of="user-1",
    )

    for context in (human, agent):
        validate(context.model_dump(mode="json", exclude_none=True), schema)


@pytest.mark.parametrize(
    "phase",
    ["submitted", "running", "succeeded", "failed", "partial", "cancelled"],
)
def test_operation_payloads_validate(validate, schemas: dict[str, dict], phase: str) -> None:
    now = utcnow()
    extra: dict = {}
    if phase == "partial":
        extra = {
            "error": OperationError(code="cost-limit-exceeded", message="stopped after 1 of 2"),
            "result": {"created": 1, "skipped": 1},
        }
    operation = Operation(
        operation_id="mock-000001",
        tool="promote_app",
        phase=phase,
        target=Target(project="demo", environment="snd", cluster="snd"),
        submitted_at=now,
        updated_at=now,
        finished_at=now if phase in {"succeeded", "failed", "partial", "cancelled"} else None,
        steps=[
            OperationStep(name="prepare", phase="succeeded", finished_at=now),
            OperationStep(name="apply", phase="running"),
        ],
        links=OperationLinks(workflow_url="https://argo.example/workflows/demo"),
        **extra,
    )
    validate(
        operation.model_dump(mode="json", exclude_none=True),
        schemas["operation.schema.json"],
    )


def test_audit_event_payloads_validate(validate, schemas: dict[str, dict]) -> None:
    schema = schemas["audit-event.schema.json"]
    events = [
        AuditEvent(
            event_id="evt-1",
            timestamp=utcnow(),
            principal=Principal(subject="user-1", kind="human"),
            tool="get_operation",
            target=Target(project="demo", environment="snd", cluster="snd"),
            risk_tier="read_only",
            decision=Decision(outcome="allow", provider="allow-all"),
            operation_id="mock-000001",
            result_status="succeeded",
            arguments_digest="0" * 32,
            trace_id="a" * 32,
        ),
        AuditEvent(
            event_id="evt-2",
            timestamp=utcnow(),
            principal=Principal(
                subject="agent:triage",
                kind="agent",
                agent_id="agent:triage",
                on_behalf_of="user-1",
            ),
            tool="whoami",
            risk_tier="read_only",
            decision=Decision(outcome="deny", provider="allow-all", reason="not authorized"),
            result_status="denied",
        ),
    ]
    for event in events:
        validate(event.model_dump(mode="json", exclude_none=True), schema)


def test_audit_event_carries_policy_provenance_and_a_rate_limit_reason(
    validate, schemas: dict[str, dict]
) -> None:
    """FR-S3.5-070: the schema accepts ``matched_rule`` and a rate-limit reason."""
    schema = schemas["audit-event.schema.json"]
    events = [
        AuditEvent(
            event_id="evt-3",
            timestamp=utcnow(),
            principal=Principal(subject="agent:promoter", kind="agent", agent_id="agent:promoter"),
            tool="promote",
            target=Target(project="demo", environment="prd"),
            risk_tier="mutating_prod",
            decision=Decision(
                outcome="allow",
                provider="local-config",
                reason="matched policy rule 'allow-prod'",
                matched_rule="allow-prod",
            ),
            operation_id="mock-000002",
            result_status="succeeded",
            arguments_digest="1" * 32,
            trace_id="b" * 32,
        ),
        AuditEvent(
            event_id="evt-4",
            timestamp=utcnow(),
            principal=Principal(subject="agent:spammer", kind="agent"),
            tool="promote",
            risk_tier="mutating_prod",
            decision=Decision(outcome="allow", provider="local-config"),
            result_status="rate_limited",
            reason="rate limit exceeded; retry in 1.0s",
        ),
    ]
    for event in events:
        validate(event.model_dump(mode="json", exclude_none=True), schema)


def test_invocation_response_envelopes_validate(validate, schemas: dict[str, dict]) -> None:
    root = schemas["tool-invocation.schema.json"]
    response_schema = {
        "$schema": root["$schema"],
        "$id": root["$id"],
        "$defs": root["$defs"],
        "$ref": "#/$defs/InvocationResponse",
    }

    validate({"accepted": True, "result": {"subject": "user-1", "kind": "human"}}, response_schema)
    validate(
        {"accepted": False, "denied_reason": "not authorized for project 'other'"},
        response_schema,
    )


def test_request_envelope_validates(schemas: dict[str, dict], schema_registry) -> None:
    request = {
        "tool": "get_operation",
        "arguments": {"operation_id": "mock-000001"},
        "target": {"project": "demo", "environment": "snd", "cluster": "snd"},
        "dry_run": False,
    }
    validator = jsonschema.Draft202012Validator(
        schemas["tool-invocation.schema.json"], registry=schema_registry
    )
    assert list(validator.iter_errors(request)) == []
