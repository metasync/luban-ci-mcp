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
from luban_ci_mcp.policies import AllowAllPolicy

REPO_ROOT = Path(__file__).resolve().parents[1]
SCHEMA_DIR = REPO_ROOT / "shared" / "contracts" / "schemas"
MANIFESTS_DIR = REPO_ROOT / "manifests"


@pytest.fixture(scope="session")
def schema_dir() -> Path:
    return SCHEMA_DIR


@pytest.fixture(scope="session")
def manifests_dir() -> Path:
    return MANIFESTS_DIR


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

    def _make(
        *,
        backend=None,
        policy=None,
        stream=None,
        tracer=None,
    ) -> Runtime:
        return Runtime(
            settings=settings,
            catalog=load_catalog(settings.catalog_path, settings.schema_dir),
            backend=backend or MockOperationBackend(),
            policy=policy or AllowAllPolicy(),
            audit=AuditEmitter("stderr", stream=stream if stream is not None else io.StringIO()),
            tracer=tracer or trace.get_tracer("luban-ci-mcp-tests"),
        )

    return _make
