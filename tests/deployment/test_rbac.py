"""RBAC least-privilege test (AC-S1-002 / T-S1-004, extended by AC-S2-005 / T-S2-011).

The dedicated ServiceAccount must never mutate anything beyond the single,
narrowly-scoped workflow-submit verb. S0 shipped only a namespace Role; S1 added
the read-only ClusterRole; S2 extends that same ClusterRole with `create` on
`argoproj.io/workflows` only. This test asserts, on the shipped manifests, that
no rule grants access to `secrets`, that the only mutating verb anywhere is
`create` on `workflows`, and that every other rule stays read-only.
"""

from __future__ import annotations

from pathlib import Path

import yaml

MUTATING_VERBS = {"create", "update", "patch", "delete", "deletecollection", "*"}
FORBIDDEN_RESOURCES = {"secrets"}
READ_ONLY_VERBS = {"get", "list", "watch"}
# The one resource the server may submit to, and the exact verbs it may use.
SUBMIT_RESOURCE = ("argoproj.io", "workflows")
SUBMIT_VERBS = {"create", "get", "list", "watch"}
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


def test_clusterrole_allowlists_exactly_the_permitted_resources(deploy_base_dir: Path) -> None:
    cluster_role = next(
        document for document in _documents(deploy_base_dir) if document["kind"] == "ClusterRole"
    )
    pairs = {pair for rule in cluster_role["rules"] for pair in _rule_pairs(rule)}
    assert pairs == READ_GROUP_RESOURCES


def test_clusterrole_grants_exactly_the_submit_verbs_on_workflows(
    deploy_base_dir: Path,
) -> None:
    """T-S2-010: `create`/`get`/`list`/`watch` on workflows — and only there."""
    cluster_role = next(
        document for document in _documents(deploy_base_dir) if document["kind"] == "ClusterRole"
    )
    submit_rules = [
        rule for rule in cluster_role["rules"] if SUBMIT_RESOURCE in _rule_pairs(rule)
    ]
    assert len(submit_rules) == 1, "workflows must appear in exactly one rule"
    assert set(submit_rules[0]["verbs"]) == SUBMIT_VERBS
    for rule in cluster_role["rules"]:
        if SUBMIT_RESOURCE in _rule_pairs(rule):
            continue
        assert not (set(rule["verbs"]) & MUTATING_VERBS), f"non-submit rule mutates: {rule}"


def test_no_rule_grants_a_mutating_verb_beyond_submit_or_secret_access(
    deploy_base_dir: Path,
) -> None:
    """AC-S1-002 / AC-S2-005: the only mutating verb is `create` on `workflows`."""
    for document in _documents(deploy_base_dir):
        if document["kind"] not in {"Role", "ClusterRole"}:
            continue
        for rule in document["rules"]:
            verbs = set(rule.get("verbs", []))
            pairs = _rule_pairs(rule)
            resources = {resource for _, resource in pairs}
            assert not (resources & FORBIDDEN_RESOURCES), f"rule touches secrets: {rule}"
            if SUBMIT_RESOURCE in pairs:
                assert verbs <= SUBMIT_VERBS, f"rule grants non-submit verbs: {rule}"
                assert (verbs & MUTATING_VERBS) <= {"create"}, f"excess mutating verb: {rule}"
            else:
                assert not (verbs & MUTATING_VERBS), f"rule grants mutating verbs: {rule}"
                assert verbs <= READ_ONLY_VERBS, f"rule grants non-read verbs: {rule}"


def test_bindings_target_the_dedicated_service_account(deploy_base_dir: Path) -> None:
    for document in _documents(deploy_base_dir):
        if document["kind"] not in {"RoleBinding", "ClusterRoleBinding"}:
            continue
        assert any(
            subject["kind"] == "ServiceAccount" and subject["name"] == "luban-ci-mcp-sa"
            for subject in document["subjects"]
        ), f"binding does not target luban-ci-mcp-sa: {document['metadata']['name']}"


def test_read_clusterrole_is_shared_across_environments(deploy_base_dir: Path) -> None:
    """The ClusterRole is env-agnostic (one shared object), so its name is not
    environment-scoped."""
    cluster_role = next(
        document for document in _documents(deploy_base_dir) if document["kind"] == "ClusterRole"
    )
    assert cluster_role["metadata"]["name"] == "luban-ci-mcp-read"


def test_overlay_env_scopes_the_read_clusterrolebinding(rendered_deploy: Path) -> None:
    """Regression: the ClusterRoleBinding is a single cluster-scoped object, so
    each overlay renames it to `<app>-read-<env>` — otherwise `snd` and `prd`
    render the same binding with conflicting subjects and ArgoCD flaps it."""
    for env, namespace in (("snd", "snd-luban-ci-mcp"), ("prd", "prd-luban-ci-mcp")):
        overlay = yaml.safe_load(
            (rendered_deploy / "overlays" / env / "kustomization.yaml").read_text(encoding="utf-8")
        )
        patch = next(
            entry["patch"]
            for entry in overlay["patches"]
            if entry.get("target", {}).get("kind") == "ClusterRoleBinding"
        )
        operations = yaml.safe_load(patch)
        name_op = next(op for op in operations if op["path"] == "/metadata/name")
        assert name_op["value"] == f"luban-ci-mcp-read-{env}"
        namespace_op = next(op for op in operations if op["path"] == "/subjects/0/namespace")
        assert namespace_op["value"] == namespace
