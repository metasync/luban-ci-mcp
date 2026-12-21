"""Platform readiness resolution and the project-write precondition (S3).

``platform_status`` answers "is the platform infra bootstrapped?" from a
server-side signal, so a caller can self-order *before* a project-scoped write
fails deep inside a Git clone step (FR-S3-010/011). The signal is resolved in
priority order:

1. a platform-maintained **status marker** ConfigMap (authoritative), or
2. a **workflow-history** heuristic (has a ``bootstrap_platform`` workflow ever
   reached ``Succeeded``?).

The result is never silently "true": an inconclusive state resolves to
``bootstrapped: false`` and reports ``source``/``confidence`` (FR-S3-011).

The same resolver backs the fail-fast ``require_platform_ready`` precondition
that project-scoped writes consult before submitting (FR-S3-030) — turning the
opaque downstream failure into a structured, machine-readable error that names
the remedy.
"""

from __future__ import annotations

from contextvars import ContextVar
from datetime import datetime
from typing import TYPE_CHECKING, Any

from .contracts import IdentityContext, PlatformStatus
from .operations import TOOL_LABEL
from .platform import PlatformError, TargetNotFound

if TYPE_CHECKING:  # pragma: no cover
    from .capabilities import Runtime

# The bootstrap capability and the structured error its absence produces.
BOOTSTRAP_TOOL = "bootstrap_platform"
PLATFORM_NOT_BOOTSTRAPPED = "platform_not_bootstrapped"

# A per-invocation advisory surfaced on the audit event when a write proceeds
# under reduced confidence (FR-S3-031). Context-scoped so concurrent calls never
# share state.
_ADVISORY: ContextVar[str | None] = ContextVar("luban_ci_mcp_advisory", default=None)


def set_advisory(message: str) -> None:
    _ADVISORY.set(message)


def current_advisory() -> str | None:
    return _ADVISORY.get()


def clear_advisory() -> None:
    _ADVISORY.set(None)


class PlatformNotBootstrapped(PlatformError):
    """The platform infra is not bootstrapped; a project write cannot proceed.

    Carries a machine-readable code and a remedy (``bootstrap_platform``) so the
    caller can self-order instead of dying inside a downstream Git step
    (FR-S3-030).
    """

    code = PLATFORM_NOT_BOOTSTRAPPED


def _parse_timestamp(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _read_marker(runtime: "Runtime") -> dict[str, Any] | None:
    """Read the platform status marker ConfigMap, or ``None`` when absent."""
    client = runtime.platform_client()
    namespace = runtime.settings.platform_luban_config_namespace
    try:
        config_map = client.get_configmap(namespace, runtime.settings.platform_status_configmap)
    except TargetNotFound:
        return None
    data = config_map.get("data") or {}
    return data if isinstance(data, dict) else None


def _workflow_history_succeeded(runtime: "Runtime") -> bool:
    """Whether any ``bootstrap_platform`` workflow has reached ``Succeeded``."""
    client = runtime.platform_client()
    namespace = runtime.settings.workflow_submit_namespace
    selector = f"{TOOL_LABEL}={BOOTSTRAP_TOOL}"
    for workflow in client.list_workflows(namespace, label_selector=selector):
        if str((workflow.get("status") or {}).get("phase")) == "Succeeded":
            return True
    return False


def resolve_platform_status(runtime: "Runtime") -> PlatformStatus:
    """Resolve platform readiness from the marker, falling back to history."""
    marker = _read_marker(runtime)
    if marker:
        return PlatformStatus(
            bootstrapped=True,
            git_organization=marker.get("git_organization"),
            infra_ci_repo=marker.get("infra_ci_repo"),
            infra_cd_repo=marker.get("infra_cd_repo"),
            bootstrapped_at=_parse_timestamp(marker.get("bootstrapped_at")),
            source="marker",
            confidence="authoritative",
        )
    return PlatformStatus(
        bootstrapped=_workflow_history_succeeded(runtime),
        source="workflow_history",
        confidence="heuristic",
    )


async def platform_status(
    runtime: "Runtime", identity: IdentityContext, arguments: dict[str, Any]
) -> dict[str, Any]:
    """FR-S3-010/012: report platform readiness (read-only, in-process)."""
    status = resolve_platform_status(runtime)
    return status.model_dump(mode="json", exclude_none=True)


def require_platform_ready(runtime: "Runtime", tool: str) -> None:
    """Fail-fast precondition for project-scoped writes (FR-S3-030/031).

    Only a conclusive ``bootstrapped: false`` blocks; when the signal cannot be
    read the call proceeds with an advisory so an outage never over-blocks a
    legitimate setup (FR-S3-031).
    """
    try:
        status = resolve_platform_status(runtime)
    except PlatformError:
        set_advisory("platform readiness could not be determined; proceeding without it")
        return
    if not status.bootstrapped:
        raise PlatformNotBootstrapped(
            f"'{tool}' requires a bootstrapped platform, but readiness resolved to "
            f"not-bootstrapped (source={status.source}, confidence={status.confidence}); "
            f"run '{BOOTSTRAP_TOOL}' first"
        )
    if status.confidence == "heuristic":
        set_advisory(
            "platform readiness is heuristic (no authoritative marker); proceeding without it"
        )


__all__ = [
    "BOOTSTRAP_TOOL",
    "PLATFORM_NOT_BOOTSTRAPPED",
    "PlatformNotBootstrapped",
    "clear_advisory",
    "current_advisory",
    "platform_status",
    "require_platform_ready",
    "resolve_platform_status",
    "set_advisory",
]
