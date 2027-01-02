"""Platform read client: cluster registry, strict resolution, per-cluster
identity and fail-closed errors (FR-S4-010 … FR-S4-031, AC-S4-001/003)."""

from __future__ import annotations

import pytest

from luban_ci_mcp.platform import (
    ClusterDescriptor,
    ClusterUnreachable,
    KubernetesPlatformClient,
    RBACDenied,
    TargetNotFound,
    TargetRejected,
    caller_identity_headers,
    parse_cluster_registry,
    resolve_cluster,
)


def _registry(**pairs: str):
    """A registry of bare-string URL descriptors (auth defaults applied)."""
    return parse_cluster_registry(dict(pairs))


# -- registry parsing (fail-closed) ------------------------------------------


def test_parse_cluster_registry_accepts_a_bare_string_url() -> None:
    registry = parse_cluster_registry({"snd": "https://snd"}, default_auth="impersonate")
    assert registry["snd"] == ClusterDescriptor(
        name="snd", server="https://snd", auth="impersonate"
    )


def test_parse_cluster_registry_accepts_a_descriptor_object() -> None:
    registry = parse_cluster_registry({"prd": {"server": "https://prd", "auth": "oidc"}})
    assert registry["prd"].auth == "oidc"
    assert registry["prd"].server == "https://prd"


def test_parse_cluster_registry_reads_a_credential_reference() -> None:
    registry = parse_cluster_registry(
        {
            "prd": {
                "server": "https://prd",
                "auth": "impersonate",
                "credential": "/etc/luban-clusters/prd.kubeconfig",
            }
        }
    )
    assert registry["prd"].credential == "/etc/luban-clusters/prd.kubeconfig"


def test_parse_cluster_registry_defaults_the_credential_to_none() -> None:
    registry = parse_cluster_registry({"snd": "https://snd"})
    assert registry["snd"].credential is None


def test_parse_cluster_registry_rejects_an_unknown_auth_mode() -> None:
    with pytest.raises(ClusterUnreachable):
        parse_cluster_registry({"snd": {"server": "https://snd", "auth": "kerberos"}})


def test_parse_cluster_registry_rejects_a_non_string_descriptor() -> None:
    with pytest.raises(ClusterUnreachable):
        parse_cluster_registry({"snd": 42})


def test_parse_cluster_registry_treats_empty_as_no_clusters() -> None:
    assert parse_cluster_registry(None) == {}
    assert parse_cluster_registry("") == {}


# -- cluster resolution ------------------------------------------------------


def test_resolve_cluster_intersects_identity_with_the_registry() -> None:
    assert (
        resolve_cluster(
            identity_clusters=["snd"],
            registry=_registry(snd="https://snd", prd="https://prd"),
        )
        == "snd"
    )


def test_resolve_cluster_denies_when_nothing_is_registered() -> None:
    """AC-S4-003: an empty intersection denies — no first-cluster fallback."""
    with pytest.raises(ClusterUnreachable):
        resolve_cluster(identity_clusters=["snd"], registry={})


def test_resolve_cluster_denies_when_the_identity_has_no_overlap() -> None:
    with pytest.raises(ClusterUnreachable):
        resolve_cluster(identity_clusters=["ghost"], registry=_registry(snd="https://snd"))


def test_resolve_cluster_is_deterministic_without_a_request() -> None:
    assert (
        resolve_cluster(
            identity_clusters=["prd", "snd"], registry=_registry(snd="u", prd="u")
        )
        == "prd"
    )


def test_resolve_cluster_honours_a_granted_requested_cluster() -> None:
    """AC-S4-001: a caller may target a non-first authorized cluster."""
    assert (
        resolve_cluster(
            identity_clusters=["snd", "prd"],
            registry=_registry(snd="u", prd="u"),
            requested="prd",
        )
        == "prd"
    )


def test_resolve_cluster_rejects_an_unauthorized_requested_cluster() -> None:
    """AC-S4-007: a raw caller-supplied cluster is never trusted."""
    with pytest.raises(TargetRejected):
        resolve_cluster(
            identity_clusters=["snd"],
            registry=_registry(snd="u", prd="u"),
            requested="prd",
        )


# -- per-cluster caller identity ---------------------------------------------


def test_caller_identity_headers_forwards_the_token_for_an_oidc_cluster() -> None:
    headers = caller_identity_headers(
        ClusterDescriptor(name="prd", server="u", auth="oidc"),
        caller_token="jwt-123",
        identity=None,
    )
    assert headers == [("Authorization", "Bearer jwt-123")]


def test_caller_identity_headers_omits_the_token_when_absent() -> None:
    headers = caller_identity_headers(
        ClusterDescriptor(name="prd", server="u", auth="oidc"),
        caller_token=None,
        identity=None,
    )
    assert headers == []


def test_caller_identity_headers_impersonates_subject_and_groups() -> None:
    class _Identity:
        subject = "alice"
        groups = ["devs", "luban"]

    headers = caller_identity_headers(
        ClusterDescriptor(name="snd", server="u", auth="impersonate"),
        caller_token=None,
        identity=_Identity(),
    )
    assert headers == [
        ("Impersonate-User", "alice"),
        ("Impersonate-Group", "devs"),
        ("Impersonate-Group", "luban"),
    ]


# -- error semantics ---------------------------------------------------------


def test_platform_error_codes_are_distinct() -> None:
    assert ClusterUnreachable.code == "cluster_unreachable"
    assert RBACDenied.code == "rbac_denied"
    assert TargetNotFound.code == "not_found"
    assert TargetRejected.code == "scope_violation"


class _FakeObject:
    def __init__(self, data: dict) -> None:
        self._data = data

    def to_dict(self) -> dict:
        return self._data


class _FakeCore:
    def __init__(self, *, configmaps: dict | None = None, error: Exception | None = None) -> None:
        self._configmaps = configmaps or {}
        self._error = error
        self.reads = 0

    def read_namespaced_config_map(self, name: str, namespace: str) -> _FakeObject:
        self.reads += 1
        if self._error is not None:
            raise self._error
        return _FakeObject({"data": self._configmaps[(namespace, name)]})

    def list_namespace(self, label_selector: str | None = None) -> object:  # noqa: ARG002
        return type("Result", (), {"items": []})()


def _client(core: _FakeCore) -> KubernetesPlatformClient:
    return KubernetesPlatformClient(core_api=core, custom_api=object())


def test_cluster_registry_is_read_once_and_cached() -> None:
    core = _FakeCore(configmaps={("luban-ci", "luban-config"): {"cluster_registry": '{"snd": "u"}'}})
    client = _client(core)

    assert client.cluster_registry()["snd"].server == "u"
    assert client.cluster_registry()["snd"].server == "u"
    assert core.reads == 1


def test_cluster_registry_with_invalid_json_fails_closed() -> None:
    core = _FakeCore(configmaps={("luban-ci", "luban-config"): {"cluster_registry": "not json"}})

    with pytest.raises(ClusterUnreachable):
        _client(core).cluster_registry()


@pytest.mark.parametrize(
    ("status", "expected"),
    [(403, RBACDenied), (404, TargetNotFound), (500, ClusterUnreachable), (None, ClusterUnreachable)],
)
def test_read_errors_are_mapped_by_status(status: int | None, expected: type) -> None:
    error = Exception("boom")
    if status is not None:
        error.status = status  # type: ignore[attr-defined]
    core = _FakeCore(error=error)

    with pytest.raises(expected):
        _client(core).get_configmap("luban-ci", "luban-config")


# -- in-cluster construction -------------------------------------------------


def test_from_in_cluster_uses_the_kubernetes_incluster_loader(monkeypatch) -> None:
    """Regression: ``from_in_cluster`` must call ``load_incluster_config``.

    The earlier ``load_in_cluster_config`` typo only surfaced on a real deploy,
    because the acceptance harness injected an already-built client.
    """
    from kubernetes import client as k8s_client
    from kubernetes import config as k8s_config

    loaded: list[str] = []
    monkeypatch.setattr(k8s_config, "load_incluster_config", lambda: loaded.append("loaded"))
    monkeypatch.setattr(k8s_client, "CoreV1Api", lambda: "core")
    monkeypatch.setattr(k8s_client, "CustomObjectsApi", lambda: "custom")

    client = KubernetesPlatformClient.from_in_cluster()

    assert loaded == ["loaded"]
    assert client._core == "core"
    assert client._custom == "custom"


# -- workflow pod logs (FR-S6-022) -------------------------------------------


class _FakeContainer:
    def __init__(self, name: str) -> None:
        self.name = name


class _FakePod:
    def __init__(self, name: str, containers: list[str] | None) -> None:
        self.metadata = type("Meta", (), {"name": name})()
        self.spec = (
            None
            if containers is None
            else type("Spec", (), {"containers": [_FakeContainer(c) for c in containers]})()
        )


class _FakeLogCore:
    def __init__(self, pods: list[_FakePod], logs: dict[str, str]) -> None:
        self._pods = pods
        self._logs = logs
        self.reads: list[tuple] = []

    def list_namespaced_pod(self, namespace: str, label_selector: str | None = None):  # noqa: ARG002
        return type("Result", (), {"items": self._pods})()

    def read_namespaced_pod_log(
        self, name: str, namespace: str, *, tail_lines=None, container=None
    ):  # noqa: ARG002
        self.reads.append((name, container, tail_lines))
        return self._logs.get(name, "")


def test_log_container_prefers_main_then_sole_then_none() -> None:
    from luban_ci_mcp.platform import _log_container

    assert _log_container(_FakePod("p", ["init", "wait", "main"])) == "main"
    assert _log_container(_FakePod("p", ["only"])) == "only"
    assert _log_container(_FakePod("p", None)) is None


def test_get_workflow_logs_reads_the_main_container_and_bounds_the_tail() -> None:
    core = _FakeLogCore(
        pods=[_FakePod("acceptance-build-bbbbbbbb", ["init", "wait", "main"])],
        logs={"acceptance-build-bbbbbbbb": "error: build failed"},
    )
    client = _client(core)

    text = client.get_workflow_logs("ci-dwt", "acceptance-build-bbbbbbbb", tail_lines=200)

    assert text == "error: build failed"
    assert core.reads == [("acceptance-build-bbbbbbbb", "main", 200)]
