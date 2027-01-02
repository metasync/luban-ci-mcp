"""Pydantic models mirroring the JSON Schemas in ``shared/contracts/schemas``.

These models are the in-process representation of the contracts. Contract tests
(``tests/contract``) serialize instances of them and validate the output against
the authoritative schemas, so any drift fails CI (Art. VII).
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

PrincipalKind = Literal["human", "agent", "service"]
AuthMethod = Literal["oidc", "client_credentials", "workload_identity", "impersonation"]
Environment = Literal["snd", "prd"]
RiskTier = Literal[
    "read_only", "mutating_snd", "mutating_infra", "mutating_prod", "destructive"
]
OperationPhase = Literal["submitted", "running", "succeeded", "failed", "partial", "cancelled"]
StepPhase = Literal["pending", "running", "succeeded", "failed", "skipped"]
DecisionOutcome = Literal["allow", "deny", "require_approval"]
# The approval handle's lifecycle (FR-S5-032). Only ``approved`` lets the
# backing submission proceed; ``denied``/``expired`` deny the call and
# ``pending`` holds it — nothing is submitted before a grant.
ApprovalStatus = Literal["pending", "approved", "denied", "expired"]


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Target(_Model):
    """Logical target of an operation. The concrete cluster is resolved
    server-side, never taken from a raw caller-supplied value (Art. VI/VIII).
    """

    project: str | None = None
    environment: Environment | None = None
    cluster: str | None = None


class AgentIdentity(_Model):
    agent_id: str
    name: str | None = None
    owner: str | None = None


class IdentityContext(_Model):
    subject: str
    kind: PrincipalKind
    display_name: str | None = None
    auth_method: AuthMethod | None = None
    groups: list[str] = Field(default_factory=list)
    roles: list[str] = Field(default_factory=list)
    agent: AgentIdentity | None = None
    tenant_grants: list[str] = Field(default_factory=list)
    environments: list[Environment] = Field(default_factory=list)
    clusters: list[str] = Field(default_factory=list)
    on_behalf_of: str | None = None


class OperationStep(_Model):
    name: str
    phase: StepPhase
    started_at: datetime | None = None
    finished_at: datetime | None = None
    message: str | None = None


class OperationLinks(_Model):
    workflow_url: str | None = None
    logs_url: str | None = None


class OperationError(_Model):
    code: str
    message: str
    retryable: bool = False


class Operation(_Model):
    operation_id: str
    tool: str
    phase: OperationPhase
    target: Target | None = None
    submitted_at: datetime
    updated_at: datetime | None = None
    finished_at: datetime | None = None
    steps: list[OperationStep] = Field(default_factory=list)
    result: dict[str, Any] | None = None
    error: OperationError | None = None
    links: OperationLinks | None = None


class Principal(_Model):
    subject: str
    kind: PrincipalKind
    agent_id: str | None = None
    on_behalf_of: str | None = None


class Decision(_Model):
    outcome: DecisionOutcome
    provider: str | None = None
    reason: str | None = None
    # The id of the policy rule that produced the decision, when one matched
    # (FR-S3.5-031/070). A blanket default (no rule) leaves it ``None``.
    matched_rule: str | None = None


class AuditEvent(_Model):
    event_id: str
    timestamp: datetime
    principal: Principal
    tool: str
    target: Target | None = None
    risk_tier: RiskTier | None = None
    decision: Decision
    operation_id: str | None = None
    # The approval handle an invocation is held behind, when policy required one
    # (FR-S5-034). It is set while pending and on the terminal event once the
    # approval is granted/denied/expired, so the approval is traceable.
    approval_id: str | None = None
    result_status: Literal[
        "accepted",
        "denied",
        "rate_limited",
        "approval_pending",
        "succeeded",
        "failed",
        "partial",
        "error",
    ] | None = None
    # The effective reason a call was denied, when it was (FR-S3.5-060/070). The
    # policy reason lives on ``decision``; this records tier/rate-limit/authz
    # denials that happen *after* an allow verdict.
    reason: str | None = None
    arguments_digest: str | None = None
    advisory: str | None = None
    trace_id: str | None = None


class Approval(_Model):
    """The asynchronous approval handle (FR-S5-030/032).

    Deliberately distinct from ``Operation``: it carries no operation phase, so
    the Article IV ``Operation`` lifecycle is unchanged. The backing submission
    is created only once ``status`` is ``approved``; a repeat of the same
    invocation returns the same handle, tied to its idempotency key.
    """

    approval_id: str
    status: ApprovalStatus
    tool: str
    target: Target | None = None
    idempotency_key: str | None = None
    requested_by: str
    on_behalf_of: str | None = None
    reason: str | None = None
    approver: str | None = None
    policy_matched_rule: str | None = None
    created_at: datetime
    expires_at: datetime | None = None
    decided_at: datetime | None = None


class ToolInvocationResult(_Model):
    """Immediate result returned to the MCP client (envelope subset)."""

    accepted: bool
    result: dict[str, Any] | None = None
    approval: Approval | None = None
    denied_reason: str | None = None


# --- S1 read payloads (FR-S1-030 … FR-S1-035, FR-S1-050) -------------------


class WorkflowSummary(_Model):
    """A single Argo workflow run (FR-S1-030)."""

    name: str
    namespace: str
    phase: str
    started_at: datetime | None = None
    finished_at: datetime | None = None
    message: str | None = None
    labels: dict[str, str] = Field(default_factory=dict)


class WorkflowHistory(_Model):
    """A best-effort window of workflow runs (FR-S1-030).

    ``retention_window_hours`` echoes the TTL bound: results are not durable.
    """

    items: list[WorkflowSummary] = Field(default_factory=list)
    retention_window_hours: int
    best_effort: bool = True


class ApplicationSummary(_Model):
    """An ArgoCD Application's sync/health state (FR-S1-031)."""

    name: str
    namespace: str
    project: str | None = None
    destination_namespace: str | None = None
    sync_status: str | None = None
    health_status: str | None = None


class ApplicationInventory(_Model):
    items: list[ApplicationSummary] = Field(default_factory=list)


class PlatformRegistry(_Model):
    """The gateway ``<app>-registry`` payload (FR-S1-032)."""

    source: str
    namespace: str
    platforms: list[dict[str, Any]] = Field(default_factory=list)


class CodeLocationEntry(_Model):
    name: str
    load_from: list[str] = Field(default_factory=list)


class CodeLocationRegistry(_Model):
    """The platform ``dagster-workspace`` payload (FR-S1-033)."""

    source: str
    namespace: str
    code_locations: list[CodeLocationEntry] = Field(default_factory=list)


class Tenant(_Model):
    """A Luban project discovered from an AppProject (FR-S1-034)."""

    project: str
    environments: list[str] = Field(default_factory=list)
    namespaces: list[str] = Field(default_factory=list)
    appproject: str | None = None


class TenantInventory(_Model):
    items: list[Tenant] = Field(default_factory=list)


class ClusterConfig(_Model):
    """A reconstructed, cluster-scope configuration (FR-S1-035).

    Explicitly labeled a reconstruction and never a source of truth.
    """

    source: str
    cluster: str
    scope: Literal["cluster"] = "cluster"
    reconstruction: bool = True
    values: dict[str, Any] = Field(default_factory=dict)


# --- S2 write payloads (FR-S2-030 … FR-S2-041) ---------------------------


class Precondition(_Model):
    """A declared precondition the apply path enforces before submitting (FR-S3-032)."""

    name: str
    remedy: str
    enforced: bool = True


class RenderPlan(_Model):
    """The exact workflow submission the apply path would perform (FR-S2-030).

    Computed in-process and read-only — it mutates nothing and submits no
    workflow (the target cluster is resolved via a read-only cluster-map lookup);
    deterministic for identical inputs (FR-S2-031). ``render_plan`` returns this
    object, and a mutating tool invoked with ``dry_run: true`` returns the
    identical object (FR-S2-032).

    ``preconditions`` is the *declared* set of guards the apply path enforces
    before submitting (FR-S3-032); it is static so the plan needs no readiness
    probe.
    """

    tool: str
    operation_kind: Literal["argo_workflow"] = "argo_workflow"
    template: str
    namespace: str
    cluster: str | None = None
    parameters: dict[str, str] = Field(default_factory=dict)
    labels: dict[str, str] = Field(default_factory=dict)
    preconditions: list[Precondition] = Field(default_factory=list)
    target: Target | None = None


# --- S3 platform bootstrap & readiness (FR-S3-010 … FR-S3-024) -------------


class PlatformStatus(_Model):
    """Whether the platform infra is bootstrapped, and how that was resolved.

    Never silently "true": an inconclusive state resolves to ``bootstrapped:
    false`` and reports ``source``/``confidence`` so the basis is explicit
    (FR-S3-011).
    """

    bootstrapped: bool
    git_organization: str | None = None
    infra_ci_repo: str | None = None
    infra_cd_repo: str | None = None
    bootstrapped_at: datetime | None = None
    source: Literal["marker", "workflow_history"]
    confidence: Literal["authoritative", "heuristic"]


# --- S6 build payloads (FR-S6-020 … FR-S6-022) ----------------------------


class BuildSummary(_Model):
    """An app's CI build run (FR-S6-020/021).

    Resolved server-side from the app's CI build stream — a workflow run labeled
    with the app — within the caller's tenant scope. ``failure_reason`` is a
    machine-readable code when the build failed (FR-S6-021).
    """

    name: str
    namespace: str
    app: str
    phase: str
    revision: str | None = None
    run_ref: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    failure_reason: str | None = None
    labels: dict[str, str] = Field(default_factory=dict)


class BuildHistory(_Model):
    """A best-effort window of an app's builds (FR-S6-020).

    ``namespaces`` echoes the server-resolved CI namespaces searched within the
    caller's tenant scope; history is TTL-bounded and not durable.
    """

    app: str
    namespaces: list[str] = Field(default_factory=list)
    items: list[BuildSummary] = Field(default_factory=list)
    best_effort: bool = True


class BuildLogs(_Model):
    """A bounded view of a build's logs (FR-S6-022).

    ``tail_lines`` echoes the (server-capped) bound actually applied, so a caller
    can tell the payload was windowed.
    """

    app: str
    namespace: str
    build: str
    tail_lines: int
    logs: str
