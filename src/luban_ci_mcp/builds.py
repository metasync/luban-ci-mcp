"""Build observability handlers (FR-S6-020 … FR-S6-023).

An application's CI **build stream** — its co-located workflow runs and their
logs — is resolved **server-side** from the app's ``ci-*`` namespaces and
narrowed to the caller's tenant scope (Art. I/VIII). A build is a CI workflow run
labeled with the app; the server reads it through the existing per-cluster read
client and never touches kpack (FR-S6-010, §8 decision 4).

Nothing here is caller-supplied beyond the ``app``/``build`` names: the CI
namespace and the cluster are resolved from the caller's tenant scope and the
cluster registry, so no free-form namespace, URL, or secret is accepted
(FR-S6-043, AC-S6-006).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from .contracts import BuildHistory, BuildLogs, BuildSummary, IdentityContext
from .platform import PlatformClient, TargetNotFound, TargetRejected
from .reads import _resolve_cluster
from .tenancy import TenantScope, slugify_dns_label

if TYPE_CHECKING:  # pragma: no cover
    from .capabilities import Runtime

# Machine-readable reasons surfaced on a failed build (FR-S6-021). ``superseded``
# marks a run the dispatcher stopped because a newer revision of the same app+ref
# stream arrived (the inherited supersede semantics, FR-S6-012).
FAILURE_BUILD_FAILED = "build_failed"
FAILURE_SUPERSEDED = "superseded"
_FAILED_PHASES = {"failed", "error"}
_SUPERSEDE_MARKERS = ("supersed", "terminate", "stopped", "stop", "cancel")


def _build_namespaces(runtime: "Runtime", scope: TenantScope) -> list[str]:
    """The caller's ``ci-*`` namespaces — resolved server-side, never caller-supplied.

    Only the tenant CI namespaces are searched: the caller's own ``ci-<project>``
    namespaces, derived from the tenant grants. There is no way to name another
    project's namespace, so a cross-tenant read cannot even be attempted
    (FR-S6-023, AC-S6-006).
    """
    prefix = runtime.settings.workflow_namespace_prefix
    return sorted(ns for ns in scope.allowed_namespaces() if ns.startswith(prefix))


def _app(arguments: dict[str, Any]) -> str:
    app = arguments.get("app")
    if not app:
        raise TargetRejected("an 'app' is required")
    return str(app)


def _build(arguments: dict[str, Any]) -> str:
    build = arguments.get("build")
    if not build:
        raise TargetRejected("a 'build' is required")
    return str(build)


def _failure_reason(status: dict[str, Any]) -> str | None:
    """A machine-readable reason a build failed, or ``None`` (FR-S6-021)."""
    phase = str(status.get("phase") or "").lower()
    if phase not in _FAILED_PHASES:
        return None
    message = str(status.get("message") or "").lower()
    if any(marker in message for marker in _SUPERSEDE_MARKERS):
        return FAILURE_SUPERSEDED
    return FAILURE_BUILD_FAILED


def _build_summary(
    workflow: dict[str, Any], namespace: str, app: str, runtime: "Runtime"
) -> BuildSummary:
    metadata = workflow.get("metadata") or {}
    status = workflow.get("status") or {}
    labels = metadata.get("labels") or {}
    settings = runtime.settings
    return BuildSummary(
        name=str(metadata.get("name") or ""),
        namespace=namespace,
        app=str(labels.get(settings.build_app_label) or app),
        phase=str(status.get("phase") or "Unknown"),
        revision=labels.get(settings.build_revision_label),
        run_ref=labels.get(settings.build_supersede_key_label),
        started_at=status.get("startedAt"),
        finished_at=status.get("finishedAt"),
        failure_reason=_failure_reason(status),
        labels=labels,
    )


def _find_build(
    client: PlatformClient,
    namespaces: list[str],
    build: str,
    app: str,
    runtime: "Runtime",
) -> tuple[dict[str, Any], str]:
    """Locate a build in the caller's namespaces, requiring the app to match.

    A build found in another app's stream is refused, so a guessed name cannot
    read a sibling app's build (FR-S6-023).
    """
    app_label = runtime.settings.build_app_label
    for namespace in namespaces:
        try:
            workflow = client.get_workflow(namespace, build)
        except TargetNotFound:
            continue
        labels = (workflow.get("metadata") or {}).get("labels") or {}
        if str(labels.get(app_label) or app) != app:
            continue
        return workflow, namespace
    raise TargetNotFound(f"build '{build}' was not found in the caller's scope")


def resolve_build_revision(
    runtime: "Runtime",
    identity: IdentityContext,
    app: str,
    build: str,
    cluster: str,
) -> str:
    """The git revision a prior build ran at, resolved server-side (FR-S6-031).

    Used by the trigger to express **retry** as a rebuild at the prior build's
    pinned revision — the caller supplies the build, never a free-form revision.
    """
    scope = TenantScope.from_identity(identity)
    namespaces = _build_namespaces(runtime, scope)
    client = runtime.platform_client(cluster)
    workflow, _ = _find_build(client, namespaces, build, app, runtime)
    labels = (workflow.get("metadata") or {}).get("labels") or {}
    revision = labels.get(runtime.settings.build_revision_label)
    if not revision:
        raise TargetRejected(f"build '{build}' has no recorded revision to retry")
    return str(revision)


def _stream_key(runtime: "Runtime", app: str, git_ref: str) -> str | None:
    """The dispatcher's ``app+ref`` stream key (its supersede label), or ``None``.

    Mirrors the dispatcher's own slug rule (``slugify(<app>-<git_ref>)`` truncated
    to a DNS label) so the server reads the exact stream the CI pipeline labels.
    A tag ref carries no supersede stream (the dispatcher skips it), so it maps to
    ``None``.
    """
    if git_ref.startswith("refs/tags/"):
        return None
    key = slugify_dns_label(f"{app}-{git_ref}")[:63].strip("-")
    return key or None


def resolve_stream_revision(
    runtime: "Runtime",
    identity: IdentityContext,
    app: str,
    git_ref: str,
    cluster: str,
) -> str:
    """The revision an app's current stream is at, resolved server-side (FR-S6-043).

    Used by a plain ``rebuild_app``: rebuilding is re-running the app's **latest
    build revision** for its ``app+ref`` stream, so the ``git_ref → revision``
    mapping is resolved from the platform's own CI build stream — the server holds
    no git credential and queries no external host (Art. III/V). When the stream
    has no build yet there is nothing to rebuild, and a machine-readable refusal is
    raised instead of submitting a build the dispatcher would reject.
    """
    settings = runtime.settings
    scope = TenantScope.from_identity(identity)
    namespaces = _build_namespaces(runtime, scope)
    selector = f"{settings.build_app_label}={app}"
    stream_key = _stream_key(runtime, app, git_ref)
    if stream_key:
        selector = f"{selector},{settings.build_supersede_key_label}={stream_key}"

    client = runtime.platform_client(cluster)
    best_order = ""
    best_workflow: dict[str, Any] | None = None
    for namespace in namespaces:
        for workflow in client.list_workflows(namespace, label_selector=selector):
            status = workflow.get("status") or {}
            metadata = workflow.get("metadata") or {}
            order = str(status.get("startedAt") or metadata.get("creationTimestamp") or "")
            if best_workflow is None or order > best_order:
                best_order, best_workflow = order, workflow
    if best_workflow is None:
        raise TargetRejected(
            f"no build is registered for app '{app}' at '{git_ref}'; "
            "let the repository webhook build it first"
        )
    labels = (best_workflow.get("metadata") or {}).get("labels") or {}
    revision = labels.get(settings.build_revision_label)
    if not revision:
        raise TargetRejected(f"the latest build of app '{app}' has no recorded revision to rebuild")
    return str(revision)


def _cap_lines(text: str, limit: int) -> str:
    """Enforce the server-side line cap on a log payload (FR-S6-022)."""
    lines = text.splitlines()
    if len(lines) <= limit:
        return text
    return "\n".join(lines[-limit:])


async def list_builds(runtime: "Runtime", identity: IdentityContext, arguments: dict) -> dict:
    """FR-S6-020/023: an app's builds within the caller's tenant scope."""
    cluster = _resolve_cluster(runtime, identity, arguments)
    namespaces = _build_namespaces(runtime, TenantScope.from_identity(identity))
    app = _app(arguments)
    selector = f"{runtime.settings.build_app_label}={app}"

    client = runtime.platform_client(cluster)
    items: list[BuildSummary] = []
    for namespace in namespaces:
        for workflow in client.list_workflows(namespace, label_selector=selector):
            items.append(_build_summary(workflow, namespace, app, runtime))

    limit = arguments.get("limit")
    if isinstance(limit, int) and limit > 0:
        items = items[:limit]

    history = BuildHistory(app=app, namespaces=namespaces, items=items)
    return history.model_dump(mode="json", exclude_none=True)


async def get_build(runtime: "Runtime", identity: IdentityContext, arguments: dict) -> dict:
    """FR-S6-020/021: a single build's status + machine-readable failure reason."""
    cluster = _resolve_cluster(runtime, identity, arguments)
    namespaces = _build_namespaces(runtime, TenantScope.from_identity(identity))
    app = _app(arguments)
    build = _build(arguments)

    client = runtime.platform_client(cluster)
    workflow, namespace = _find_build(client, namespaces, build, app, runtime)
    return _build_summary(workflow, namespace, app, runtime).model_dump(
        mode="json", exclude_none=True
    )


async def get_build_logs(runtime: "Runtime", identity: IdentityContext, arguments: dict) -> dict:
    """FR-S6-022: a build's logs, bounded to a server-capped tail."""
    cluster = _resolve_cluster(runtime, identity, arguments)
    namespaces = _build_namespaces(runtime, TenantScope.from_identity(identity))
    app = _app(arguments)
    build = _build(arguments)

    settings = runtime.settings
    requested = arguments.get("tail_lines")
    tail = settings.build_log_default_lines
    if isinstance(requested, int) and requested > 0:
        tail = min(requested, settings.build_log_max_lines)

    client = runtime.platform_client(cluster)
    _, namespace = _find_build(client, namespaces, build, app, runtime)
    logs = client.get_workflow_logs(namespace, build, tail_lines=tail)
    payload = BuildLogs(
        app=app, namespace=namespace, build=build, tail_lines=tail, logs=_cap_lines(logs, tail)
    )
    return payload.model_dump(mode="json", exclude_none=True)


BUILD_READ_HANDLERS: dict[str, Any] = {
    "list_builds": list_builds,
    "get_build": get_build,
    "get_build_logs": get_build_logs,
}

__all__ = ["BUILD_READ_HANDLERS", "resolve_build_revision", "resolve_stream_revision"]
