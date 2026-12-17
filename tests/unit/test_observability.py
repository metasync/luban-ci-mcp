"""Audit emission and argument digests (FR-S0-060)."""

from __future__ import annotations

import io
import json

from luban_ci_mcp.contracts import AuditEvent, Decision, Principal, utcnow
from luban_ci_mcp.observability import AuditEmitter, arguments_digest


def _event(event_id: str = "evt-1") -> AuditEvent:
    return AuditEvent(
        event_id=event_id,
        timestamp=utcnow(),
        principal=Principal(subject="user-1", kind="human"),
        tool="whoami",
        risk_tier="read_only",
        decision=Decision(outcome="allow", provider="allow-all"),
        result_status="succeeded",
    )


def test_arguments_digest_is_order_independent_and_bounded() -> None:
    digest = arguments_digest({"a": 1, "b": [2, 3]})
    assert digest == arguments_digest({"b": [2, 3], "a": 1})
    assert len(digest) == 32
    assert arguments_digest({"a": 2}) != digest


def test_arguments_digest_handles_none() -> None:
    assert arguments_digest(None) == arguments_digest({})


def test_emitter_writes_one_json_line_per_event() -> None:
    stream = io.StringIO()
    emitter = AuditEmitter("stderr", stream=stream)
    emitter.emit(_event("evt-1"))
    emitter.emit(_event("evt-2"))

    lines = [line for line in stream.getvalue().splitlines() if line]
    assert len(lines) == 2
    payloads = [json.loads(line) for line in lines]
    assert [payload["event_id"] for payload in payloads] == ["evt-1", "evt-2"]


def test_emitter_none_sink_is_silent() -> None:
    stream = io.StringIO()
    emitter = AuditEmitter("none", stream=stream)
    assert emitter.enabled is False
    emitter.emit(_event())
    assert stream.getvalue() == ""
