"""RBAC negative test (AC-006 / T-S0-072).

The dedicated ServiceAccount must not be able to create or modify Workflows.
This asserts it directly on the shipped Role: no rule may touch Argo workflow
resources or grant a mutating verb. The narrowly-scoped workflow-submit
permission is deliberately deferred to S2.
"""

from __future__ import annotations

from pathlib import Path

import yaml

WORKFLOW_GROUPS = {"argoproj.io"}
WORKFLOW_RESOURCES = {"workflows", "workflowtemplates", "cronworkflows", "workflowtaskresults"}
MUTATING_VERBS = {"create", "update", "patch", "delete", "deletecollection", "*"}


def _documents(manifests_dir: Path) -> list[dict]:
    text = (manifests_dir / "rbac.yaml").read_text(encoding="utf-8")
    return [document for document in yaml.safe_load_all(text) if document]


def test_rbac_shipped_as_a_role_and_a_rolebinding(manifests_dir: Path) -> None:
    kinds = {document["kind"] for document in _documents(manifests_dir)}
    assert {"Role", "RoleBinding"} <= kinds


def test_role_grants_only_configmap_reads(manifests_dir: Path) -> None:
    role = next(document for document in _documents(manifests_dir) if document["kind"] == "Role")
    assert role["rules"] == [
        {"apiGroups": [""], "resources": ["configmaps"], "verbs": ["get", "list", "watch"]}
    ]


def test_role_never_grants_workflow_mutation(manifests_dir: Path) -> None:
    role = next(document for document in _documents(manifests_dir) if document["kind"] == "Role")
    for rule in role["rules"]:
        groups = set(rule.get("apiGroups", []))
        resources = set(rule.get("resources", []))
        verbs = set(rule.get("verbs", []))
        touches_workflows = bool(groups & WORKFLOW_GROUPS) or bool(resources & WORKFLOW_RESOURCES)
        assert not touches_workflows, f"rule touches Argo workflows: {rule}"
        assert not (verbs & MUTATING_VERBS), f"rule grants mutating verbs: {rule}"


def test_rolebinding_binds_the_dedicated_service_account(manifests_dir: Path) -> None:
    binding = next(
        document for document in _documents(manifests_dir) if document["kind"] == "RoleBinding"
    )
    assert any(
        subject["kind"] == "ServiceAccount" and subject["name"] == "luban-ci-mcp-sa"
        for subject in binding["subjects"]
    )


def test_no_cluster_wide_role_is_created(manifests_dir: Path) -> None:
    kinds = {document["kind"] for document in _documents(manifests_dir)}
    assert "ClusterRole" not in kinds
    assert "ClusterRoleBinding" not in kinds
