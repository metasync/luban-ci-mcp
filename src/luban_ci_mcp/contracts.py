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
RiskTier = Literal["read_only", "mutating_snd", "mutating_prod", "destructive"]
OperationPhase = Literal["submitted", "running", "succeeded", "failed", "partial", "cancelled"]
StepPhase = Literal["pending", "running", "succeeded", "failed", "skipped"]
DecisionOutcome = Literal["allow", "deny", "require_approval"]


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


class AuditEvent(_Model):
    event_id: str
    timestamp: datetime
    principal: Principal
    tool: str
    target: Target | None = None
    risk_tier: RiskTier | None = None
    decision: Decision
    operation_id: str | None = None
    result_status: Literal[
        "accepted", "denied", "succeeded", "failed", "partial", "error"
    ] | None = None
    arguments_digest: str | None = None
    trace_id: str | None = None


class ToolInvocationResult(_Model):
    """Immediate result returned to the MCP client (envelope subset)."""

    accepted: bool
    result: dict[str, Any] | None = None
    denied_reason: str | None = None
