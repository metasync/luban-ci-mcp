"""Policy decisions (Art. X).

S0 ships an allow-all stub. The interface exists so that S3 (approval) and S5
(AIOps ``policy-center``) can replace the provider without touching any tool.
"""

from __future__ import annotations

from typing import Protocol

from pydantic import BaseModel

from .catalog import CatalogEntry
from .contracts import IdentityContext, Target


class PolicyDecision(BaseModel):
    outcome: str  # allow | deny | require_approval
    provider: str
    reason: str | None = None


class PolicyDecisionProvider(Protocol):
    def decide(
        self,
        *,
        identity: IdentityContext,
        tool: CatalogEntry,
        target: Target | None,
    ) -> PolicyDecision: ...


class AllowAllPolicy:
    """S0 stub: allow everything. Replaced by real policy in a later stage."""

    name = "allow-all"

    def decide(
        self,
        *,
        identity: IdentityContext,
        tool: CatalogEntry,
        target: Target | None,
    ) -> PolicyDecision:
        return PolicyDecision(outcome="allow", provider=self.name, reason=None)
