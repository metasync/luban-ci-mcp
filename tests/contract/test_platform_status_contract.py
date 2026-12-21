"""Contract tests for the S3 platform-status payload (FR-S3-050, AC-S3-010).

The payload is serialized from the ``PlatformStatus`` Pydantic model in
``contracts.py``; these tests prove the serialized shape validates against the
authoritative JSON Schema, so any drift fails CI (Art. VII).
"""

from __future__ import annotations

from luban_ci_mcp.contracts import PlatformStatus, utcnow


def test_marker_resolved_payload_validates(validate, schemas: dict[str, dict]) -> None:
    status = PlatformStatus(
        bootstrapped=True,
        git_organization="metasync",
        infra_ci_repo="luban-infra-ci",
        infra_cd_repo="luban-infra-cd",
        bootstrapped_at=utcnow(),
        source="marker",
        confidence="authoritative",
    )
    validate(status.model_dump(mode="json", exclude_none=True), schemas["platform-status.schema.json"])


def test_inconclusive_payload_validates(validate, schemas: dict[str, dict]) -> None:
    """An inconclusive state drops the unknown fields and stays schema-valid."""
    status = PlatformStatus(
        bootstrapped=False, source="workflow_history", confidence="heuristic"
    )
    validate(status.model_dump(mode="json", exclude_none=True), schemas["platform-status.schema.json"])
