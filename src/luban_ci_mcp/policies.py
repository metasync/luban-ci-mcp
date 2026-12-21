"""Policy decisions (Art. X).

S0 shipped an allow-all stub. S3.5 adds the ``local-config`` provider, which
evaluates a declarative document into ``allow`` / ``deny`` / ``require_approval``
per (principal kind, risk tier, environment, tool). The seam is unchanged, so a
later provider (the AIOps ``policy-center``, S5) can replace it without touching
any tool.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

from .catalog import CatalogEntry
from .contracts import IdentityContext, Target


class PolicyError(Exception):
    """Raised when the policy document is missing, unreadable, or invalid."""


class PolicyDecision(BaseModel):
    outcome: str  # allow | deny | require_approval
    provider: str
    reason: str | None = None
    # The id of the rule that produced the decision, when a rule matched. An
    # ``allow`` carrying a matched rule is an *explicit* allowance; a blanket
    # default (e.g. the ``allow-all`` stub) leaves it ``None`` so that
    # fail-closed tiers (``destructive``) can tell the two apart (FR-S3.5-020/031).
    matched_rule: str | None = None


class PolicyDecisionProvider(Protocol):
    def decide(
        self,
        *,
        identity: IdentityContext,
        tool: CatalogEntry,
        target: Target | None,
    ) -> PolicyDecision: ...


class AllowAllPolicy:
    """S0 stub: allow everything. Kept for local development only (FR-S3.5-030)."""

    name = "allow-all"

    def decide(
        self,
        *,
        identity: IdentityContext,
        tool: CatalogEntry,
        target: Target | None,
    ) -> PolicyDecision:
        return PolicyDecision(outcome="allow", provider=self.name, reason=None)


class PolicyMatch(BaseModel):
    """The dimensions a rule may constrain. An omitted dimension is a wildcard."""

    model_config = ConfigDict(extra="forbid")

    principal_kinds: list[str] | None = None
    risk_tiers: list[str] | None = None
    environments: list[str] | None = None
    tools: list[str] | None = None


class PolicyRule(BaseModel):
    """A single declarative rule: if ``match`` holds, apply ``outcome``."""

    model_config = ConfigDict(extra="forbid")

    id: str
    outcome: Literal["allow", "deny", "require_approval"]
    match: PolicyMatch = Field(default_factory=PolicyMatch)
    reason: str | None = None


class PolicyDocument(BaseModel):
    """The committed, config-referenced policy document (FR-S3.5-030)."""

    model_config = ConfigDict(extra="forbid")

    policy_version: str
    # Fail-closed by default: an unmatched call is denied unless a deployment
    # deliberately relaxes this (FR-S3.5-033, Art. II/X).
    default_outcome: Literal["allow", "deny", "require_approval"] = "deny"
    rules: list[PolicyRule] = Field(default_factory=list)


def _matches(
    match: PolicyMatch,
    identity: IdentityContext,
    tool: CatalogEntry,
    target: Target | None,
) -> bool:
    if match.principal_kinds is not None and identity.kind not in match.principal_kinds:
        return False
    if match.risk_tiers is not None and tool.risk_tier not in match.risk_tiers:
        return False
    if match.tools is not None and tool.name not in match.tools:
        return False
    if match.environments is not None:
        environment = target.environment if target else None
        if environment not in match.environments:
            return False
    return True


class LocalConfigPolicy:
    """A declarative, config-driven ``PolicyDecisionProvider`` (FR-S3.5-030).

    Rules are evaluated in order; the first whose ``match`` holds decides, and its
    id is recorded as provenance (``matched_rule``). With no match the document's
    ``default_outcome`` applies — ``deny`` unless a deployment overrides it — so
    the provider is fail-closed by default (FR-S3.5-033, Art. II/X). It is a
    *coarse* guard: it never replaces platform RBAC, which remains the source of
    truth for authorization (Art. II).
    """

    name = "local-config"

    def __init__(self, document: PolicyDocument) -> None:
        self._document = document

    @classmethod
    def from_file(cls, path: Path) -> LocalConfigPolicy:
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise PolicyError(f"policy document not found: {path}") from exc
        except json.JSONDecodeError as exc:
            raise PolicyError(f"policy document is not valid JSON: {exc}") from exc
        return cls.from_dict(data)

    @classmethod
    def from_dict(cls, data: dict) -> LocalConfigPolicy:
        try:
            document = PolicyDocument.model_validate(data)
        except Exception as exc:
            raise PolicyError(f"policy document is invalid: {exc}") from exc
        return cls(document)

    def decide(
        self,
        *,
        identity: IdentityContext,
        tool: CatalogEntry,
        target: Target | None,
    ) -> PolicyDecision:
        for rule in self._document.rules:
            if _matches(rule.match, identity, tool, target):
                return PolicyDecision(
                    outcome=rule.outcome,
                    provider=self.name,
                    reason=rule.reason or f"matched policy rule '{rule.id}'",
                    matched_rule=rule.id,
                )
        return PolicyDecision(
            outcome=self._document.default_outcome,
            provider=self.name,
            reason=(
                "no policy rule matched; applying the default outcome "
                f"'{self._document.default_outcome}'"
            ),
        )

