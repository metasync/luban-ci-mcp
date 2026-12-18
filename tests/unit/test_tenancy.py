"""Tenant scoping (FR-S1-040 … FR-S1-042 / T-S1-030, T-S1-031)."""

from __future__ import annotations

from luban_ci_mcp.contracts import IdentityContext
from luban_ci_mcp.tenancy import TenantScope, project_to_namespaces, slugify_dns_label


def test_slugify_matches_the_dispatcher_dns_rule() -> None:
    assert slugify_dns_label("My_Project 01") == "my-project-01"
    assert slugify_dns_label("Payments") == "payments"
    assert slugify_dns_label("---edge---") == "edge"


def test_project_to_namespaces_carries_ci_and_environment_namespaces() -> None:
    assert project_to_namespaces("My Project", "snd") == ["ci-my-project", "snd-my-project"]
    assert project_to_namespaces("My Project", "prd") == ["ci-my-project", "prd-my-project"]
    assert project_to_namespaces("My Project") == [
        "ci-my-project",
        "snd-my-project",
        "prd-my-project",
    ]


def test_project_to_namespaces_is_empty_for_a_namespaceless_slug() -> None:
    assert project_to_namespaces("///") == []


def test_scope_allowed_namespaces_union_over_projects_and_environments() -> None:
    identity = IdentityContext(
        subject="dev",
        kind="human",
        tenant_grants=["payments", "demo"],
        environments=["snd"],
    )
    scope = TenantScope.from_identity(identity)

    assert scope.allowed_namespaces() == {
        "ci-payments",
        "snd-payments",
        "ci-demo",
        "snd-demo",
    }
    assert scope.allows_namespace("ci-payments") is True
    assert scope.allows_namespace("prd-payments") is False
    assert scope.allows_namespace("ci-other") is False


def test_scope_defaults_to_both_environments_when_none_are_granted() -> None:
    identity = IdentityContext(subject="agent", kind="service", tenant_grants=["demo"])
    scope = TenantScope.from_identity(identity)

    assert "snd-demo" in scope.allowed_namespaces()
    assert "prd-demo" in scope.allowed_namespaces()
