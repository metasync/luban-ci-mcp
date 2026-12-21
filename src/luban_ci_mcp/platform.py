"""Read-only platform client over the Kubernetes/Argo API (FR-S1-020 … FR-S1-022).

Every read capability talks to the cluster through the single ``PlatformClient``
interface, so nothing above it knows about the Kubernetes API and a future
control-plane API can replace it without touching any capability (Art. III).

The concrete implementation authenticates with the pod's in-cluster
ServiceAccount identity and never accepts a caller-supplied cluster: the cluster
is resolved from ``luban-config`` ``cluster_map`` and the identity context
(Art. V, VI, VIII).
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Sequence
from typing import Any, Protocol, runtime_checkable

logger = logging.getLogger(__name__)

ARGO_GROUP = "argoproj.io"
ARGO_VERSION = "v1alpha1"
DEFAULT_LUBAN_CONFIG_NAMESPACE = "luban-ci"
DEFAULT_LUBAN_CONFIG_NAME = "luban-config"


class PlatformError(Exception):
    """Base class for read failures. Each subclass maps to a distinct error."""

    code = "platform_error"


class ClusterUnreachable(PlatformError):
    code = "cluster_unreachable"


class RBACDenied(PlatformError):
    code = "rbac_denied"


class TargetNotFound(PlatformError):
    code = "not_found"


class TargetRejected(PlatformError):
    """A caller-supplied cluster target did not match the resolved cluster (Art. VIII)."""

    code = "scope_violation"


@runtime_checkable
class PlatformClient(Protocol):
    """The reads the capabilities need. Backed by Kubernetes today."""

    def cluster_map(self) -> dict[str, str]: ...

    def list_workflows(
        self, namespace: str, *, label_selector: str | None = None
    ) -> list[dict[str, Any]]: ...

    def get_workflow(self, namespace: str, name: str) -> dict[str, Any]: ...

    def create_workflow(self, namespace: str, manifest: dict[str, Any]) -> dict[str, Any]: ...

    def terminate_workflow(self, namespace: str, name: str) -> None: ...

    def list_applications(self, namespace: str) -> list[dict[str, Any]]: ...

    def list_appprojects(self, namespace: str) -> list[dict[str, Any]]: ...

    def get_configmap(self, namespace: str, name: str) -> dict[str, Any]: ...

    def list_namespaces(self, *, label_selector: str | None = None) -> list[dict[str, Any]]: ...


def resolve_cluster(
    *,
    identity_clusters: Sequence[str],
    cluster_map: dict[str, str],
    requested: str | None = None,
) -> str:
    """Resolve the target cluster from config + identity — never from a raw arg.

    The principal's granted clusters are intersected with the registered
    ``cluster_map``; an explicit ``requested`` cluster is only accepted when it
    equals the resolved one, otherwise it is rejected (FR-S1-021, AC-S1-008).
    """
    known = [name for name in identity_clusters if name in cluster_map]
    if not known:
        known = sorted(cluster_map)
    if not known:
        raise ClusterUnreachable("no registered cluster is available for this principal")

    resolved = known[0]
    if requested is not None and requested != resolved:
        raise TargetRejected(
            f"requested cluster '{requested}' does not match the resolved cluster '{resolved}'"
        )
    return resolved


class KubernetesPlatformClient:
    """In-cluster read client. Holds no caller-supplied credentials (Art. V)."""

    def __init__(
        self,
        *,
        core_api: Any,
        custom_api: Any,
        luban_config_namespace: str = DEFAULT_LUBAN_CONFIG_NAMESPACE,
        luban_config_name: str = DEFAULT_LUBAN_CONFIG_NAME,
    ) -> None:
        self._core = core_api
        self._custom = custom_api
        self._luban_config_namespace = luban_config_namespace
        self._luban_config_name = luban_config_name
        self._cluster_map: dict[str, str] | None = None

    @classmethod
    def from_in_cluster(
        cls,
        *,
        luban_config_namespace: str = DEFAULT_LUBAN_CONFIG_NAMESPACE,
        luban_config_name: str = DEFAULT_LUBAN_CONFIG_NAME,
    ) -> "KubernetesPlatformClient":
        from kubernetes import client
        from kubernetes import config as k8s_config

        k8s_config.load_incluster_config()
        return cls(
            core_api=client.CoreV1Api(),
            custom_api=client.CustomObjectsApi(),
            luban_config_namespace=luban_config_namespace,
            luban_config_name=luban_config_name,
        )

    # -- reads -----------------------------------------------------------

    def cluster_map(self) -> dict[str, str]:
        if self._cluster_map is None:
            raw = self.get_configmap(self._luban_config_namespace, self._luban_config_name)
            data = raw.get("data", {}) if isinstance(raw, dict) else {}
            try:
                self._cluster_map = json.loads(data.get("cluster_map") or "{}")
            except json.JSONDecodeError as exc:
                raise ClusterUnreachable("luban-config 'cluster_map' is not valid JSON") from exc
        return self._cluster_map

    def list_workflows(
        self, namespace: str, *, label_selector: str | None = None
    ) -> list[dict[str, Any]]:
        result = self._call(
            self._custom.list_namespaced_custom_object,
            ARGO_GROUP,
            ARGO_VERSION,
            namespace,
            "workflows",
            label_selector=label_selector,
        )
        return list(result.get("items", []))

    def get_workflow(self, namespace: str, name: str) -> dict[str, Any]:
        return self._call(
            self._custom.get_namespaced_custom_object,
            ARGO_GROUP,
            ARGO_VERSION,
            namespace,
            "workflows",
            name,
        )

    def create_workflow(self, namespace: str, manifest: dict[str, Any]) -> dict[str, Any]:
        return self._call(
            self._custom.create_namespaced_custom_object,
            ARGO_GROUP,
            ARGO_VERSION,
            namespace,
            "workflows",
            manifest,
        )

    def terminate_workflow(self, namespace: str, name: str) -> None:
        self._call(
            self._custom.patch_namespaced_custom_object,
            ARGO_GROUP,
            ARGO_VERSION,
            namespace,
            "workflows",
            name,
            {"spec": {"shutdown": "Terminate"}},
        )

    def list_applications(self, namespace: str) -> list[dict[str, Any]]:
        result = self._call(
            self._custom.list_namespaced_custom_object,
            ARGO_GROUP,
            ARGO_VERSION,
            namespace,
            "applications",
        )
        return list(result.get("items", []))

    def list_appprojects(self, namespace: str) -> list[dict[str, Any]]:
        result = self._call(
            self._custom.list_namespaced_custom_object,
            ARGO_GROUP,
            ARGO_VERSION,
            namespace,
            "appprojects",
        )
        return list(result.get("items", []))

    def get_configmap(self, namespace: str, name: str) -> dict[str, Any]:
        config_map = self._call(self._core.read_namespaced_config_map, name, namespace)
        return config_map.to_dict()

    def list_namespaces(self, *, label_selector: str | None = None) -> list[dict[str, Any]]:
        result = self._call(self._core.list_namespace, label_selector=label_selector)
        return [namespace.to_dict() for namespace in result.items]

    # -- error mapping ---------------------------------------------------

    def _call(self, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        try:
            return fn(*args, **kwargs)
        except PlatformError:
            raise
        except Exception as exc:  # noqa: BLE001 - normalized below
            raise _map_error(exc) from exc


def _map_error(exc: Exception) -> PlatformError:
    status = getattr(exc, "status", None)
    if status == 403:
        return RBACDenied(str(exc))
    if status == 404:
        return TargetNotFound(str(exc))
    return ClusterUnreachable(str(exc))
