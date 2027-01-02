"""Tool catalog loading and schema validation (FR-S0-072)."""

from __future__ import annotations

import json
import string
from pathlib import Path

import jsonschema
from pydantic import BaseModel, ConfigDict, Field

CATALOG_SCHEMA_FILE = "tool-catalog.schema.json"

# Parses a prompt message template's ``{placeholders}`` (and rejects malformed
# braces) so the loader can prove every placeholder is a declared argument.
_FORMATTER = string.Formatter()

# Risk tiers whose capabilities always operate on production. The runtime pins
# such a capability's effective environment to ``prd`` (so its ``prd`` grant is
# enforced); a catalog that scopes one elsewhere is therefore inconsistent and is
# rejected at load time (FR-S3.5-012/020, Art. X).
PROD_TIERS = frozenset({"mutating_prod", "destructive"})


class CatalogError(Exception):
    """Raised when the catalog is missing, unreadable, or schema-invalid."""


class CatalogEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    kind: str
    title: str
    description: str
    risk_tier: str
    operation_kind: str
    requires_approval: bool = False
    idempotent: bool
    tenant_scoped: bool
    environment_scope: str = "none"
    required_scope: str | None = None
    mutates: list[str] = Field(default_factory=list)
    arg_schema: dict | None = None
    result_schema: dict | None = None
    # --- kind: prompt (guided flows, FR-S7-020 … FR-S7-023) ---
    # The existing governed tools the flow references, in order. A flow's effect
    # is reachable only through these tools (FR-S7-011/021).
    guides: list[str] = Field(default_factory=list)
    # The authored, deterministic message template rendered for the caller
    # (guidance only; no secrets — FR-S7-022).
    messages: list[dict] | None = None


class Catalog(BaseModel):
    model_config = ConfigDict(extra="forbid")

    catalog_version: str
    tools: list[CatalogEntry]

    def get(self, name: str) -> CatalogEntry | None:
        """A callable (resource/tool) entry by name.

        Prompts are addressed through the MCP **prompt** namespace, not by a tool
        call, so they are excluded here — even though a flat catalog may hold a
        prompt and a tool under the same name (FR-S7-010).
        """
        return next(
            (t for t in self.tools if t.name == name and t.kind != "prompt"), None
        )

    def get_prompt(self, name: str) -> CatalogEntry | None:
        """A catalogued guided flow (``kind: prompt``) by name."""
        return next((t for t in self.tools if t.name == name and t.kind == "prompt"), None)

    def prompts(self) -> list[CatalogEntry]:
        """The catalogued guided flows (``kind: prompt``), in catalog order."""
        return [t for t in self.tools if t.kind == "prompt"]


def validate_risk_tier(entry: CatalogEntry) -> None:
    """Reject a prod/destructive entry that contradicts its declared tier.

    A ``mutating_prod``/``destructive`` capability operates on production, so it
    must declare ``environment_scope: 'prd'``; the runtime pins its effective
    environment to ``prd`` regardless (FR-S3.5-012/020). An entry scoped
    elsewhere would be silently unenforced, so loading fails fast (Art. VII/X).
    """
    if entry.risk_tier in PROD_TIERS and entry.environment_scope != "prd":
        raise CatalogError(
            f"tool '{entry.name}' declares risk tier '{entry.risk_tier}' but "
            f"environment_scope '{entry.environment_scope}'; a prod-tier tool must "
            "be scoped to 'prd'"
        )


def validate_prompt(entry: CatalogEntry, tools: set[str]) -> None:
    """Reject a ``kind: prompt`` entry that could be a hidden operation.

    A prompt is **guidance, not an operation** (FR-S7-010): it acts nothing, so
    it is ``read_only`` (FR-S7-012), it references **only existing governed
    tools** (FR-S7-011/021) and it must carry its authored messages. Failing fast
    here keeps guidance from drifting from the real surface (Art. VII/X).
    """
    if entry.risk_tier != "read_only":
        raise CatalogError(
            f"prompt '{entry.name}' declares risk tier '{entry.risk_tier}'; a prompt "
            "is guidance and must be 'read_only' (it performs no operation)"
        )
    if not entry.guides:
        raise CatalogError(
            f"prompt '{entry.name}' declares no guided tools; a flow must reference "
            "the existing governed tools it guides (FR-S7-021)"
        )
    unknown = [name for name in entry.guides if name not in tools]
    if unknown:
        raise CatalogError(
            f"prompt '{entry.name}' guides unknown tool(s) {unknown}; a guided flow "
            "may reference only existing catalog tools (FR-S7-021)"
        )
    if not entry.messages:
        raise CatalogError(
            f"prompt '{entry.name}' declares no messages; a flow must carry its "
            "authored guidance (FR-S7-020)"
        )
    # Every placeholder in the authored content must be a declared argument, so a
    # template can never fail to render — or silently ignore an undeclared value
    # — at request time (FR-S7-022/032).
    placeholders: set[str] = set()
    for message in entry.messages:
        content = str(message.get("content", ""))
        try:
            for _, field_name, _, _ in _FORMATTER.parse(content):
                if field_name is not None:
                    placeholders.add(field_name)
        except ValueError as exc:
            raise CatalogError(
                f"prompt '{entry.name}' has a malformed message template: {exc}"
            ) from exc
    declared = set((entry.arg_schema or {}).get("properties", {}))
    undeclared = placeholders - declared
    if undeclared:
        raise CatalogError(
            f"prompt '{entry.name}' references undeclared argument(s) {sorted(undeclared)}; "
            "every placeholder must be a declared prompt argument (FR-S7-032)"
        )


def load_catalog(catalog_path: Path, schema_dir: Path) -> Catalog:
    """Load and validate the tool catalog.

    Invalid catalogs are rejected at startup (FR-S0-012) so a misconfiguration
    fails fast rather than silently exposing the wrong surface.
    """
    if not catalog_path.exists():
        raise CatalogError(f"tool catalog not found: {catalog_path}")
    schema_file = schema_dir / CATALOG_SCHEMA_FILE
    if not schema_file.exists():
        raise CatalogError(f"catalog schema not found: {schema_file}")

    try:
        document = json.loads(catalog_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise CatalogError(f"tool catalog is not valid JSON: {exc}") from exc

    schema = json.loads(schema_file.read_text(encoding="utf-8"))
    try:
        jsonschema.validate(instance=document, schema=schema)
    except jsonschema.ValidationError as exc:
        raise CatalogError(f"tool catalog does not satisfy the schema: {exc.message}") from exc

    try:
        catalog = Catalog.model_validate(document)
    except Exception as exc:  # pragma: no cover - schema validation should catch this first
        raise CatalogError(f"tool catalog could not be parsed: {exc}") from exc

    for entry in catalog.tools:
        validate_risk_tier(entry)
    # A guided flow (kind: prompt) may reference only the *real* tools, so the
    # valid set is everything that is not itself a prompt (FR-S7-011/021).
    tool_names = {t.name for t in catalog.tools if t.kind != "prompt"}
    for entry in catalog.prompts():
        validate_prompt(entry, tool_names)
    return catalog
