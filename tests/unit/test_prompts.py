"""Guided flows: the prompt primitive (FR-S7-010 … FR-S7-032 / T-S7-010…032).

A prompt is **guidance, not an operation**: it renders authored instructions and
performs nothing. These tests prove the rendering is deterministic and data-only,
arguments are bounded, and a prompt request rides the one governed surface
(audit + span) without reaching any submit path.
"""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

import luban_ci_mcp
from luban_ci_mcp.catalog import CatalogEntry, load_catalog
from luban_ci_mcp.contracts import IdentityContext
from luban_ci_mcp.prompts import (
    PromptArgumentError,
    PromptNotFound,
    bound_arguments,
    build_prompt,
    prompt_arguments,
    render_messages,
)

CATALOG_PATH = Path(luban_ci_mcp.__file__).parent / "tool_catalog.json"


def _entry(**overrides) -> CatalogEntry:
    base = {
        "name": "flow",
        "kind": "prompt",
        "title": "Flow",
        "description": "A guided flow",
        "risk_tier": "read_only",
        "operation_kind": "inline",
        "idempotent": True,
        "tenant_scoped": True,
        "guides": ["whoami"],
        "arg_schema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["project"],
            "properties": {
                "project": {"type": "string", "minLength": 1, "description": "the project"},
                "app_name": {"type": "string"},
            },
        },
        "messages": [{"role": "user", "content": "Set up {app_name} in {project}"}],
    }
    base.update(overrides)
    return CatalogEntry(**base)


def _identity() -> IdentityContext:
    return IdentityContext(subject="dev", kind="service", tenant_grants=["demo"])


def _events(stream: io.StringIO) -> list[dict]:
    return [json.loads(line) for line in stream.getvalue().splitlines() if line]


def test_prompt_arguments_are_derived_from_the_arg_schema() -> None:
    args = prompt_arguments(_entry())
    assert [a.name for a in args] == ["project", "app_name"]
    assert args[0].required is True
    assert args[1].required is False
    assert args[0].description == "the project"


def test_render_messages_is_deterministic_and_data_only() -> None:
    entry = _entry()
    args = bound_arguments(entry, {"project": "demo", "app_name": "api"})
    first = render_messages(entry, args)
    assert first == render_messages(entry, args)  # deterministic (FR-S7-022)
    assert first[0]["role"] == "user"
    assert "api" in first[0]["content"] and "demo" in first[0]["content"]


def test_missing_optional_argument_renders_empty_not_an_error() -> None:
    rendered = render_messages(_entry(), {"project": "demo"})
    assert rendered[0]["content"] == "Set up  in demo"


@pytest.mark.parametrize(
    "arguments",
    [
        {"project": ""},  # below minLength
        {"project": "demo", "extra": "x"},  # additionalProperties: false
        {},  # missing required
    ],
)
def test_out_of_bounds_argument_is_rejected(arguments: dict) -> None:
    """FR-S7-032 / AC-S7-006: a bad argument is rejected, never rendered."""
    with pytest.raises(PromptArgumentError, match="invalid arguments"):
        bound_arguments(_entry(), arguments)


async def test_render_prompt_is_audited_and_spanned(
    make_runtime, tracer_and_exporter
) -> None:
    """FR-S7-031 / AC-S7-003: one audit event + one span, consistent with a tool call."""
    tracer, exporter = tracer_and_exporter
    stream = io.StringIO()
    runtime = make_runtime(stream=stream, tracer=tracer)

    messages = await runtime.render_prompt(
        "promote_app_to_prod", _identity(), {"project": "demo", "app_name": "api"}
    )

    assert messages and messages[0]["role"] == "user"
    events = _events(stream)
    spans = exporter.get_finished_spans()
    assert len(events) == 1
    assert len(spans) == 1
    assert events[0]["tool"] == "promote_app_to_prod"
    assert events[0]["result_status"] == "succeeded"
    assert events[0]["decision"]["outcome"] == "allow"
    assert events[0]["arguments_digest"]  # arguments are digested, not stored raw
    assert spans[0].name == "mcp/prompt/promote_app_to_prod"
    assert events[0]["trace_id"] == format(spans[0].get_span_context().trace_id, "032x")


async def test_render_prompt_renders_no_secret_material(make_runtime) -> None:
    """FR-S7-022 / AC-S7-001: rendered content is authored guidance only."""
    runtime = make_runtime()
    messages = await runtime.render_prompt(
        "promote_app_to_prod", _identity(), {"project": "demo", "app_name": "api"}
    )
    joined = " ".join(message["content"] for message in messages)
    assert "token" not in joined.lower()
    assert "secret" not in joined.lower()
    assert "password" not in joined.lower()


async def test_render_prompt_rejects_an_invalid_argument(make_runtime) -> None:
    with pytest.raises(PromptArgumentError):
        await make_runtime().render_prompt("promote_app_to_prod", _identity(), {})


async def test_render_prompt_unknown_flow_raises(make_runtime) -> None:
    with pytest.raises(PromptNotFound):
        await make_runtime().render_prompt("nope", _identity(), {})


async def test_render_prompt_cannot_reach_a_submit_path(make_runtime) -> None:
    """AC-S7-002: rendering a flow submits nothing — no submit path is reached."""

    class _ForbiddingBackend:
        async def submit(self, *args, **kwargs):  # pragma: no cover - must not run
            raise AssertionError("a guided flow must not submit an operation")

    runtime = make_runtime(backend=_ForbiddingBackend())
    messages = await runtime.render_prompt(
        "setup_python_app", _identity(), {"project": "demo", "app_name": "api"}
    )
    assert messages


def test_a_flow_added_via_the_catalog_alone_is_served(
    schema_dir: Path, tmp_path: Path, make_runtime
) -> None:
    """AC-S7-005: adding a guided flow is a catalog change, not a code change."""
    document = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    document["tools"].append(
        {
            "name": "custom_flow",
            "kind": "prompt",
            "title": "Custom flow",
            "description": "A guided flow added without any code change",
            "risk_tier": "read_only",
            "operation_kind": "inline",
            "idempotent": True,
            "tenant_scoped": True,
            "guides": ["platform_status"],
            "arg_schema": {"type": "object", "additionalProperties": False, "properties": {}},
            "messages": [{"role": "user", "content": "Just guidance, no effect."}],
        }
    )
    path = tmp_path / "tool_catalog.json"
    path.write_text(json.dumps(document), encoding="utf-8")

    entry = load_catalog(path, schema_dir).get_prompt("custom_flow")
    assert entry is not None
    # The registration path (server.add_prompt(build_prompt(...))) serves it.
    prompt = build_prompt(entry, make_runtime(), _identity)
    assert prompt.name == "custom_flow"
    assert prompt.arguments == []
