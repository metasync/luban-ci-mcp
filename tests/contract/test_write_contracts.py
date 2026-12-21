"""Contract tests for the S2 write payloads (FR-S2-070, AC-S2-009 / T-S2-060).

The render-plan payload is serialized from the ``RenderPlan`` Pydantic model in
``contracts.py``; these tests prove the serialized shape validates against the
authoritative JSON Schema in ``shared/contracts/schemas``, so any drift fails CI
(Art. VII).
"""

from __future__ import annotations

from luban_ci_mcp.contracts import RenderPlan, Target


def test_render_plan_payload_validates(validate, schemas: dict[str, dict]) -> None:
    plan = RenderPlan(
        tool="setup_project",
        template="luban-project-setup-template",
        namespace="luban-ci",
        cluster="snd",
        parameters={
            "project_name": "demo",
            "environments": '["snd", "prd"]',
            "registry_visibility": "private",
        },
        labels={
            "luban.io/tool": "setup_project",
            "luban.io/requested-by": "user-1",
            "luban.io/project": "demo",
            "luban.io/environment": "snd",
            "luban.io/cluster": "snd",
            "luban.io/idempotency-key": "abc-123",
        },
        target=Target(project="demo", environment="snd", cluster="snd"),
    )
    validate(plan.model_dump(mode="json", exclude_none=True), schemas["render-plan.schema.json"])


def test_render_plan_without_cluster_or_target_validates(validate, schemas: dict[str, dict]) -> None:
    """``exclude_none`` drops ``cluster``/``target``; the schema still accepts it."""
    plan = RenderPlan(
        tool="register_platform",
        template="register-platform-template",
        namespace="luban-ci",
        parameters={"project_name": "demo"},
        labels={"luban.io/tool": "register_platform", "luban.io/requested-by": "agent:triage"},
    )
    validate(plan.model_dump(mode="json", exclude_none=True), schemas["render-plan.schema.json"])
