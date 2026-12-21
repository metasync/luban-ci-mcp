"""Operation abstraction: the S0 mock backend and the S2 Argo-backed backend.

The ``OperationBackend`` interface is what the Argo-backed implementation
satisfies in S2, so S2 is a backend swap rather than a rewrite (FR-S2-010).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from .contracts import (
    Operation,
    OperationError,
    OperationLinks,
    OperationStep,
    Target,
    utcnow,
)
from .tenancy import slugify_dns_label

if TYPE_CHECKING:  # pragma: no cover
    from .config import Settings
    from .platform import PlatformClient

# Server-stamped workflow labels. The attribution/idempotency keys are
# configurable (Settings); the rest are internal bookkeeping so an operation can
# be reconstructed (tool, tenant scope) from the workflow alone (FR-S2-011/012).
TOOL_LABEL = "luban.io/tool"
PROJECT_LABEL = "luban.io/project"
ENVIRONMENT_LABEL = "luban.io/environment"
# The resolved cluster a submission was routed to, so an Operation is
# reconstructible from the workflow alone (FR-S4-040, §11 Q4).
CLUSTER_LABEL = "luban.io/cluster"


@dataclass(frozen=True)
class WorkflowSubmission:
    """The fully-resolved, server-side workflow to submit (FR-S2-030).

    Produced by ``writes.render_submission`` so the plan (`render_plan`/
    ``dry_run``) and the apply path can never diverge (FR-S2-032). It is what the
    backend needs to build a ``Workflow`` and is not itself a caller-supplied
    value — every field is resolved server-side.
    """

    tool: str
    template: str
    namespace: str
    parameters: dict[str, str] = field(default_factory=dict)
    labels: dict[str, str] = field(default_factory=dict)
    steps: tuple[str, ...] = ()
    cluster: str | None = None
    # Whether the referenced template is a ClusterWorkflowTemplate rather than a
    # namespaced WorkflowTemplate. Argo resolves a ref against the workflow's
    # namespace unless ``clusterScope`` is set, so a cluster-scoped template (the
    # promotion template) must declare it or the workflow fails immediately.
    cluster_scope: bool = False


class OperationNotFound(Exception):
    def __init__(self, operation_id: str) -> None:
        super().__init__(f"operation not found: {operation_id}")
        self.operation_id = operation_id


@runtime_checkable
class OperationBackend(Protocol):
    """Trigger + observe interface. Backed by the mock in S0, Argo in S2.

    ``submission`` carries the rendered workflow (template/parameters/labels); the
    mock ignores it and the Argo backend requires it. The four operations and the
    ``Runtime.call`` pipeline are unchanged (FR-S2-010).
    """

    async def submit(
        self,
        *,
        tool: str,
        target: Target | None,
        steps: list[str],
        submission: WorkflowSubmission | None = None,
    ) -> Operation: ...

    async def poll(self, operation_id: str) -> Operation: ...

    async def result(self, operation_id: str) -> Operation: ...

    async def cancel(self, operation_id: str) -> Operation: ...


class MockOperationBackend:
    """In-memory backend with deterministic, test-controllable phases.

    Operations start in ``submitted`` and can be advanced by tests via
    :meth:`advance`, including into the ``partial`` phase so partial-failure
    handling is exercised before any real workflow can produce it.
    """

    def __init__(self) -> None:
        self._operations: dict[str, Operation] = {}
        self._counter = 0

    async def submit(
        self,
        *,
        tool: str,
        target: Target | None,
        steps: list[str],
        submission: WorkflowSubmission | None = None,
    ) -> Operation:
        self._counter += 1
        operation_id = f"mock-{self._counter:06d}"
        now = utcnow()
        operation = Operation(
            operation_id=operation_id,
            tool=tool,
            phase="submitted",
            target=target,
            submitted_at=now,
            updated_at=now,
            steps=[OperationStep(name=name, phase="pending") for name in steps],
        )
        self._operations[operation_id] = operation
        return operation

    async def poll(self, operation_id: str) -> Operation:
        return self._require(operation_id)

    async def result(self, operation_id: str) -> Operation:
        return self._require(operation_id)

    async def cancel(self, operation_id: str) -> Operation:
        operation = self._require(operation_id)
        if operation.phase in ("succeeded", "failed", "partial", "cancelled"):
            return operation
        now = utcnow()
        operation.phase = "cancelled"
        operation.updated_at = now
        operation.finished_at = now
        return operation

    def advance(
        self,
        operation_id: str,
        phase: str,
        *,
        step_phase: str | None = None,
        error: OperationError | None = None,
        result: dict | None = None,
    ) -> Operation:
        """Test helper: move an operation (and optionally its steps) forward."""
        operation = self._require(operation_id)
        now = utcnow()
        operation.phase = phase  # type: ignore[assignment]
        operation.updated_at = now
        if phase in ("succeeded", "failed", "partial", "cancelled"):
            operation.finished_at = now
        if step_phase is not None:
            for step in operation.steps:
                step.phase = step_phase  # type: ignore[assignment]
                step.finished_at = now
        if error is not None:
            operation.error = error
        if result is not None:
            operation.result = result
        return operation

    def _require(self, operation_id: str) -> Operation:
        if operation_id not in self._operations:
            raise OperationNotFound(operation_id)
        return self._operations[operation_id]


# --- Argo-backed backend (FR-S2-010 … FR-S2-015) --------------------------

# Workflow node/phase -> Operation phase. Argo has no native "partial": a
# workflow that ended Failed with some nodes Succeeded is reported as ``partial``
# so consumers handle the mixed outcome explicitly (Art. VIII, FR-S2-011).
_NODE_PHASE = {
    "Pending": "pending",
    "Running": "running",
    "Succeeded": "succeeded",
    "Failed": "failed",
    "Error": "failed",
    "Skipped": "skipped",
    "Omitted": "skipped",
}


def _steps_from_status(status: dict) -> list[OperationStep]:
    """One ``OperationStep`` per workflow node, in a stable order (FR-S2-011)."""
    nodes = status.get("nodes") or {}
    steps: list[OperationStep] = []
    for node in sorted(nodes.values(), key=lambda n: str(n.get("id") or n.get("name") or "")):
        name = node.get("displayName") or node.get("name")
        if not name:
            continue
        steps.append(
            OperationStep(
                name=str(name),
                phase=_NODE_PHASE.get(str(node.get("phase")), "pending"),  # type: ignore[arg-type]
                started_at=node.get("startedAt"),
                finished_at=node.get("finishedAt"),
                message=node.get("message"),
            )
        )
    return steps


def _map_phase(status: dict) -> str:
    """Map an Argo workflow status onto ``Operation.phase`` (FR-S2-011)."""
    phase = str(status.get("phase") or "").lower()
    message = str(status.get("message") or "").lower()
    if phase in ("", "pending"):
        return "submitted"
    if phase == "running":
        return "running"
    if phase == "succeeded":
        return "succeeded"
    if phase in ("failed", "error"):
        if "terminate" in message or "cancel" in message:
            return "cancelled"
        node_phases = {str(node.get("phase")) for node in (status.get("nodes") or {}).values()}
        if "Succeeded" in node_phases and ({"Failed", "Error"} & node_phases):
            return "partial"
        return "failed"
    return "submitted"


class ArgoOperationBackend:
    """Argo-backed ``OperationBackend``: submit a ``Workflow`` and observe it.

    Submissions carry a ``workflowTemplateRef`` (the server never re-implements
    orchestration, Art. III) and are created server-side in the configured
    namespace on the **resolved cluster**'s API server (FR-S4-020). ``operation_id``
    is the workflow name; poll/result/cancel read it back from the cluster it was
    submitted to and map its phase onto the ``Operation`` contract
    (FR-S2-010/011/014, FR-S4-021).
    """

    def __init__(
        self,
        *,
        client_for: Callable[[str | None], "PlatformClient"],
        settings: "Settings",
        namespace: str | None = None,
    ) -> None:
        self._client_for = client_for
        self._settings = settings
        self._namespace = namespace or settings.workflow_submit_namespace
        # operation_id -> resolved cluster, so poll/result/cancel read back from
        # the cluster the operation was submitted to (FR-S4-021, AC-S4-006). The
        # workflow's cluster label is the durable correlation; this transient map
        # avoids resolving the registry on every read-back.
        self._operation_clusters: dict[str, str | None] = {}

    def _client(self, cluster: str | None) -> "PlatformClient":
        return self._client_for(cluster)

    async def submit(
        self,
        *,
        tool: str,
        target: Target | None,
        steps: list[str],
        submission: WorkflowSubmission | None = None,
    ) -> Operation:
        if submission is None:  # pragma: no cover - guarded by the write handlers
            raise ValueError("the Argo backend requires a rendered WorkflowSubmission")
        cluster = submission.cluster
        client = self._client(cluster)
        namespace = submission.namespace  # server-resolved (FR-S2-013)

        key = submission.labels.get(self._settings.idempotency_label)
        if key:
            # Scope by tool as well as key: reusing a key across tools must not
            # return a mismatched Operation (the workflow carries the tool label).
            selector = f"{self._settings.idempotency_label}={key},{TOOL_LABEL}={submission.tool}"
            existing = client.list_workflows(namespace, label_selector=selector)
            if existing:
                return self._record(
                    existing[0], namespace, tool=tool, target=target, cluster=cluster
                )

        manifest = self._manifest(submission)
        created = client.create_workflow(namespace, manifest)
        return self._record(created, namespace, tool=tool, target=target, cluster=cluster)

    async def poll(self, operation_id: str) -> Operation:
        cluster = self._operation_clusters.get(operation_id)
        workflow = self._client(cluster).get_workflow(self._namespace, operation_id)
        return self._operation(workflow, self._namespace, cluster=cluster)

    async def result(self, operation_id: str) -> Operation:
        return await self.poll(operation_id)

    async def cancel(self, operation_id: str) -> Operation:
        cluster = self._operation_clusters.get(operation_id)
        client = self._client(cluster)
        client.terminate_workflow(self._namespace, operation_id)
        operation = self._operation(
            client.get_workflow(self._namespace, operation_id), self._namespace, cluster=cluster
        )
        if operation.phase not in ("succeeded", "failed", "partial", "cancelled"):
            now = utcnow()
            operation.phase = "cancelled"
            operation.updated_at = now
            operation.finished_at = now
        return operation

    # -- helpers ---------------------------------------------------------

    def _record(
        self,
        workflow: dict,
        namespace: str,
        *,
        cluster: str | None,
        tool: str | None = None,
        target: Target | None = None,
    ) -> Operation:
        operation = self._operation(
            workflow, namespace, tool=tool, target=target, cluster=cluster
        )
        if operation.operation_id:
            self._operation_clusters[operation.operation_id] = cluster
        return operation

    def _manifest(self, submission: WorkflowSubmission) -> dict:
        template_ref: dict[str, Any] = {"name": submission.template}
        if submission.cluster_scope:
            # A ClusterWorkflowTemplate is only resolved when the ref is marked
            # cluster-scoped (Argo otherwise looks it up in the workflow's
            # namespace). The scope is server-declared, never caller-supplied.
            template_ref["clusterScope"] = True
        return {
            "apiVersion": "argoproj.io/v1alpha1",
            "kind": "Workflow",
            "metadata": {
                "generateName": f"{slugify_dns_label(submission.tool) or 'luban'}-",
                "namespace": submission.namespace,
                "labels": dict(submission.labels),
            },
            "spec": {
                "workflowTemplateRef": template_ref,
                "arguments": {
                    "parameters": [
                        {"name": name, "value": value}
                        for name, value in sorted(submission.parameters.items())
                    ]
                },
            },
        }

    def _operation(
        self,
        workflow: dict,
        namespace: str,
        *,
        tool: str | None = None,
        target: Target | None = None,
        cluster: str | None = None,
    ) -> Operation:
        metadata = workflow.get("metadata") or {}
        status = workflow.get("status") or {}
        labels = metadata.get("labels") or {}
        name = str(metadata.get("name") or "")
        resolved_target = target or self._target_from_labels(labels)
        if cluster is not None:
            # Always stamp the *resolved* cluster, never a caller-supplied value
            # (FR-S4-040).
            resolved_target = Target(
                project=resolved_target.project if resolved_target else None,
                environment=resolved_target.environment if resolved_target else None,
                cluster=cluster,
            )
        now = utcnow()
        return Operation(
            operation_id=name,
            tool=str(labels.get(TOOL_LABEL) or tool or ""),
            phase=_map_phase(status),  # type: ignore[arg-type]
            target=resolved_target,
            submitted_at=status.get("startedAt") or now,
            updated_at=now,
            finished_at=status.get("finishedAt"),
            steps=_steps_from_status(status),
            links=self._links(namespace, name),
        )

    def _target_from_labels(self, labels: dict) -> Target | None:
        project = labels.get(PROJECT_LABEL)
        environment = labels.get(ENVIRONMENT_LABEL)
        cluster = labels.get(CLUSTER_LABEL)
        if project is None and environment is None and cluster is None:
            return None
        return Target(project=project, environment=environment, cluster=cluster)  # type: ignore[arg-type]

    def _links(self, namespace: str, name: str) -> OperationLinks | None:
        base = self._settings.workflow_ui_base_url
        if not base or not name:
            return None
        root = f"{base.rstrip('/')}/workflows/{namespace}/{name}"
        return OperationLinks(workflow_url=root, logs_url=f"{root}?tab=logs")
