"""RBAC least-privilege test (AC-S1-002 / T-S1-004, extended by AC-S2-005 / T-S2-011).

The dedicated ServiceAccount must never mutate anything beyond the single,
narrowly-scoped workflow-submit verb. S0 shipped only a namespace Role; S1 added
the read-only ClusterRole; S2 extends that same ClusterRole with `create` on
`argoproj.io/workflows` only. S6 adds the minimum to read a build pod's logs
(`pods` get/list/watch, `pods/log` get) with no `secrets` access. This test
asserts, on the shipped manifests, that no rule grants access to `secrets`, that
the only mutating verb anywhere is `create` on `workflows`, and that every other
rule stays read-only.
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
    # S6: read a workflow pod's logs (FR-S6-022/030).
    ("", "pods"),
    ("", "pods/log"),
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


def test_overlay_env_scopes_cluster_scoped_rbac(rendered_deploy: Path) -> None:
    """Regression: the read ClusterRole and its binding are single cluster-scoped
    objects, so each overlay renames them to `<app>-read-<env>`, rewrites the
    binding's subject namespace, and repoints its `roleRef` at the renamed
    ClusterRole — otherwise `snd` and `prd` render the same cluster-scoped
    objects and ArgoCD reports a SharedResourceWarning."""
    for env, namespace in (("snd", "snd-luban-ci-mcp"), ("prd", "prd-luban-ci-mcp")):
        overlay = yaml.safe_load(
            (rendered_deploy / "overlays" / env / "kustomization.yaml").read_text(encoding="utf-8")
        )

        def patch_ops(kind: str) -> dict[str, object]:
            patch = next(
                entry["patch"]
                for entry in overlay["patches"]
                if entry.get("target", {}).get("kind") == kind
            )
            return {op["path"]: op["value"] for op in yaml.safe_load(patch)}

        expected_name = f"luban-ci-mcp-read-{env}"
        assert patch_ops("ClusterRole")["/metadata/name"] == expected_name
        binding = patch_ops("ClusterRoleBinding")
        assert binding["/metadata/name"] == expected_name
        assert binding["/subjects/0/namespace"] == namespace
        assert binding["/roleRef/name"] == expected_name


def test_sandbox_renders_the_caller_impersonation_grant(rendered_deploy: Path) -> None:
    """The auth-disabled sandbox names its one caller, so the deploy renders the
    S4 impersonation grant scoped to that identity — and only there.

    Two grants are required (register-cluster.md §5): the server SA may
    impersonate the caller, and the caller itself holds the read RBAC. Neither is
    broad: impersonation is scoped to the single caller name and the caller gets
    exactly the env-scoped read ClusterRole.
    """
    snd = rendered_deploy / "overlays" / "snd"
    documents = [
        document
        for document in yaml.safe_load_all((snd / "impersonation.yaml").read_text(encoding="utf-8"))
        if document
    ]

    (impersonate_role,) = [
        document
        for document in documents
        if document["kind"] == "ClusterRole"
    ]
    assert impersonate_role["rules"] == [
        {
            "apiGroups": [""],
            "resources": ["users"],
            "resourceNames": ["local-dev"],
            "verbs": ["impersonate"],
        }
    ]

    bindings = {
        document["metadata"]["name"]: document
        for document in documents
        if document["kind"] == "ClusterRoleBinding"
    }
    impersonate_binding = bindings["luban-ci-mcp-impersonate-caller-snd"]
    assert impersonate_binding["subjects"] == [
        {"kind": "ServiceAccount", "name": "luban-ci-mcp-sa", "namespace": "snd-luban-ci-mcp"}
    ]
    assert impersonate_binding["roleRef"]["name"] == impersonate_role["metadata"]["name"]

    caller_binding = bindings["luban-ci-mcp-read-caller-snd"]
    assert caller_binding["subjects"] == [
        {"kind": "User", "name": "local-dev", "apiGroup": "rbac.authorization.k8s.io"}
    ]
    assert caller_binding["roleRef"]["name"] == "luban-ci-mcp-read-snd"

    snd_resources = yaml.safe_load((snd / "kustomization.yaml").read_text(encoding="utf-8"))[
        "resources"
    ]
    assert "impersonation.yaml" in snd_resources


def test_production_renders_no_impersonation_grant(rendered_deploy: Path) -> None:
    """prd authenticates real principals, so it carries no sandbox grant."""
    prd = rendered_deploy / "overlays" / "prd"
    assert not (prd / "impersonation.yaml").exists()
    prd_resources = yaml.safe_load((prd / "kustomization.yaml").read_text(encoding="utf-8"))[
        "resources"
    ]
    assert "impersonation.yaml" not in prd_resources
