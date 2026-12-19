"""RBAC negative test (AC-S1-002 / T-S1-004).

The dedicated ServiceAccount must never be able to mutate anything. S0 shipped
only a namespace Role; S1 adds a *read-only* ClusterRole so the server can
observe workflows, ArgoCD applications and namespaces. This test asserts, on the
shipped manifests, that no rule anywhere grants a mutating verb or access to
`secrets` — for both the Role and the new ClusterRole. The narrowly-scoped
workflow-submit permission is deliberately deferred to S2.
"""

from __future__ import annotations

from pathlib import Path

import yaml

MUTATING_VERBS = {"create", "update", "patch", "delete", "deletecollection", "*"}
FORBIDDEN_RESOURCES = {"secrets"}
READ_ONLY_VERBS = {"get", "list", "watch"}
READ_GROUP_RESOURCES = {
    ("argoproj.io", "workflows"),
    ("argoproj.io", "workflowtemplates"),
    ("argoproj.io", "clusterworkflowtemplates"),
    ("argoproj.io", "applications"),
    ("argoproj.io", "appprojects"),
    ("", "configmaps"),
    ("", "namespaces"),
}


def _documents(deploy_base_dir: Path) -> list[dict]:
    text = (deploy_base_dir / "rbac.yaml").read_text(encoding="utf-8")
    return [document for document in yaml.safe_load_all(text) if document]


def _rule_pairs(rule: dict) -> set[tuple[str, str]]:
    groups = rule.get("apiGroups", [""])
    return {(group, resource) for group in groups for resource in rule.get("resources", [])}


def test_rbac_ships_the_s0_role_and_a_read_clusterrole(deploy_base_dir: Path) -> None:
    kinds = {document["kind"] for document in _documents(deploy_base_dir)}
    assert {"Role", "RoleBinding", "ClusterRole", "ClusterRoleBinding"} <= kinds


def test_s0_namespace_role_is_unchanged(deploy_base_dir: Path) -> None:
    role = next(document for document in _documents(deploy_base_dir) if document["kind"] == "Role")
    assert role["rules"] == [
        {"apiGroups": [""], "resources": ["configmaps"], "verbs": ["get", "list", "watch"]}
    ]


def test_clusterrole_allowlists_exactly_the_read_resources(deploy_base_dir: Path) -> None:
    cluster_role = next(
        document for document in _documents(deploy_base_dir) if document["kind"] == "ClusterRole"
    )
    pairs = {pair for rule in cluster_role["rules"] for pair in _rule_pairs(rule)}
    assert pairs == READ_GROUP_RESOURCES


def test_no_rule_grants_a_mutating_verb_or_secret_access(deploy_base_dir: Path) -> None:
    """AC-S1-002: no mutating verb, no `secrets` access, reads only."""
    for document in _documents(deploy_base_dir):
        if document["kind"] not in {"Role", "ClusterRole"}:
            continue
        for rule in document["rules"]:
            verbs = set(rule.get("verbs", []))
            resources = set(rule.get("resources", []))
            assert not (verbs & MUTATING_VERBS), f"rule grants mutating verbs: {rule}"
            assert not (resources & FORBIDDEN_RESOURCES), f"rule touches secrets: {rule}"
            assert verbs <= READ_ONLY_VERBS, f"rule grants non-read verbs: {rule}"


def test_bindings_target_the_dedicated_service_account(deploy_base_dir: Path) -> None:
    for document in _documents(deploy_base_dir):
        if document["kind"] not in {"RoleBinding", "ClusterRoleBinding"}:
            continue
        assert any(
            subject["kind"] == "ServiceAccount" and subject["name"] == "luban-ci-mcp-sa"
            for subject in document["subjects"]
        ), f"binding does not target luban-ci-mcp-sa: {document['metadata']['name']}"
