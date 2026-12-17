"""Observability: tracing and audit emission (FR-S0-060, FR-S0-061).

Spans and audit events are emitted for every invocation by the capability
runtime, so instrumentation lives in one place rather than in each tool.
"""

from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timezone
from typing import Any, TextIO

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from .config import Settings
from .contracts import AuditEvent

_initialized = False


def init_tracing(settings: Settings) -> trace.Tracer:
    """Configure and return a tracer.

    The OTLP exporter is only attached when an endpoint is configured, so local
    runs and tests need no collector.
    """
    global _initialized
    if not _initialized:
        provider = TracerProvider(
            resource=Resource.create({"service.name": settings.otel_service_name})
        )
        if settings.otel_exporter_otlp_endpoint:
            from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

            provider.add_span_processor(
                BatchSpanProcessor(
                    OTLPSpanExporter(endpoint=settings.otel_exporter_otlp_endpoint)
                )
            )
        trace.set_tracer_provider(provider)
        _initialized = True
    return trace.get_tracer(settings.otel_service_name)


def arguments_digest(arguments: dict[str, Any] | None) -> str:
    """Stable hash of invocation arguments.

    Audit records the digest rather than raw arguments so sensitive values are
    not persisted verbatim.
    """
    payload = json.dumps(arguments or {}, sort_keys=True, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


class AuditEmitter:
    """Emits audit events as structured JSON lines (Art. IX).

    ``none`` disables emission (used only in tests that assert no output).
    """

    def __init__(self, sink: str, stream: TextIO | None = None) -> None:
        self._sink = sink
        if stream is not None:
            self._stream = stream
        elif sink == "stdout":
            self._stream = sys.stdout
        else:
            self._stream = sys.stderr

    @property
    def enabled(self) -> bool:
        return self._sink != "none"

    def emit(self, event: AuditEvent) -> dict[str, Any]:
        payload = event.model_dump(mode="json", exclude_none=True)
        if self.enabled:
            self._stream.write(json.dumps(payload, sort_keys=True) + "\n")
            self._stream.flush()
        return payload


def now_iso() -> datetime:
    return datetime.now(timezone.utc)
