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
from .identity import (
    WRITE_TIERS,
    AuthorizationError,
    authorize,
    effective_target,
    principal_key,
    set_caller_identity,
    tier_denial,
)
from .observability import AuditEmitter, arguments_digest, init_tracing
from .operations import (
    ArgoOperationBackend,
    MockOperationBackend,
    OperationBackend,
    OperationNotFound,
)
from .platform import (
    KubernetesPlatformFactory,
    PlatformClient,
    PlatformClientFactory,
    PlatformError,
    current_resolved_cluster,
    set_resolved_cluster,
)
from .policies import AllowAllPolicy, LocalConfigPolicy, PolicyDecisionProvider
from .ratelimit import RateLimiter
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
        limiter: RateLimiter | None = None,
        platform_factory: PlatformClientFactory | None = None,
    ) -> None:
        self.settings = settings
        self.catalog = catalog
        self.backend = backend
        self.policy = policy
        self.audit = audit
        self.tracer = tracer
        self.limiter = limiter or RateLimiter(
            window_seconds=settings.rate_limit_window_seconds,
            max_requests=settings.rate_limit_max_writes,
        )
        self._platform_factory = platform_factory

    def _factory(self) -> PlatformClientFactory:
        if self._platform_factory is None:
            self._platform_factory = KubernetesPlatformFactory(
                luban_config_namespace=self.settings.platform_luban_config_namespace,
                luban_config_name=self.settings.platform_luban_config_name,
                registry_key=self.settings.cluster_registry_key,
                default_auth=self.settings.cluster_default_auth,
            )
        return self._platform_factory

    def platform_client(self, cluster: str | None = None) -> PlatformClient:
        """The read client for ``cluster`` (or the server's own cluster).

        A cluster that is not registered is unavailable — there is no default
        substitution (FR-S4-010). The client is resolved lazily so local runs and
        tests that never read do not require a cluster.
        """
        return self._factory().client_for(cluster)

    def cluster_registry(self) -> dict[str, Any]:
        """The registered clusters, read from configuration (FR-S4-010)."""
        return self._factory().registry()

    async def call(
        self,
        name: str,
        identity: IdentityContext,
        arguments: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        arguments = arguments or {}
        clear_advisory()  # a per-invocation advisory never leaks across calls
        set_resolved_cluster(None)  # likewise the resolved cluster (FR-S4-050)
        # Present *this* caller to whatever cluster the call resolves to: a
        # per-cluster client forwards the token / impersonates the subject, never
        # a shared broad credential (FR-S4-030/031, Art. V).
        set_caller_identity(identity)
        entry = self.catalog.get(name)
        if entry is None:
            raise CapabilityNotFound(name)

        # The declared risk tier decides the effective environment: a prod-tier
        # capability always targets `prd`, so its `prd` grant is enforced before
        # any handler runs (FR-S3.5-012/020/021, Art. I, Art. X).
        target = effective_target(entry, _extract_target(arguments))
        verdict = self.policy.decide(identity=identity, tool=entry, target=target)
        decision = Decision(
            outcome=verdict.outcome,
            provider=verdict.provider,
            reason=verdict.reason,
            matched_rule=verdict.matched_rule,
        )

        with self.tracer.start_as_current_span(f"mcp/{name}") as span:
            span.set_attribute("mcp.tool", name)
            span.set_attribute("mcp.risk_tier", entry.risk_tier)
            if target is not None and target.project:
                span.set_attribute("mcp.project", target.project)
            if target is not None and target.cluster:
                span.set_attribute("mcp.cluster", target.cluster)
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

            # Enforce the declared risk tier in the one pipeline (FR-S3.5-020/021,
            # Art. I): a `destructive` capability is fail-closed — it proceeds only
            # under an *explicit* policy allow (a decision naming the matched rule),
            # never a blanket default. `mutating_prod`/`destructive` also require the
            # `prd` grant, enforced via `effective_target` + `authorize` below.
            tier_reason = tier_denial(
                entry,
                explicitly_allowed=(
                    verdict.outcome == "allow" and verdict.matched_rule is not None
                ),
            )
            if tier_reason is not None:
                return self._deny(
                    identity, entry, target, decision, trace_id, arguments, reason=tier_reason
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

            # Per-principal, per-tool rate limiting on writes, before submit
            # (FR-S3.5-040/041, Art. I/VIII). Read-only calls and `dry_run` (which
            # submits nothing) are not throttled.
            if entry.risk_tier in WRITE_TIERS and not arguments.get("dry_run"):
                limit = self.limiter.check(principal=principal_key(identity), tool=name)
                if not limit.allowed:
                    span.set_attribute("mcp.denied", True)
                    return self._deny(
                        identity,
                        entry,
                        target,
                        decision,
                        trace_id,
                        arguments,
                        reason=limit.reason,
                        result_status="rate_limited",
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
            resolved = current_resolved_cluster()
            if resolved is not None:
                span.set_attribute("mcp.cluster", resolved)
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
        result_status: str = "denied",
    ) -> dict[str, Any]:
        reason = reason or decision.reason or f"denied by policy '{decision.provider}'"
        self._audit(
            identity=identity,
            entry=entry,
            target=target,
            decision=decision,
            result_status=result_status,
            trace_id=trace_id,
            arguments=arguments,
            reason=reason,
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
        reason: str | None = None,
    ) -> None:
        # Carry the *resolved* cluster on the single audit event, even when the
        # caller supplied no cluster (FR-S4-050, Art. IX).
        cluster = current_resolved_cluster()
        if cluster is not None and (target is None or target.cluster is None):
            target = Target(
                project=target.project if target else None,
                environment=target.environment if target else None,
                cluster=cluster,
            )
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
            reason=reason,
            arguments_digest=arguments_digest(arguments),
            advisory=current_advisory(),
            trace_id=trace_id,
        )
        self.audit.emit(event)


def _extract_target(arguments: dict[str, Any]) -> Target | None:
    """The invocation's target, folding a top-level ``cluster`` argument in.

    Folding the ``cluster`` argument (reads pass it top-level) into the target
    lets the single pipeline run the coarse cluster-grant check before any handler
    runs, so an unauthorized cluster is denied uniformly (FR-S4-013/014).
    """
    raw = arguments.get("target")
    target = Target.model_validate(raw) if isinstance(raw, dict) else None
    cluster = arguments.get("cluster")
    if cluster is not None and (target is None or target.cluster is None):
        return Target(
            project=target.project if target else None,
            environment=target.environment if target else None,
            cluster=str(cluster),
        )
    return target


def _build_policy(settings: Settings) -> PolicyDecisionProvider:
    """Select the ``PolicyDecisionProvider`` by configuration (FR-S3.5-030/032).

    The provider is chosen server-side, mirroring the backend selection; no
    handler branches on it. ``local-config`` evaluates the committed declarative
    policy document (fail-closed by default); ``allow-all`` is the S0 stub, kept
    for local development only.
    """
    if settings.policy_provider == "local-config":
        return LocalConfigPolicy.from_file(settings.policy_path)
    return AllowAllPolicy()


def build_runtime(settings: Settings) -> Runtime:
    catalog = load_catalog(settings.catalog_path, settings.schema_dir)
    runtime = Runtime(
        settings=settings,
        catalog=catalog,
        backend=MockOperationBackend(),
        policy=_build_policy(settings),
        audit=AuditEmitter(settings.audit_sink),
        tracer=init_tracing(settings),
    )
    # Backend selection by configuration (FR-S2-015). The Argo-backed backend
    # resolves a per-cluster client through the runtime, so a submission and its
    # read-back talk to the cluster the operation was routed to, presenting the
    # caller's identity (FR-S4-020/021/030, Art. V). No handler branches on
    # which backend is live.
    if settings.operation_backend == "argo":
        runtime.backend = ArgoOperationBackend(
            client_for=runtime.platform_client,
            settings=settings,
        )
    return runtime
