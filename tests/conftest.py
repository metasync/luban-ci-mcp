"""Shared fixtures for the luban-ci-mcp test suite.

Fixtures here keep the tests offline and deterministic: no cluster, no IdP, and
no OTLP collector are required to run the suite.
"""

from __future__ import annotations

import io
import json
from pathlib import Path

import jsonschema
import pytest
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

from luban_ci_mcp.capabilities import Runtime
from luban_ci_mcp.catalog import load_catalog
from luban_ci_mcp.config import Settings
from luban_ci_mcp.observability import AuditEmitter
from luban_ci_mcp.operations import MockOperationBackend
from luban_ci_mcp.platform import ClusterUnreachable, TargetNotFound, parse_cluster_registry
from luban_ci_mcp.policies import AllowAllPolicy

REPO_ROOT = Path(__file__).resolve().parents[1]
SCHEMA_DIR = REPO_ROOT / "shared" / "contracts" / "schemas"


def _parse_label_selector(selector: str) -> dict[str, str]:
    """Parse a Kubernetes ``key=value,key2=value2`` label selector (equality only)."""
    pairs = (pair.split("=", 1) for pair in selector.split(",") if "=" in pair)
    return {key: value for key, value in pairs}


class FakePlatformClient:
    """In-memory ``PlatformClient`` so the read/write tests need no cluster.

    Every read and write records its call so tests can assert *what* was queried
    or created, and per-namespace maps make tenant-isolation negative tests
    explicit. Created workflows are stored so a submit is observable via
    ``get_workflow``/``list_workflows``.
    """

    def __init__(
        self,
        *,
        cluster_registry: dict | None = None,
        workflows: dict[str, list[dict]] | None = None,
        applications: dict[str, list[dict]] | None = None,
        appprojects: dict[str, list[dict]] | None = None,
        configmaps: dict[tuple[str, str], dict] | None = None,
        namespaces: list[dict] | None = None,
        logs: dict[tuple[str, str], str] | None = None,
    ) -> None:
        self._cluster_registry = (
            cluster_registry if cluster_registry is not None else {"snd": "https://snd.example"}
        )
        self._workflows = {name: list(items) for name, items in (workflows or {}).items()}
        self._applications = applications or {}
        self._appprojects = appprojects or {}
        self._configmaps = configmaps or {}
        self._namespaces = namespaces or []
        self._logs = logs or {}
        self.calls: list[tuple] = []
        self._created = 0

    def cluster_registry(self) -> dict:
        return parse_cluster_registry(self._cluster_registry)

    def list_workflows(self, namespace: str, *, label_selector: str | None = None) -> list[dict]:
        self.calls.append(("list_workflows", namespace, label_selector))
        items = list(self._workflows.get(namespace, []))
        if label_selector is None:
            return items
        wanted = _parse_label_selector(label_selector)
        return [
            item
            for item in items
            if all(
                str((item.get("metadata") or {}).get("labels", {}).get(key)) == value
                for key, value in wanted.items()
            )
        ]

    def get_workflow(self, namespace: str, name: str) -> dict:
        self.calls.append(("get_workflow", namespace, name))
        for workflow in self._workflows.get(namespace, []):
            if (workflow.get("metadata") or {}).get("name") == name:
                return workflow
        raise TargetNotFound(f"workflow '{name}' not found in '{namespace}'")

    def get_workflow_logs(self, namespace: str, name: str, *, tail_lines: int | None = None) -> str:
        self.calls.append(("get_workflow_logs", namespace, name, tail_lines))
        text = self._logs.get((namespace, name))
        if text is None:
            raise TargetNotFound(f"workflow '{name}' not found in '{namespace}'")
        if tail_lines is not None:
            lines = text.splitlines()
            if len(lines) > tail_lines:
                return "\n".join(lines[-tail_lines:])
        return text

    def create_workflow(self, namespace: str, manifest: dict) -> dict:
        self.calls.append(("create_workflow", namespace, manifest))
        self._created += 1
        metadata = dict(manifest.get("metadata") or {})
        name = metadata.get("name") or f"{metadata.get('generateName') or 'workflow-'}{self._created:05d}"
        workflow = {
            "metadata": {
                **metadata,
                "name": name,
                "namespace": namespace,
                "labels": dict(metadata.get("labels") or {}),
            },
            "spec": manifest.get("spec") or {},
            "status": {"phase": "Pending"},
        }
        self._workflows.setdefault(namespace, []).append(workflow)
        return workflow

    def terminate_workflow(self, namespace: str, name: str) -> None:
        self.calls.append(("terminate_workflow", namespace, name))
        for workflow in self._workflows.get(namespace, []):
            if (workflow.get("metadata") or {}).get("name") == name:
                status = workflow.setdefault("status", {})
                status["phase"] = "Failed"
                status["message"] = "workflow terminated"
                return
        raise TargetNotFound(f"workflow '{name}' not found in '{namespace}'")

    def list_applications(self, namespace: str) -> list[dict]:
        self.calls.append(("list_applications", namespace))
        return list(self._applications.get(namespace, []))

    def list_appprojects(self, namespace: str) -> list[dict]:
        self.calls.append(("list_appprojects", namespace))
        return list(self._appprojects.get(namespace, []))

    def get_configmap(self, namespace: str, name: str) -> dict:
        self.calls.append(("get_configmap", namespace, name))
        try:
            return self._configmaps[(namespace, name)]
        except KeyError:
            raise TargetNotFound(f"configmap '{name}' not found in '{namespace}'") from None

    def list_namespaces(self, *, label_selector: str | None = None) -> list[dict]:
        self.calls.append(("list_namespaces", label_selector))
        return list(self._namespaces)


class FakePlatformFactory:
    """In-memory ``PlatformClientFactory``: a registry + per-cluster clients.

    Lets tests exercise cluster routing (FR-S4-020/021) without a cluster: the
    registry mirrors the home client's registry, and each named cluster resolves
    to its own fake client when supplied (otherwise the home client is reused).
    """

    def __init__(
        self,
        *,
        home: FakePlatformClient | None = None,
        clients: dict[str, FakePlatformClient] | None = None,
        registry: dict | None = None,
    ) -> None:
        self._home = home
        self._clients = dict(clients or {})
        self._registry = registry

    def registry(self) -> dict:
        if self._registry is not None:
            return parse_cluster_registry(self._registry)
        if self._home is not None:
            return self._home.cluster_registry()
        return {}

    def client_for(self, cluster: str | None) -> FakePlatformClient:
        if cluster is None:
            if self._home is None:
                raise ClusterUnreachable("no home cluster registered")
            return self._home
        if cluster in self._clients:
            return self._clients[cluster]
        if self._home is not None and cluster in self.registry():
            return self._home
        raise ClusterUnreachable(f"cluster '{cluster}' is not registered")


@pytest.fixture()
def fake_platform_factory():
    """Factory returning an in-memory ``PlatformClientFactory``."""
    return FakePlatformFactory


@pytest.fixture()
def fake_platform():
    """Factory returning an in-memory ``PlatformClient`` (``FakePlatformClient``)."""
    return FakePlatformClient


# The platform status marker the bootstrap workflow writes on success (S3). It
# lives in the Luban CI namespace under the configured marker name.
MARKER_NAMESPACE = "luban-ci"
MARKER_NAME = "luban-platform-status"


def platform_status_marker(**data: str) -> dict:
    """The marker ConfigMap payload (its presence means readiness → true)."""
    return {
        "data": {
            "git_organization": "metasync",
            "infra_ci_repo": "luban-infra-ci",
            "infra_cd_repo": "luban-infra-cd",
            "bootstrapped_at": "2026-12-20T14:29:41Z",
            **data,
        }
    }


@pytest.fixture()
def bootstrapped_platform(fake_platform):
    """Factory returning a ``FakePlatformClient`` whose status marker is present.

    Used by tests that exercise a project-scoped write's apply path, which now
    requires the platform to be bootstrapped (FR-S3-030).
    """

    def _make(**kwargs) -> FakePlatformClient:
        configmaps = dict(kwargs.pop("configmaps", None) or {})
        configmaps.setdefault(
            (MARKER_NAMESPACE, MARKER_NAME), platform_status_marker()
        )
        return fake_platform(configmaps=configmaps, **kwargs)

    return _make


@pytest.fixture(scope="session")
def schema_dir() -> Path:
    return SCHEMA_DIR


@pytest.fixture(scope="session")
def rendered_deploy(tmp_path_factory) -> Path:
    """Render the committed ``deploy.yaml`` template into a temp tree.

    The deploy manifests are generated (S1.6), so manifest tests assert on the
    *rendered* output — keeping them in lock-step with ``deploy.yaml`` and the
    deploy template.
    """
    from luban_ci_mcp_deploy.commands import render_tree
    from luban_ci_mcp_deploy.config import load_config

    config = load_config(str(REPO_ROOT / "deploy.yaml"))
    return render_tree(config, tmp_path_factory.mktemp("gitops"))


@pytest.fixture(scope="session")
def deploy_base_dir(rendered_deploy: Path) -> Path:
    return rendered_deploy / "base"


@pytest.fixture(scope="session")
def schemas() -> dict[str, dict]:
    return {
        path.name: json.loads(path.read_text(encoding="utf-8"))
        for path in sorted(SCHEMA_DIR.glob("*.json"))
    }


@pytest.fixture(scope="session")
def schema_registry(schemas: dict[str, dict]) -> Registry:
    """A ``referencing`` registry keyed by each schema's ``$id`` so cross-file
    ``$ref`` (e.g. tool-invocation -> operation) resolves without network access.
    """
    return Registry().with_resources(
        [
            (document["$id"], Resource.from_contents(document, default_specification=DRAFT202012))
            for document in schemas.values()
            if "$id" in document
        ]
    )


@pytest.fixture(scope="session")
def validate(schema_registry: Registry):
    """Return ``validate(payload, schema)`` raising on the first schema error."""

    def _validate(payload: dict, schema: dict) -> None:
        validator = jsonschema.Draft202012Validator(schema, registry=schema_registry)
        errors = sorted(validator.iter_errors(payload), key=lambda e: list(e.path))
        assert not errors, "; ".join(e.message for e in errors)

    return _validate


@pytest.fixture()
def settings() -> Settings:
    """Offline defaults: no auth, no audit noise, a single demo tenant."""
    return Settings(
        audit_sink="none",
        default_tenants=["demo"],
        default_environments=["snd"],
        default_clusters=["snd"],
    )


@pytest.fixture()
def tracer_and_exporter() -> tuple[trace.Tracer, InMemorySpanExporter]:
    provider = TracerProvider()
    exporter = InMemorySpanExporter()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    return provider.get_tracer("luban-ci-mcp-tests"), exporter


@pytest.fixture()
def make_runtime(settings: Settings):
    """Factory building a ``Runtime`` with overridable seams."""
    base_settings = settings

    def _make(
        *,
        backend=None,
        policy=None,
        stream=None,
        tracer=None,
        platform=None,
        platform_factory=None,
        settings=None,
        limiter=None,
        approvals=None,
    ) -> Runtime:
        active = settings or base_settings
        factory = platform_factory
        if factory is None and platform is not None:
            factory = FakePlatformFactory(home=platform)
        return Runtime(
            settings=active,
            catalog=load_catalog(active.catalog_path, active.schema_dir),
            backend=backend or MockOperationBackend(),
            policy=policy or AllowAllPolicy(),
            audit=AuditEmitter("stderr", stream=stream if stream is not None else io.StringIO()),
            tracer=tracer or trace.get_tracer("luban-ci-mcp-tests"),
            limiter=limiter,
            platform_factory=factory,
            approvals=approvals,
        )

    return _make
