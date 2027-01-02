"""Generator tests for the ``deployer`` CLI (S1.6).

These cover the contract in
[docs/spec/stages/s1.6-deploy-cli/spec.md](../../../docs/spec/stages/s1.6-deploy-cli/spec.md):
config validation that fails closed, deterministic rendering, the ``init``
guard, ``diff`` semantics, output precedence, the generated ArgoCD
``Application`` target, the sub-package's isolation from the server runtime, and
the no-git guarantee (AC-S1.6-009).
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from luban_ci_mcp_deploy import __version__ as deploy_version
from luban_ci_mcp_deploy.cli import main
from luban_ci_mcp_deploy.commands import diff_tree, init_tree, render_tree, resolve_output
from luban_ci_mcp_deploy.config import ConfigError, load_config
from luban_ci_mcp_deploy.render import render

REPO_ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = REPO_ROOT / "deploy.yaml"


def _base_config() -> dict:
    """A minimal but representative ``deploy.yaml`` as a plain mapping."""
    return {
        "apiVersion": "luban/v1",
        "app": "demo-app",
        "image": {
            "registry": "harbor.example",
            "namespace": "demo",
            "name": "demo-app",
            "tag": "1.2.3",
        },
        "gitops": {
            "repo": "https://example.test/demo-app-gitops.git",
            "path": "deploy",
            "revision": {"snd": "develop", "prd": "main"},
        },
        "output": "../demo-app-gitops",
        "app_config": {"FOO": "bar"},
        "environments": {
            "snd": {
                "namespace": "snd-demo-app",
                "host": "snd.demo.example",
                "tag": "1.2.3",
                "replicas": 1,
                "sync": {"automated": True, "prune": True, "selfHeal": True},
            },
            "prd": {
                "namespace": "prd-demo-app",
                "host": "demo.example",
                "tag": "1.2.3",
                "replicas": 2,
                "sync": {"automated": False},
            },
        },
    }


def _write_config(tmp_path: Path, data: dict) -> Path:
    path = tmp_path / "deploy.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path


# --- Configuration: loads valid, fails closed on the rest --------------------


def test_repo_deploy_yaml_loads() -> None:
    config = load_config(str(CONFIG_PATH))
    assert config.app == "luban-ci-mcp"
    assert set(config.environments) == {"snd", "prd"}
    assert config.gitops.revision == {"snd": "develop", "prd": "main"}
    assert config.image.repository == "quay.io/luban-ci/luban-ci-mcp"


def test_representative_config_loads(tmp_path: Path) -> None:
    config = load_config(str(_write_config(tmp_path, _base_config())))
    assert config.environments["prd"].replicas == 2


def test_missing_file_fails_closed(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="not found"):
        load_config(str(tmp_path / "does-not-exist.yaml"))


def test_invalid_yaml_fails_closed(tmp_path: Path) -> None:
    path = tmp_path / "deploy.yaml"
    path.write_text("app: [unterminated\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="invalid YAML"):
        load_config(str(path))


def test_non_mapping_fails_closed(tmp_path: Path) -> None:
    path = tmp_path / "deploy.yaml"
    path.write_text("- just\n- a\n- list\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="mapping"):
        load_config(str(path))


def test_unknown_key_fails_closed(tmp_path: Path) -> None:
    data = _base_config()
    data["surprise"] = "nope"
    with pytest.raises(ConfigError):
        load_config(str(_write_config(tmp_path, data)))


def test_zero_environments_fails_closed(tmp_path: Path) -> None:
    data = _base_config()
    data["environments"] = {}
    with pytest.raises(ConfigError):
        load_config(str(_write_config(tmp_path, data)))


def test_revision_must_cover_every_environment(tmp_path: Path) -> None:
    data = _base_config()
    data["gitops"]["revision"] = {"snd": "develop"}  # prd missing
    with pytest.raises(ConfigError):
        load_config(str(_write_config(tmp_path, data)))


def test_zero_replicas_fails_closed(tmp_path: Path) -> None:
    data = _base_config()
    data["environments"]["snd"]["replicas"] = 0
    with pytest.raises(ConfigError):
        load_config(str(_write_config(tmp_path, data)))


# --- Rendering: deterministic ------------------------------------------------


def test_render_is_deterministic() -> None:
    config = load_config(str(CONFIG_PATH))
    first = [(file.path, file.content) for file in render(config)]
    second = [(file.path, file.content) for file in render(config)]
    assert first == second


def test_base_configmap_keys_are_sorted() -> None:
    config = load_config(str(CONFIG_PATH))
    content = next(file.content for file in render(config) if file.path == "base/configmap.yaml")
    keys = [line.split(":", 1)[0].strip() for line in content.splitlines() if ": " in line]
    keys = [key for key in keys if key and key[0].isupper()]
    assert keys == sorted(keys)


# --- S8: immutable digest deploys (FR-S8-020/021/022) ------------------------


def test_repo_deploy_yaml_pins_a_digest_for_every_environment() -> None:
    config = load_config(str(CONFIG_PATH))
    assert config.image.digest is not None
    for environment in config.environments.values():
        assert environment.digest == config.image.digest

    files = {file.path: file.content for file in render(config)}
    assert f"{config.image.repository}@{config.image.digest}" in files["base/deployment.yaml"]
    for env_name in config.environments:
        overlay = files[f"overlays/{env_name}/kustomization.yaml"]
        assert f"digest: {config.image.digest}" in overlay
        assert "newTag" not in overlay  # no mutable-tag path remains


def test_repo_prd_selects_the_shared_store_and_policy_center_provider() -> None:
    """FR-S8-030/031: production opts in to the shared/externalized Art. VIII guards."""
    config = load_config(str(CONFIG_PATH))
    prd = config.environments["prd"].app_config
    assert prd["LUBAN_CI_MCP_RATE_LIMIT_STORE"] == "redis"
    assert prd["LUBAN_CI_MCP_RATE_LIMIT_REDIS_URL"].startswith("redis://")
    assert prd["LUBAN_CI_MCP_APPROVAL_PROVIDER"] == "policy-center"
    assert prd["LUBAN_CI_MCP_APPROVAL_ENDPOINT"].startswith("http")

    files = {file.path: file.content for file in render(config)}
    rendered = files["overlays/prd/configmap.yaml"]
    assert "LUBAN_CI_MCP_RATE_LIMIT_STORE" in rendered
    assert "policy-center" in rendered


def test_environment_digest_is_pinned_in_its_overlay(tmp_path: Path) -> None:
    data = _base_config()
    digest = "sha256:" + "a" * 64
    data["environments"]["prd"]["digest"] = digest
    config = load_config(str(_write_config(tmp_path, data)))

    files = {file.path: file.content for file in render(config)}
    assert f"digest: {digest}" in files["overlays/prd/kustomization.yaml"]
    # snd carries no digest, so it keeps the tag path (safe default, FR-S8-050).
    assert "newTag: 1.2.3" in files["overlays/snd/kustomization.yaml"]


def test_secret_ref_renders_an_optional_envfrom_secretref(tmp_path: Path) -> None:
    """FR-S8-031: an env's out-of-band Secret is injected as env vars; the
    Secret itself never leaves the cluster (no value in the rendered tree)."""
    data = _base_config()
    data["environments"]["snd"]["secret_ref"] = "demo-secret"
    config = load_config(str(_write_config(tmp_path, data)))

    files = {file.path: file.content for file in render(config)}
    snd_overlay = files["overlays/snd/kustomization.yaml"]
    assert "secretRef" in snd_overlay
    assert "name: demo-secret" in snd_overlay
    assert "optional: true" in snd_overlay

    # An env without a secret_ref renders no secretRef patch.
    assert "secretRef" not in files["overlays/prd/kustomization.yaml"]


def test_repo_deploy_yaml_hands_the_provider_credential_via_a_secret_ref() -> None:
    config = load_config(str(CONFIG_PATH))
    assert config.environments["snd"].secret_ref == "luban-ci-mcp-policy-center"


def test_tag_is_used_when_no_digest_is_configured(tmp_path: Path) -> None:
    config = load_config(str(_write_config(tmp_path, _base_config())))
    files = {file.path: file.content for file in render(config)}
    assert "image: harbor.example/demo/demo-app:1.2.3" in files["base/deployment.yaml"]
    assert "newTag: 1.2.3" in files["overlays/snd/kustomization.yaml"]


def test_invalid_digest_fails_closed(tmp_path: Path) -> None:
    data = _base_config()
    data["image"]["digest"] = "sha256:nothex"
    with pytest.raises(ConfigError):
        load_config(str(_write_config(tmp_path, data)))


# --- init: existence guard and --force ---------------------------------------


def test_init_writes_the_tree(tmp_path: Path) -> None:
    config = load_config(str(CONFIG_PATH))
    output = tmp_path / "gitops"
    assert init_tree(config, output, force=False) == 0
    root = output / config.gitops.path
    assert (root / "base" / "deployment.yaml").is_file()
    assert (root / "overlays" / "snd" / "kustomization.yaml").is_file()
    assert (root / "argocd" / "snd-luban-ci-mcp.yaml").is_file()


def test_init_refuses_an_existing_tree(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    config = load_config(str(CONFIG_PATH))
    output = tmp_path / "gitops"
    assert main(["init", "-c", str(CONFIG_PATH), "-o", str(output)]) == 0

    sentinel = output / config.gitops.path / "base" / "deployment.yaml"
    sentinel.write_text("hand-edited\n", encoding="utf-8")

    assert main(["init", "-c", str(CONFIG_PATH), "-o", str(output)]) == 1
    assert "already exists" in capsys.readouterr().err
    assert sentinel.read_text(encoding="utf-8") == "hand-edited\n"


def test_init_force_overwrites(tmp_path: Path) -> None:
    config = load_config(str(CONFIG_PATH))
    output = tmp_path / "gitops"
    assert main(["init", "-c", str(CONFIG_PATH), "-o", str(output)]) == 0

    sentinel = output / config.gitops.path / "base" / "deployment.yaml"
    sentinel.write_text("hand-edited\n", encoding="utf-8")

    assert main(["init", "-f", "-c", str(CONFIG_PATH), "-o", str(output)]) == 0
    assert sentinel.read_text(encoding="utf-8") != "hand-edited\n"


# --- diff: clean, dirty, absent, and writes nothing --------------------------


def _snapshot(root: Path) -> dict[str, str]:
    return {
        path.relative_to(root).as_posix(): path.read_text(encoding="utf-8")
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def test_diff_clean_tree_exits_zero(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    output = tmp_path / "gitops"
    assert main(["init", "-c", str(CONFIG_PATH), "-o", str(output)]) == 0
    assert main(["diff", "-c", str(CONFIG_PATH), "-o", str(output)]) == 0
    assert "no differences" in capsys.readouterr().out


def test_diff_dirty_tree_exits_one_and_writes_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    config = load_config(str(CONFIG_PATH))
    output = tmp_path / "gitops"
    assert main(["init", "-c", str(CONFIG_PATH), "-o", str(output)]) == 0

    root = output / config.gitops.path
    (root / "overlays" / "snd" / "configmap.yaml").write_text("hand-edited\n", encoding="utf-8")
    before = _snapshot(root)

    assert main(["diff", "-c", str(CONFIG_PATH), "-o", str(output)]) == 1
    assert "rendered/" in capsys.readouterr().out
    assert _snapshot(root) == before


def test_diff_absent_tree_exits_one(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    output = tmp_path / "gitops"
    assert main(["diff", "-c", str(CONFIG_PATH), "-o", str(output)]) == 1
    assert "no existing deploy tree" in capsys.readouterr().err


# --- Output precedence -------------------------------------------------------


def test_output_precedence(tmp_path: Path) -> None:
    config = load_config(str(CONFIG_PATH))
    cli_output = tmp_path / "explicit"
    assert resolve_output(config, str(cli_output)) == cli_output
    assert resolve_output(config, None) == Path(config.output)

    data = _base_config()
    data.pop("output")
    config_without_output = load_config(str(_write_config(tmp_path, data)))
    assert resolve_output(config_without_output, None) == Path("../demo-app-gitops")


# --- ArgoCD Application target -----------------------------------------------


def test_argocd_application_targets_the_gitops_repo_per_env() -> None:
    config = load_config(str(CONFIG_PATH))
    files = {file.path: file.content for file in render(config)}

    snd = yaml.safe_load(files["argocd/snd-luban-ci-mcp.yaml"])
    assert snd["spec"]["source"]["repoURL"] == config.gitops.repo
    assert snd["spec"]["source"]["path"] == "deploy/overlays/snd"
    assert snd["spec"]["source"]["targetRevision"] == "develop"
    assert snd["spec"]["syncPolicy"]["automated"] == {"prune": True, "selfHeal": True}
    assert snd["spec"]["syncPolicy"]["syncOptions"] == [
        "CreateNamespace=true",
        "ServerSideApply=true",
    ]

    prd = yaml.safe_load(files["argocd/prd-luban-ci-mcp.yaml"])
    assert prd["spec"]["source"]["targetRevision"] == "main"
    assert "automated" not in prd["spec"]["syncPolicy"]  # production stays manual


def test_argocd_application_ignores_defaulted_gateway_fields() -> None:
    """The API server defaults Gateway API reference fields; the Application must
    ignore them or ArgoCD reports a live HTTPRoute as permanent drift."""
    config = load_config(str(CONFIG_PATH))
    files = {file.path: file.content for file in render(config)}
    spec = yaml.safe_load(files["argocd/snd-luban-ci-mcp.yaml"])["spec"]

    (entry,) = spec["ignoreDifferences"]
    assert entry["group"] == "gateway.networking.k8s.io"
    assert entry["kind"] == "HTTPRoute"
    assert ".spec.parentRefs[].group" in entry["jqPathExpressions"]
    assert ".spec.rules[].backendRefs[].weight" in entry["jqPathExpressions"]


# --- Sub-package isolation & no-git guarantee --------------------------------


def test_deploy_package_imports_without_the_server() -> None:
    code = "import luban_ci_mcp_deploy, sys; print('luban_ci_mcp' in sys.modules)"
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "False"


def test_deploy_package_has_its_own_version() -> None:
    assert isinstance(deploy_version, str)
    assert deploy_version  # non-empty; independent of the server version


def test_commands_never_shell_out(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    def _forbidden(*_args, **_kwargs):
        raise AssertionError("the deployer CLI must not shell out (no git operations)")

    for name in ("run", "Popen", "call", "check_call", "check_output"):
        monkeypatch.setattr(subprocess, name, _forbidden)

    config = load_config(str(CONFIG_PATH))
    output = tmp_path / "gitops"

    assert init_tree(config, output, force=False) == 0
    assert render_tree(config, output) == output / config.gitops.path
    assert diff_tree(config, output) == 0
