"""Platform read client: cluster resolution and fail-closed errors
(FR-S1-020 … FR-S1-022, AC-S1-008 / T-S1-003)."""

from __future__ import annotations

import pytest

from luban_ci_mcp.platform import (
    ClusterUnreachable,
    KubernetesPlatformClient,
    RBACDenied,
    TargetNotFound,
    TargetRejected,
    resolve_cluster,
)

# -- cluster resolution ------------------------------------------------------


def test_resolve_cluster_intersects_identity_with_the_cluster_map() -> None:
    assert (
        resolve_cluster(
            identity_clusters=["snd"],
            cluster_map={"snd": "https://snd", "prd": "https://prd"},
        )
        == "snd"
    )


def test_resolve_cluster_falls_back_to_the_registered_set() -> None:
    assert resolve_cluster(identity_clusters=["ghost"], cluster_map={"snd": "https://snd"}) == "snd"


def test_resolve_cluster_accepts_a_matching_caller_supplied_cluster() -> None:
    assert (
        resolve_cluster(identity_clusters=["snd"], cluster_map={"snd": "u"}, requested="snd")
        == "snd"
    )


def test_resolve_cluster_rejects_a_mismatched_caller_supplied_cluster() -> None:
    """AC-S1-008: the read never trusts a raw caller-supplied cluster."""
    with pytest.raises(TargetRejected):
        resolve_cluster(
            identity_clusters=["snd"],
            cluster_map={"snd": "u", "prd": "u"},
            requested="prd",
        )


def test_resolve_cluster_fails_closed_when_nothing_is_registered() -> None:
    with pytest.raises(ClusterUnreachable):
        resolve_cluster(identity_clusters=["snd"], cluster_map={})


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


def test_cluster_map_is_read_once_and_cached() -> None:
    core = _FakeCore(configmaps={("luban-ci", "luban-config"): {"cluster_map": '{"snd": "u"}'}})
    client = _client(core)

    assert client.cluster_map() == {"snd": "u"}
    assert client.cluster_map() == {"snd": "u"}
    assert core.reads == 1


def test_cluster_map_with_invalid_json_fails_closed() -> None:
    core = _FakeCore(configmaps={("luban-ci", "luban-config"): {"cluster_map": "not json"}})

    with pytest.raises(ClusterUnreachable):
        _client(core).cluster_map()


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
