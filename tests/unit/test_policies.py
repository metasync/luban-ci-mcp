"""The ``local-config`` policy provider (FR-S3.5-030 … FR-S3.5-033, AC-S3.5-005).

Rules are evaluated in order; the first match decides and its id is recorded as
provenance. With no match the document's ``default_outcome`` applies — ``deny``
unless a deployment relaxes it — so the provider is fail-closed by default.
"""

from __future__ import annotations

import json

import pytest

import luban_ci_mcp.capabilities as capabilities
from luban_ci_mcp.catalog import CatalogEntry
from luban_ci_mcp.config import Settings
from luban_ci_mcp.contracts import IdentityContext, Target
from luban_ci_mcp.policies import (
    AllowAllPolicy,
    LocalConfigPolicy,
    PolicyCenterPolicy,
    PolicyError,
)


def _tool(*, name: str = "get_operation", risk_tier: str = "read_only") -> CatalogEntry:
    return CatalogEntry(
        name=name,
        kind="tool",
        title=name,
        description="a tool for policy tests",
        risk_tier=risk_tier,
        operation_kind="k8s_read",
        idempotent=True,
        tenant_scoped=True,
    )


def _identity(**overrides) -> IdentityContext:
    base = {
        "subject": "dev",
        "kind": "service",
        "tenant_grants": ["demo"],
        "environments": ["snd", "prd"],
        "clusters": ["snd"],
    }
    base.update(overrides)
    return IdentityContext(**base)


def _document(**overrides) -> dict:
    base = {
        "policy_version": "0.1.0",
        "default_outcome": "deny",
        "rules": [],
    }
    base.update(overrides)
    return base


def test_matching_rule_decides_and_records_provenance() -> None:
    """A matched rule decides, and its id is the decision's provenance."""
    policy = LocalConfigPolicy.from_dict(
        _document(
            rules=[
                {"id": "allow-reads", "match": {"risk_tiers": ["read_only"]}, "outcome": "allow"}
            ]
        )
    )

    decision = policy.decide(identity=_identity(), tool=_tool(), target=None)

    assert decision.outcome == "allow"
    assert decision.provider == "local-config"
    assert decision.matched_rule == "allow-reads"
    assert "allow-reads" in decision.reason


def test_rule_reason_overrides_the_default_provenance_text() -> None:
    policy = LocalConfigPolicy.from_dict(
        _document(
            rules=[
                {
                    "id": "deny-destructive",
                    "match": {"risk_tiers": ["destructive"]},
                    "outcome": "deny",
                    "reason": "fail-closed by default",
                }
            ]
        )
    )

    decision = policy.decide(
        identity=_identity(), tool=_tool(risk_tier="destructive"), target=None
    )

    assert decision.outcome == "deny"
    assert decision.matched_rule == "deny-destructive"
    assert decision.reason == "fail-closed by default"


def test_require_approval_is_a_first_class_outcome() -> None:
    """FR-S3.5-031/AC-S3.5-005: ``require_approval`` is evaluated, not coerced."""
    policy = LocalConfigPolicy.from_dict(
        _document(
            rules=[
                {
                    "id": "approve-prod",
                    "match": {"risk_tiers": ["mutating_prod"]},
                    "outcome": "require_approval",
                }
            ]
        )
    )

    decision = policy.decide(
        identity=_identity(), tool=_tool(risk_tier="mutating_prod"), target=None
    )

    assert decision.outcome == "require_approval"
    assert decision.matched_rule == "approve-prod"


def test_the_first_matching_rule_wins() -> None:
    policy = LocalConfigPolicy.from_dict(
        _document(
            rules=[
                {"id": "deny-all-reads", "match": {"risk_tiers": ["read_only"]}, "outcome": "deny"},
                {"id": "allow-all-reads", "match": {"risk_tiers": ["read_only"]}, "outcome": "allow"},
            ]
        )
    )

    decision = policy.decide(identity=_identity(), tool=_tool(), target=None)

    assert decision.outcome == "deny"
    assert decision.matched_rule == "deny-all-reads"


def test_unmatched_call_is_denied_by_default() -> None:
    """Fail-closed: no rule -> the document's default outcome, with no provenance."""
    policy = LocalConfigPolicy.from_dict(_document(default_outcome="deny"))

    decision = policy.decide(identity=_identity(), tool=_tool(), target=None)

    assert decision.outcome == "deny"
    assert decision.matched_rule is None


def test_a_deployment_may_relax_the_default_outcome() -> None:
    """A blanket default is not an *explicit* allow — it carries no provenance."""
    policy = LocalConfigPolicy.from_dict(_document(default_outcome="allow"))

    decision = policy.decide(identity=_identity(), tool=_tool(), target=None)

    assert decision.outcome == "allow"
    assert decision.matched_rule is None


def test_rules_may_match_on_principal_kind_and_tool() -> None:
    policy = LocalConfigPolicy.from_dict(
        _document(
            rules=[
                {
                    "id": "allow-agents",
                    "match": {"principal_kinds": ["agent"], "tools": ["promote"]},
                    "outcome": "allow",
                }
            ]
        )
    )

    allowed = policy.decide(
        identity=_identity(kind="agent"), tool=_tool(name="promote", risk_tier="mutating_prod"), target=None
    )
    other = policy.decide(
        identity=_identity(kind="human"), tool=_tool(name="promote", risk_tier="mutating_prod"), target=None
    )

    assert allowed.outcome == "allow"
    assert other.outcome == "deny"  # no rule matched -> fail-closed default


def test_rules_may_match_on_environment() -> None:
    policy = LocalConfigPolicy.from_dict(
        _document(
            rules=[
                {
                    "id": "allow-prd",
                    "match": {"environments": ["prd"]},
                    "outcome": "allow",
                }
            ]
        )
    )

    on_prd = policy.decide(
        identity=_identity(), tool=_tool(), target=Target(project="demo", environment="prd")
    )
    on_snd = policy.decide(
        identity=_identity(), tool=_tool(), target=Target(project="demo", environment="snd")
    )

    assert on_prd.outcome == "allow"
    assert on_snd.outcome == "deny"


def test_from_file_loads_a_committed_document(tmp_path) -> None:
    path = tmp_path / "policy.json"
    path.write_text(
        json.dumps(_document(rules=[{"id": "r", "outcome": "allow"}])), encoding="utf-8"
    )

    decision = LocalConfigPolicy.from_file(path).decide(
        identity=_identity(), tool=_tool(), target=None
    )

    assert decision.outcome == "allow"
    assert decision.matched_rule == "r"


def test_missing_document_raises_policy_error(tmp_path) -> None:
    with pytest.raises(PolicyError) as excinfo:
        LocalConfigPolicy.from_file(tmp_path / "absent.json")
    assert "not found" in str(excinfo.value)


def test_invalid_json_raises_policy_error(tmp_path) -> None:
    path = tmp_path / "policy.json"
    path.write_text("{ not json", encoding="utf-8")
    with pytest.raises(PolicyError) as excinfo:
        LocalConfigPolicy.from_file(path)
    assert "not valid JSON" in str(excinfo.value)


@pytest.mark.parametrize(
    "bad",
    [
        {"policy_version": "0.1.0", "default_outcome": "maybe"},  # unknown outcome
        {"policy_version": "0.1.0", "rules": [{"outcome": "allow"}]},  # rule without id
        {"policy_version": "0.1.0", "surprise": True},  # unknown document field
    ],
)
def test_invalid_document_raises_policy_error(bad: dict) -> None:
    with pytest.raises(PolicyError):
        LocalConfigPolicy.from_dict(bad)


def test_shipped_document_is_fail_closed_for_destructive_and_allows_reads() -> None:
    """The committed policy.json denies ``destructive`` and allows reads."""
    path = Settings().policy_path
    policy = LocalConfigPolicy.from_file(path)

    read = policy.decide(identity=_identity(), tool=_tool(), target=None)
    destructive = policy.decide(
        identity=_identity(), tool=_tool(name="promote", risk_tier="destructive"), target=None
    )

    assert read.outcome == "allow"
    assert destructive.outcome == "deny"


def test_provider_selection_is_config_driven(tmp_path) -> None:
    """FR-S3.5-030/032, FR-S5-020: ``build_runtime`` selects the provider by configuration."""
    local = capabilities._build_policy(Settings(policy_provider="local-config"))
    stub = capabilities._build_policy(Settings(policy_provider="allow-all"))
    center = capabilities._build_policy(
        Settings(
            policy_provider="policy-center",
            policy_center_endpoint="http://policy-center/policy/evaluate",
        )
    )

    assert isinstance(local, LocalConfigPolicy)
    assert isinstance(stub, AllowAllPolicy)
    assert isinstance(center, PolicyCenterPolicy)
