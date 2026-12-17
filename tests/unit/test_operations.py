"""Operation lifecycle and the mock backend (FR-S0-050 … FR-S0-052)."""

from __future__ import annotations

import pytest

from luban_ci_mcp.contracts import OperationError, Target
from luban_ci_mcp.operations import MockOperationBackend, OperationBackend, OperationNotFound


def test_mock_backend_satisfies_the_protocol() -> None:
    assert isinstance(MockOperationBackend(), OperationBackend)


async def test_submit_starts_submitted_with_pending_steps() -> None:
    backend = MockOperationBackend()
    operation = await backend.submit(tool="promote_app", target=None, steps=["prepare", "apply"])
    assert operation.phase == "submitted"
    assert operation.operation_id == "mock-000001"
    assert [step.name for step in operation.steps] == ["prepare", "apply"]
    assert all(step.phase == "pending" for step in operation.steps)


async def test_operations_get_distinct_ids() -> None:
    backend = MockOperationBackend()
    first = await backend.submit(tool="a", target=None, steps=[])
    second = await backend.submit(tool="b", target=None, steps=[])
    assert first.operation_id != second.operation_id


async def test_advance_walks_phases_including_partial() -> None:
    backend = MockOperationBackend()
    operation = await backend.submit(
        tool="provision_app",
        target=Target(project="demo", environment="snd", cluster="snd"),
        steps=["prepare", "apply", "verify"],
    )

    backend.advance(operation.operation_id, "running", step_phase="running")
    running = await backend.poll(operation.operation_id)
    assert running.phase == "running"
    assert running.finished_at is None

    backend.advance(
        operation.operation_id,
        "partial",
        step_phase="succeeded",
        error=OperationError(code="verify-failed", message="1 of 3 steps failed"),
        result={"created": 2},
    )
    partial = await backend.poll(operation.operation_id)
    assert partial.phase == "partial"
    assert partial.error is not None
    assert partial.result == {"created": 2}
    assert partial.finished_at is not None


async def test_cancel_is_terminal_and_idempotent() -> None:
    backend = MockOperationBackend()
    operation = await backend.submit(tool="a", target=None, steps=["x"])
    cancelled = await backend.cancel(operation.operation_id)
    assert cancelled.phase == "cancelled"
    assert cancelled.finished_at is not None
    assert (await backend.cancel(operation.operation_id)).phase == "cancelled"


async def test_cancel_does_not_reopen_finished_operation() -> None:
    backend = MockOperationBackend()
    operation = await backend.submit(tool="a", target=None, steps=["x"])
    backend.advance(operation.operation_id, "succeeded")
    assert (await backend.cancel(operation.operation_id)).phase == "succeeded"


async def test_result_and_poll_return_the_same_operation() -> None:
    backend = MockOperationBackend()
    operation = await backend.submit(tool="a", target=None, steps=["x"])
    assert (await backend.result(operation.operation_id)).operation_id == operation.operation_id


async def test_unknown_operation_raises() -> None:
    backend = MockOperationBackend()
    with pytest.raises(OperationNotFound):
        await backend.poll("missing")
    with pytest.raises(OperationNotFound):
        backend.advance("missing", "running")
