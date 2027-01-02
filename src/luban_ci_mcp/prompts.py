"""Guided flows: the MCP **prompt** primitive (FR-S7-010 … FR-S7-032).

A prompt is **guidance, not an operation**: it renders authored instructions that
point a client/agent at the **existing governed tools**, in the correct order. It
performs nothing — no submission, no mutation, no credential — so its effect is
reachable only through the referenced tools, under their own tiers and policy
(Art. I, III).

Prompts are declared in the **tool catalog** (``kind: prompt``); this module turns
a catalog entry into an SDK ``Prompt`` and renders its messages from bounded
arguments. Adding or removing a flow is therefore a catalog change, not a code
change (FR-S7-020/023). The rendering itself is governed by ``Runtime.render_prompt``
(one audit event + span); this module stays pure so it is trivially testable.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any

import jsonschema
from mcp.server.mcpserver.prompts.base import Prompt, PromptArgument

from .catalog import CatalogEntry
from .contracts import IdentityContext

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .capabilities import Runtime


class PromptNotFound(KeyError):
    """Raised when a requested prompt is not a catalogued guided flow."""


class PromptArgumentError(ValueError):
    """Raised when a prompt's arguments violate its bounded ``arg_schema``."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def prompt_arguments(entry: CatalogEntry) -> list[PromptArgument]:
    """The bounded arguments a flow advertises (derived from its ``arg_schema``)."""
    schema = entry.arg_schema or {}
    required = set(schema.get("required", []))
    return [
        PromptArgument(
            name=name,
            description=prop.get("description"),
            required=name in required,
        )
        for name, prop in schema.get("properties", {}).items()
    ]


def bound_arguments(entry: CatalogEntry, arguments: dict[str, Any] | None) -> dict[str, Any]:
    """Validate the caller's arguments against the flow's bounded ``arg_schema``.

    An out-of-range, over-long, or unknown argument is rejected rather than
    rendered (FR-S7-032, AC-S7-006). The validated values are **data only** — they
    are substituted into authored guidance and never reach a submission.
    """
    arguments = arguments or {}
    schema = entry.arg_schema or {"type": "object", "additionalProperties": False}
    try:
        jsonschema.validate(instance=arguments, schema=schema)
    except jsonschema.ValidationError as exc:
        raise PromptArgumentError(
            f"invalid arguments for prompt '{entry.name}': {exc.message}"
        ) from exc
    return arguments


def _defaults(arguments: dict[str, Any]) -> dict[str, str]:
    """Arguments as strings, with a missing optional placeholder rendering empty."""
    return {key: str(value) for key, value in arguments.items()}


class _SafeMapping(dict):  # type: ignore[type-arg]
    def __missing__(self, key: str) -> str:  # pragma: no cover - only on drift
        return ""


def render_messages(entry: CatalogEntry, arguments: dict[str, Any]) -> list[dict[str, str]]:
    """Render a flow's authored messages, deterministically, from its arguments.

    The content is authored and versioned in the catalog — never generated — and
    carries no secret material (FR-S7-022). Placeholders are filled from the
    bounded arguments and treated as data only.
    """
    values = _SafeMapping(_defaults(arguments))
    rendered: list[dict[str, str]] = []
    for message in entry.messages or []:
        rendered.append(
            {
                "role": str(message["role"]),
                "content": str(message["content"]).format_map(values),
            }
        )
    return rendered


def build_prompt(
    entry: CatalogEntry,
    runtime: "Runtime",
    resolve_identity: Callable[[], IdentityContext],
) -> Prompt:
    """Build the SDK ``Prompt`` for a catalogued flow.

    The render function routes every request through ``Runtime.render_prompt`` so
    the prompt surface inherits the one governed pipeline (audit + span, bounded
    arguments) rather than being a side channel (FR-S7-030/031, Art. I/IX).
    """

    async def _render(**kwargs: Any) -> list[dict[str, str]]:
        return await runtime.render_prompt(entry.name, resolve_identity(), kwargs)

    return Prompt(
        name=entry.name,
        title=entry.title,
        description=entry.description,
        arguments=prompt_arguments(entry),
        fn=_render,
    )
