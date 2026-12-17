"""Operation abstraction and the S0 mock backend (FR-S0-050 … FR-S0-052).

The ``OperationBackend`` interface is what the real Argo-backed implementation
will satisfy in S2, so S2 is a backend swap rather than a rewrite.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from .contracts import (
    Operation,
    OperationError,
    OperationStep,
    Target,
    utcnow,
)


class OperationNotFound(Exception):
    def __init__(self, operation_id: str) -> None:
        super().__init__(f"operation not found: {operation_id}")
        self.operation_id = operation_id


@runtime_checkable
class OperationBackend(Protocol):
    """Trigger + observe interface. Backed by the mock in S0, Argo in S2."""

    async def submit(self, *, tool: str, target: Target | None, steps: list[str]) -> Operation: ...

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

    async def submit(self, *, tool: str, target: Target | None, steps: list[str]) -> Operation:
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
