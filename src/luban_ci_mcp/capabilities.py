"""Capability runtime: one place that enforces policy, authorization, audit and
tracing for every invocation (Art. II, IX, X; FR-S0-060, FR-S0-061).

Handlers stay trivial because everything cross-cutting lives here.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, Awaitable, Callable

from opentelemetry import trace

from .catalog import Catalog, CatalogEntry, load_catalog
from .config import Settings
from .contracts import (
    AuditEvent,
    Decision,
    IdentityContext,
    Principal,
    Target,
    utcnow,
)
from .identity import AuthorizationError, authorize
from .observability import AuditEmitter, arguments_digest, init_tracing
from .operations import (
    ArgoOperationBackend,
    MockOperationBackend,
    OperationBackend,
    OperationNotFound,
)
from .platform import KubernetesPlatformClient, PlatformClient, PlatformError
from .policies import AllowAllPolicy, PolicyDecisionProvider
from .readiness import clear_advisory, current_advisory
from .reads import READ_HANDLERS
from .writes import WRITE_HANDLERS

logger = logging.getLogger(__name__)

Handler = Callable[["Runtime", IdentityContext, dict[str, Any]], Awaitable[dict[str, Any]]]


class CapabilityNotFound(KeyError):
    pass


async def _whoami(runtime: "Runtime", identity: IdentityContext, arguments: dict) -> dict:
    """FR-S0-070: return the caller's identity context."""
    return identity.model_dump(mode="json", exclude_none=True)


async def _get_operation(runtime: "Runtime", identity: IdentityContext, arguments: dict) -> dict:
    """FR-S0-071: return an operation, enforcing tenant scope on its target."""
    operation = await runtime.backend.poll(str(arguments.get("operation_id", "")))
    entry = runtime.catalog.get("get_operation")
    if entry is not None:
        authorize(identity, operation.target, entry)
    return operation.model_dump(mode="json", exclude_none=True)


HANDLERS: dict[str, Handler] = {
    "whoami": _whoami,
    "get_operation": _get_operation,
    **READ_HANDLERS,
    **WRITE_HANDLERS,
}


class Runtime:
    """Binds the catalog, backend, policy and observability together."""

    def __init__(
        self,
        *,
        settings: Settings,
        catalog: Catalog,
        backend: OperationBackend,
        policy: PolicyDecisionProvider,
        audit: AuditEmitter,
        tracer: trace.Tracer,
        platform_factory: Callable[[], PlatformClient] | None = None,
    ) -> None:
        self.settings = settings
        self.catalog = catalog
        self.backend = backend
        self.policy = policy
        self.audit = audit
        self.tracer = tracer
        self._platform_factory = platform_factory
        self._platform: PlatformClient | None = None

    def platform_client(self) -> PlatformClient:
        """Return the platform read client, building it lazily on first use.

        The in-cluster client is only constructed when a read actually needs it,
        so local runs and tests that never read do not require a cluster.
        """
        if self._platform is None:
            factory = self._platform_factory or self._default_platform_factory
            self._platform = factory()
        return self._platform

    def _default_platform_factory(self) -> PlatformClient:
        return KubernetesPlatformClient.from_in_cluster(
            luban_config_namespace=self.settings.platform_luban_config_namespace,
            luban_config_name=self.settings.platform_luban_config_name,
        )

    async def call(
        self,
        name: str,
        identity: IdentityContext,
        arguments: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        arguments = arguments or {}
        clear_advisory()  # a per-invocation advisory never leaks across calls
        entry = self.catalog.get(name)
        if entry is None:
            raise CapabilityNotFound(name)

        target = _extract_target(arguments)
        verdict = self.policy.decide(identity=identity, tool=entry, target=target)
        decision = Decision(
            outcome=verdict.outcome,
            provider=verdict.provider,
            reason=verdict.reason,
        )

        with self.tracer.start_as_current_span(f"mcp/{name}") as span:
            span.set_attribute("mcp.tool", name)
            span.set_attribute("mcp.risk_tier", entry.risk_tier)
            if target is not None and target.project:
                span.set_attribute("mcp.project", target.project)
            trace_id = format(span.get_span_context().trace_id, "032x")

            if decision.outcome == "deny":
                return self._deny(identity, entry, target, decision, trace_id, arguments)

            if decision.outcome == "require_approval":
                return self._deny(
                    identity,
                    entry,
                    target,
                    decision,
                    trace_id,
                    arguments,
                    reason=decision.reason or "approval required",
                )

            try:
                authorize(identity, target, entry)
            except AuthorizationError as exc:
                span.set_attribute("mcp.denied", True)
                return self._deny(
                    identity,
                    entry,
                    target,
                    decision,
                    trace_id,
                    arguments,
                    reason=exc.reason,
                )

            try:
                result = await HANDLERS[name](self, identity, arguments)
            except AuthorizationError as exc:
                span.set_attribute("mcp.denied", True)
                return self._deny(
                    identity,
                    entry,
                    target,
                    decision,
                    trace_id,
                    arguments,
                    reason=exc.reason,
                )
            except OperationNotFound as exc:
                span.record_exception(exc)
                self._audit(
                    identity=identity,
                    entry=entry,
                    target=target,
                    decision=decision,
                    result_status="error",
                    trace_id=trace_id,
                    arguments=arguments,
                )
                raise
            except PlatformError as exc:
                span.set_attribute("mcp.error", exc.code)
                span.record_exception(exc)
                self._audit(
                    identity=identity,
                    entry=entry,
                    target=target,
                    decision=decision,
                    result_status="error",
                    trace_id=trace_id,
                    arguments=arguments,
                )
                return {"accepted": False, "error": {"code": exc.code, "message": str(exc)}}

            operation_id = result.get("operation_id") if isinstance(result, dict) else None
            self._audit(
                identity=identity,
                entry=entry,
                target=target,
                decision=decision,
                result_status="succeeded",
                trace_id=trace_id,
                arguments=arguments,
                operation_id=operation_id,
            )
            return {"accepted": True, "result": result}

    # -- helpers ---------------------------------------------------------

    def _deny(
        self,
        identity: IdentityContext,
        entry: CatalogEntry,
        target: Target | None,
        decision: Decision,
        trace_id: str,
        arguments: dict[str, Any],
        reason: str | None = None,
    ) -> dict[str, Any]:
        reason = reason or decision.reason or f"denied by policy '{decision.provider}'"
        self._audit(
            identity=identity,
            entry=entry,
            target=target,
            decision=decision,
            result_status="denied",
            trace_id=trace_id,
            arguments=arguments,
        )
        return {"accepted": False, "denied_reason": reason}

    def _audit(
        self,
        *,
        identity: IdentityContext,
        entry: CatalogEntry,
        target: Target | None,
        decision: Decision,
        result_status: str,
        trace_id: str,
        arguments: dict[str, Any],
        operation_id: str | None = None,
    ) -> None:
        event = AuditEvent(
            event_id=str(uuid.uuid4()),
            timestamp=utcnow(),
            principal=Principal(
                subject=identity.subject,
                kind=identity.kind,
                agent_id=identity.agent.agent_id if identity.agent else None,
                on_behalf_of=identity.on_behalf_of,
            ),
            tool=entry.name,
            target=target,
            risk_tier=entry.risk_tier,  # type: ignore[arg-type]
            decision=decision,
            operation_id=operation_id,
            result_status=result_status,  # type: ignore[arg-type]
            arguments_digest=arguments_digest(arguments),
            advisory=current_advisory(),
            trace_id=trace_id,
        )
        self.audit.emit(event)


def _extract_target(arguments: dict[str, Any]) -> Target | None:
    raw = arguments.get("target")
    if not isinstance(raw, dict):
        return None
    return Target.model_validate(raw)


def build_runtime(settings: Settings) -> Runtime:
    catalog = load_catalog(settings.catalog_path, settings.schema_dir)
    runtime = Runtime(
        settings=settings,
        catalog=catalog,
        backend=MockOperationBackend(),
        policy=AllowAllPolicy(),
        audit=AuditEmitter(settings.audit_sink),
        tracer=init_tracing(settings),
    )
    # Backend selection by configuration (FR-S2-015). The Argo-backed backend
    # shares the runtime's single platform client, so reads and writes talk to
    # the cluster through the same in-cluster identity (Art. V). No handler
    # branches on which backend is live.
    if settings.operation_backend == "argo":
        runtime.backend = ArgoOperationBackend(
            platform_factory=runtime.platform_client,
            settings=settings,
        )
    return runtime
