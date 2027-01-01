"""The ``policy-center`` policy provider (FR-S5-020 … FR-S5-024, AC-S5-002).

The decision is delegated to the AIOps policy-center over one synchronous
request/response (the ``transport`` seam is injected here). The provider is
**fail-closed**: an error, timeout or malformed response never yields ``allow``;
an opt-in, audited degrade to ``local-config`` is the only relaxation.
"""

from __future__ import annotations

import pytest

from luban_ci_mcp.catalog import CatalogEntry
from luban_ci_mcp.contracts import IdentityContext, Target
from luban_ci_mcp.policies import AllowAllPolicy, PolicyCenterPolicy, policy_center_action


def _tool(*, name: str = "promote", risk_tier: str = "mutating_prod") -> CatalogEntry:
    return CatalogEntry(
        name=name,
        kind="tool",
        title=name,
        description="a tool for policy-center tests",
        risk_tier=risk_tier,
        operation_kind="argo_workflow",
        idempotent=False,
        tenant_scoped=True,
    )


def _identity(**overrides) -> IdentityContext:
    base = {
        "subject": "agent:promoter",
        "kind": "agent",
        "roles": ["promoter"],
        "tenant_grants": ["demo"],
        "environments": ["snd", "prd"],
        "clusters": ["snd"],
    }
    base.update(overrides)
    return IdentityContext(**base)


def _provider(*, response=None, error=None, captured=None, fallback=None) -> PolicyCenterPolicy:
    """A provider whose transport is injected (no live policy-center)."""

    def transport(payload):
        if captured is not None:
            captured.append(payload)
        if error is not None:
            raise error
        return response

    return PolicyCenterPolicy(
        endpoint="http://policy-center/policy/evaluate",
        transport=transport,
        fallback=fallback,
    )


# --- the risk-tier action namespace (S5 §8) --------------------------------


@pytest.mark.parametrize(
    ("tier", "action"),
    [
        ("read_only", "luban-ci:read"),
        ("mutating_snd", "luban-ci:mutate"),
        ("mutating_infra", "luban-ci:mutate"),
        ("mutating_prod", "luban-ci:mutate"),
        ("destructive", "luban-ci:destroy"),
    ],
)
def test_the_action_namespace_maps_risk_tiers(tier: str, action: str) -> None:
    assert policy_center_action(tier) == action


def test_an_unknown_tier_falls_to_the_most_restrictive_action() -> None:
    """A catalog/schema drift must fail closed, not silently downgrade."""
    assert policy_center_action("mystery") == "luban-ci:destroy"


# --- the response is translated, never forked ------------------------------


@pytest.mark.parametrize("decision", ["allow", "deny", "require_approval"])
def test_the_decision_maps_verbatim_onto_the_outcome(decision: str) -> None:
    provider = _provider(
        response={"decision": decision, "matched_rule_ids": ["r-1"], "reason": "because"}
    )

    result = provider.decide(identity=_identity(), tool=_tool(), target=None)

    assert result.outcome == decision
    assert result.provider == "policy-center"
    assert result.matched_rule == "r-1"
    assert result.reason == "because"


def test_the_request_carries_the_risk_tier_action_and_the_tool_name() -> None:
    captured: list[dict] = []
    provider = _provider(
        response={"decision": "allow", "matched_rule_ids": [], "reason": "ok"},
        captured=captured,
    )

    provider.decide(
        identity=_identity(),
        tool=_tool(risk_tier="mutating_prod"),
        target=Target(project="demo", environment="prd"),
    )

    (payload,) = captured
    assert payload["action"] == "luban-ci:mutate"
    assert payload["tool_name"] == "promote"
    assert payload["subject"] == "agent:promoter"
    assert payload["roles"] == ["promoter"]
    assert payload["risk_tier"] == "mutating_prod"
    assert payload["target"] == {"project": "demo", "environment": "prd"}


# --- fail-closed (FR-S5-022) -----------------------------------------------


def test_a_transport_error_is_denied_fail_closed() -> None:
    provider = _provider(error=RuntimeError("connection refused"))

    result = provider.decide(identity=_identity(), tool=_tool(), target=None)

    assert result.outcome == "deny"
    assert result.provider == "policy-center"
    assert "fail-closed" in result.reason


def test_a_non_object_response_is_denied_fail_closed() -> None:
    provider = _provider(response=["not", "an", "object"])

    result = provider.decide(identity=_identity(), tool=_tool(), target=None)

    assert result.outcome == "deny"


def test_an_unknown_decision_is_denied_fail_closed() -> None:
    provider = _provider(response={"decision": "maybe", "matched_rule_ids": [], "reason": "?"})

    result = provider.decide(identity=_identity(), tool=_tool(), target=None)

    assert result.outcome == "deny"


def test_a_non_list_matched_rule_ids_is_denied_fail_closed() -> None:
    provider = _provider(response={"decision": "allow", "matched_rule_ids": "r-1", "reason": "ok"})

    result = provider.decide(identity=_identity(), tool=_tool(), target=None)

    assert result.outcome == "deny"


# --- the opt-in, audited degrade (FR-S5-022, §8 decision 7) ----------------


def test_the_opt_in_degrade_uses_the_fallback_and_records_it() -> None:
    provider = _provider(error=RuntimeError("boom"), fallback=AllowAllPolicy())

    result = provider.decide(identity=_identity(), tool=_tool(), target=None)

    assert result.outcome == "allow"
    assert result.provider == "policy-center->allow-all"
    assert "degraded to allow-all" in result.reason
