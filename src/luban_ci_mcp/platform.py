"""Read-only platform client over the Kubernetes/Argo API (FR-S1-020 … FR-S1-022).

Every read capability talks to the cluster through the single ``PlatformClient``
interface, so nothing above it knows about the Kubernetes API and a future
control-plane API can replace it without touching any capability (Art. III).

The concrete implementation authenticates with the pod's in-cluster
ServiceAccount identity and never accepts a caller-supplied cluster: the cluster
is resolved from the ``luban-config`` **cluster registry** and the identity
context (Art. V, VI, VIII). A resolved cluster selects a per-cluster client that
presents the caller's identity (FR-S4-030).
"""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Callable, Sequence
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, Literal, Protocol, runtime_checkable

from .identity import caller_token, current_caller_identity

logger = logging.getLogger(__name__)

ARGO_GROUP = "argoproj.io"
ARGO_VERSION = "v1alpha1"
DEFAULT_LUBAN_CONFIG_NAMESPACE = "luban-ci"
DEFAULT_LUBAN_CONFIG_NAME = "luban-config"
# The `luban-config` ConfigMap key holding the cluster registry (FR-S4-010).
CLUSTER_REGISTRY_KEY = "cluster_registry"

# The cluster resolved for the invocation in flight. Set by ``resolve_cluster``
# so the single ``Runtime.call`` pipeline can stamp the *resolved* cluster on the
# span and audit event without any handler handling clusters (FR-S4-050, Art. I).
_RESOLVED_CLUSTER: ContextVar[str | None] = ContextVar("luban_resolved_cluster", default=None)


def set_resolved_cluster(name: str | None) -> None:
    _RESOLVED_CLUSTER.set(name)


def current_resolved_cluster() -> str | None:
    return _RESOLVED_CLUSTER.get()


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


@dataclass(frozen=True)
class ClusterDescriptor:
    """A registered cluster: its stable name plus how to reach and authenticate it.

    Separates **cluster identity** from **environment** (FR-S4-011): a cluster
    name is a stable id, never an ``snd``/``prd`` alias. ``auth`` selects how a
    request presents the caller to that cluster (FR-S4-030).
    """

    name: str
    server: str | None = None
    auth: Literal["oidc", "impersonate"] = "impersonate"
    # A server-side credential reference (a kubeconfig path mounted into the
    # server) used only to *perform* the per-cluster caller impersonation — never
    # a caller-supplied value and never a shared broad credential (Art. V).
    credential: str | None = None


ClusterRegistry = dict[str, ClusterDescriptor]


def parse_cluster_registry(
    payload: Any, *, default_auth: Literal["oidc", "impersonate"] = "impersonate"
) -> ClusterRegistry:
    """Parse the registry payload, fail-closed (FR-S4-010/011).

    A name maps to either a bare server URL (auth defaults to ``default_auth``)
    or a descriptor object
    ``{"server": ..., "auth": "oidc"|"impersonate", "credential": <path>}``.
    Anything else is an unavailable/misconfigured cluster and raises.
    """
    if payload in (None, ""):
        return {}
    if not isinstance(payload, dict):
        raise ClusterUnreachable("luban-config 'cluster_registry' must be an object")
    registry: ClusterRegistry = {}
    for name, value in payload.items():
        if isinstance(value, str):
            registry[name] = ClusterDescriptor(name=name, server=value, auth=default_auth)
            continue
        if isinstance(value, dict):
            auth = value.get("auth", default_auth)
            if auth not in ("oidc", "impersonate"):
                raise ClusterUnreachable(
                    f"cluster '{name}' declares an unknown auth mode '{auth}'"
                )
            registry[name] = ClusterDescriptor(
                name=name,
                server=value.get("server"),
                auth=auth,
                credential=value.get("credential"),
            )
            continue
        raise ClusterUnreachable(
            f"cluster '{name}' descriptor must be a string or an object"
        )
    return registry


def resolve_cluster(
    *,
    identity_clusters: Sequence[str],
    registry: ClusterRegistry,
    requested: str | None = None,
) -> str:
    """Resolve the target cluster from the registry + identity — never a raw arg.

    The principal's granted clusters are intersected with the registered
    clusters; an **empty intersection is a denial** — there is no silent
    fallback to a default or first-registered cluster (FR-S4-012, AC-S4-003). A
    caller-supplied ``requested`` cluster is honoured only when it is one of the
    principal's granted, registered clusters; otherwise it is rejected
    (``scope_violation``) so a caller can never target an unauthorized cluster
    (FR-S4-013, AC-S4-007). With no ``requested`` cluster the resolution is
    deterministic (the first granted∩registered name, FR-S4-041).
    """
    known = sorted(name for name in identity_clusters if name in registry)
    if not known:
        raise ClusterUnreachable("no granted cluster is registered for this principal")

    if requested is not None:
        if requested not in known:
            raise TargetRejected(
                f"requested cluster '{requested}' is not an authorized, registered cluster"
            )
        resolved = requested
    else:
        resolved = known[0]

    set_resolved_cluster(resolved)
    return resolved


def caller_identity_headers(
    descriptor: ClusterDescriptor,
    *,
    caller_token: str | None,
    identity: Any | None,
) -> list[tuple[str, str]]:
    """The headers a cluster request carries to present the caller (FR-S4-030).

    An ``oidc`` cluster is presented with the caller's **forwarded bearer
    token**; otherwise the server **impersonates** the caller's subject/groups
    (over the server SA on that cluster). Returns ordered ``(name, value)`` pairs
    so repeated ``Impersonate-Group`` headers are preserved.
    """
    if descriptor.auth == "oidc":
        return [("Authorization", f"Bearer {caller_token}")] if caller_token else []
    headers: list[tuple[str, str]] = []
    subject = getattr(identity, "subject", None)
    if subject:
        headers.append(("Impersonate-User", str(subject)))
    for group in getattr(identity, "groups", None) or []:
        headers.append(("Impersonate-Group", str(group)))
    return headers


def _append_header(api_client: Any, name: str, value: str) -> None:
    """Set ``name`` on an ``ApiClient``, preserving repeats as a list."""
    existing = api_client.default_headers.get(name)
    if existing is None:
        api_client.default_headers[name] = value
    elif isinstance(existing, list):
        existing.append(value)
    else:
        api_client.default_headers[name] = [existing, value]


# Argo's step container; its `main` container carries the step's own output.
_LOG_CONTAINER = "main"


def _log_container(pod: Any) -> str | None:
    """The container whose logs represent a workflow pod's output (FR-S6-022).

    Argo runs an executor pod with several containers (the step's ``main`` plus
    the executor's ``init``/``wait``), so reading the pod's logs without naming a
    container is rejected by the API. Prefer ``main``; otherwise fall back to the
    pod's sole container. Returns ``None`` when the pod reports no containers (a
    fake/incomplete object), leaving the API default in place.
    """
    containers = getattr(getattr(pod, "spec", None), "containers", None) or []
    names = [getattr(container, "name", None) for container in containers]
    names = [name for name in names if name]
    if not names:
        return None
    return _LOG_CONTAINER if _LOG_CONTAINER in names else names[0]


SERVICE_ACCOUNT_DIR = "/var/run/secrets/kubernetes.io/serviceaccount"


def _cluster_api_client(descriptor: ClusterDescriptor) -> Any:
    """The base ``ApiClient`` for a cluster, using the **server's** credential.

    This is *not* the caller's credential — it is the server's own access to the
    cluster, needed only to *perform* the per-request caller impersonation
    (FR-S4-031, Art. V). A descriptor ``credential`` names a server-side
    kubeconfig for that cluster; otherwise the server's in-cluster ServiceAccount
    is used for its home cluster. The caller's identity is layered on as headers
    by the caller, never as a shared broad credential.
    """
    from kubernetes import client
    from kubernetes import config as k8s_config

    if descriptor.credential:
        api_client = k8s_config.new_client_from_config(config_file=descriptor.credential)
        if descriptor.server:
            api_client.configuration.host = descriptor.server
        return api_client

    configuration = client.Configuration()
    configuration.host = descriptor.server or "https://kubernetes.default.svc"
    token_path = os.path.join(SERVICE_ACCOUNT_DIR, "token")
    if os.path.exists(token_path):
        with open(token_path, encoding="utf-8") as handle:
            bearer = handle.read().strip()
        configuration.api_key = {"authorization": f"Bearer {bearer}"}
        configuration.ssl_ca_cert = os.path.join(SERVICE_ACCOUNT_DIR, "ca.crt")
    return client.ApiClient(configuration=configuration)


@runtime_checkable
class PlatformClient(Protocol):
    """The reads the capabilities need. Backed by Kubernetes today."""

    def cluster_registry(self) -> ClusterRegistry: ...

    def list_workflows(
        self, namespace: str, *, label_selector: str | None = None
    ) -> list[dict[str, Any]]: ...

    def get_workflow(self, namespace: str, name: str) -> dict[str, Any]: ...

    def get_workflow_logs(
        self, namespace: str, name: str, *, tail_lines: int | None = None
    ) -> str: ...

    def create_workflow(self, namespace: str, manifest: dict[str, Any]) -> dict[str, Any]: ...

    def terminate_workflow(self, namespace: str, name: str) -> None: ...

    def list_applications(self, namespace: str) -> list[dict[str, Any]]: ...

    def list_appprojects(self, namespace: str) -> list[dict[str, Any]]: ...

    def get_configmap(self, namespace: str, name: str) -> dict[str, Any]: ...

    def list_namespaces(self, *, label_selector: str | None = None) -> list[dict[str, Any]]: ...


@runtime_checkable
class PlatformClientFactory(Protocol):
    """Resolves the cluster registry and a per-cluster client (FR-S4-010…022)."""

    def registry(self) -> ClusterRegistry: ...

    def client_for(self, cluster: str | None) -> PlatformClient: ...


class KubernetesPlatformClient:
    """A Kubernetes-backed client bound to one cluster (Art. V)."""

    def __init__(
        self,
        *,
        core_api: Any,
        custom_api: Any,
        luban_config_namespace: str = DEFAULT_LUBAN_CONFIG_NAMESPACE,
        luban_config_name: str = DEFAULT_LUBAN_CONFIG_NAME,
        registry_key: str = CLUSTER_REGISTRY_KEY,
        default_auth: Literal["oidc", "impersonate"] = "impersonate",
    ) -> None:
        self._core = core_api
        self._custom = custom_api
        self._luban_config_namespace = luban_config_namespace
        self._luban_config_name = luban_config_name
        self._registry_key = registry_key
        self._default_auth = default_auth
        self._registry: ClusterRegistry | None = None

    @classmethod
    def from_in_cluster(
        cls,
        *,
        luban_config_namespace: str = DEFAULT_LUBAN_CONFIG_NAMESPACE,
        luban_config_name: str = DEFAULT_LUBAN_CONFIG_NAME,
        registry_key: str = CLUSTER_REGISTRY_KEY,
        default_auth: Literal["oidc", "impersonate"] = "impersonate",
    ) -> "KubernetesPlatformClient":
        """The server's own cluster, authenticated by its in-cluster SA (Art. V).

        Used to read the cluster registry and readiness signals; per-cluster
        operations resolve their own client via :meth:`for_cluster`.
        """
        from kubernetes import client
        from kubernetes import config as k8s_config

        k8s_config.load_incluster_config()
        return cls(
            core_api=client.CoreV1Api(),
            custom_api=client.CustomObjectsApi(),
            luban_config_namespace=luban_config_namespace,
            luban_config_name=luban_config_name,
            registry_key=registry_key,
            default_auth=default_auth,
        )

    @classmethod
    def for_cluster(
        cls,
        descriptor: ClusterDescriptor,
        *,
        caller_token: str | None = None,
        identity: Any | None = None,
        luban_config_namespace: str = DEFAULT_LUBAN_CONFIG_NAMESPACE,
        luban_config_name: str = DEFAULT_LUBAN_CONFIG_NAME,
        registry_key: str = CLUSTER_REGISTRY_KEY,
        default_auth: Literal["oidc", "impersonate"] = "impersonate",
    ) -> "KubernetesPlatformClient":
        """A client bound to ``descriptor`` that presents the caller's identity.

        The request carries the caller's forwarded token (``oidc``) or the
        impersonation headers (``impersonate``) — never a shared broad credential
        (FR-S4-030/031, Art. V). The server's own credential for the cluster (a
        descriptor ``credential`` kubeconfig, else its in-cluster ServiceAccount)
        is used only to *perform* that per-request call.
        """
        from kubernetes import client

        api_client = _cluster_api_client(descriptor)
        for name, value in caller_identity_headers(
            descriptor, caller_token=caller_token, identity=identity
        ):
            _append_header(api_client, name, value)
        return cls(
            core_api=client.CoreV1Api(api_client),
            custom_api=client.CustomObjectsApi(api_client),
            luban_config_namespace=luban_config_namespace,
            luban_config_name=luban_config_name,
            registry_key=registry_key,
            default_auth=default_auth,
        )

    # -- reads -----------------------------------------------------------

    def cluster_registry(self) -> ClusterRegistry:
        """The registered clusters, read once from ``luban-config`` (FR-S4-010)."""
        if self._registry is None:
            raw = self.get_configmap(self._luban_config_namespace, self._luban_config_name)
            data = raw.get("data", {}) if isinstance(raw, dict) else {}
            try:
                payload = json.loads(data.get(self._registry_key) or "{}")
            except json.JSONDecodeError as exc:
                raise ClusterUnreachable(
                    f"luban-config '{self._registry_key}' is not valid JSON"
                ) from exc
            self._registry = parse_cluster_registry(payload, default_auth=self._default_auth)
        return self._registry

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

    def get_workflow_logs(
        self, namespace: str, name: str, *, tail_lines: int | None = None
    ) -> str:
        """Concatenate the logs of a workflow's pods, tail-bounded (FR-S6-022).

        A build's logs live on the pods the workflow run created; the client
        reads them through the same per-cluster, caller-presenting connection as
        every other read — no kpack/CI credential is involved (FR-S6-042).

        An Argo pod runs more than one container (its `main` step container plus
        the executor's `init`/`wait`), so the container to read is selected
        explicitly rather than left to the API default (which errors for a
        multi-container pod). The step's own output is the `main` container.
        """
        pods = self._call(
            self._core.list_namespaced_pod,
            namespace,
            label_selector=f"workflows.argoproj.io/workflow={name}",
        )
        chunks: list[str] = []
        for pod in pods.items:
            pod_name = pod.metadata.name
            container = _log_container(pod)
            kwargs = {} if container is None else {"container": container}
            try:
                chunks.append(
                    self._call(
                        self._core.read_namespaced_pod_log,
                        pod_name,
                        namespace,
                        tail_lines=tail_lines,
                        **kwargs,
                    )
                )
            except TargetNotFound:
                continue
        return "\n".join(chunk for chunk in chunks if chunk)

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


class KubernetesPlatformFactory:
    """Resolves the registry and a per-cluster client from configuration.

    The registry is read from the server's own cluster; a client is built per
    resolved cluster, presenting the caller's identity (FR-S4-030). A cluster
    absent from the registry is unavailable — there is no default substitution
    (FR-S4-010). Clients are not cached across requests because the presented
    identity is per-request (Art. V).
    """

    def __init__(
        self,
        *,
        luban_config_namespace: str = DEFAULT_LUBAN_CONFIG_NAMESPACE,
        luban_config_name: str = DEFAULT_LUBAN_CONFIG_NAME,
        registry_key: str = CLUSTER_REGISTRY_KEY,
        default_auth: Literal["oidc", "impersonate"] = "impersonate",
        home_client: KubernetesPlatformClient | None = None,
    ) -> None:
        self._luban_config_namespace = luban_config_namespace
        self._luban_config_name = luban_config_name
        self._registry_key = registry_key
        self._default_auth = default_auth
        self._home_client = home_client

    def _home(self) -> KubernetesPlatformClient:
        if self._home_client is None:
            self._home_client = KubernetesPlatformClient.from_in_cluster(
                luban_config_namespace=self._luban_config_namespace,
                luban_config_name=self._luban_config_name,
                registry_key=self._registry_key,
                default_auth=self._default_auth,
            )
        return self._home_client

    def registry(self) -> ClusterRegistry:
        return self._home().cluster_registry()

    def client_for(self, cluster: str | None) -> PlatformClient:
        if cluster is None:
            return self._home()
        descriptor = self.registry().get(cluster)
        if descriptor is None:
            raise ClusterUnreachable(f"cluster '{cluster}' is not registered")
        return KubernetesPlatformClient.for_cluster(
            descriptor,
            caller_token=caller_token(),
            identity=current_caller_identity(),
            luban_config_namespace=self._luban_config_namespace,
            luban_config_name=self._luban_config_name,
            registry_key=self._registry_key,
            default_auth=self._default_auth,
        )
