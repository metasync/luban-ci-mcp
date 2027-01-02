# Guided flows reference

The S7 prompt surface: **guided flows** that return instructions pointing a
client/agent at the **existing governed tools** in the canonical safe order
(plan → apply; precondition read → write). A prompt is **guidance, not an
operation** — it submits nothing, holds no credential, and opens no bypass.
Every effect is reachable **only** through the referenced tools, each governed by
its own risk tier, policy and rate-limit through the same `Runtime.call()`
pipeline as every other capability (Art. I, III). The authoritative source is
[`src/luban_ci_mcp/tool_catalog.json`](../../src/luban_ci_mcp/tool_catalog.json)
(the `kind: prompt` entries) and the schemas under
[`shared/contracts/schemas/`](../../shared/contracts/schemas/).

## What a prompt is — and is not

| It is | It is not |
|---|---|
| Guidance: authored, deterministic instructions | An operation: it performs no mutation |
| A **composer** of the existing governed tools | A new capability or a second path to any effect |
| A catalog entry (`kind: prompt`) — the source of truth | Code: adding/removing a flow is a catalog change |
| Served by the same server over both transports | A credential holder, a submitter, or a scheduler |
| Audited + spanned, like a tool call | A request-time generator of free-form content |

A prompt declares `risk_tier: read_only` (it acts nothing) and **declares the
tools it guides** (`guides`), so its impact is visible from the catalog alone
(FR-S7-012/021). The referenced tools keep their own tiers and remain the only
path to effect — the prompt adds no privilege and no bypass (AC-S7-002).

## The shipped flows

Each flow is a `kind: prompt` catalog entry whose `messages` reference **only**
existing catalogued tools, in order:

| Flow | Guides (in order) | Arguments | Tier |
|---|---|---|---|
| `promote_app_to_prod` | `render_plan` → `promote` | `project`, `app_name` | `read_only` |
| `onboard_dbt_code_location` | `render_plan` → `setup_dagster_dbt_code_location` → `register_location` | `project`, `app_name` | `read_only` |
| `bootstrap_platform` | `platform_status` → `render_plan` → `bootstrap_platform` | `git_organization`, `git_provider` (optional) | `read_only` |
| `setup_python_app` | `render_plan` → `setup_python_app` | `project`, `app_name` | `read_only` |
| `rebuild_app` | `list_builds` → `rebuild_app` | `project`, `app` | `read_only` |

- `promote_app_to_prod` and `onboard_dbt_code_location` are the two product-spec
  §7.3 examples; the rest mirror the existing `docs/guides/`.
- `bootstrap_platform` is both a **prompt** (the guided flow) and a **tool** (the
  governed bring-up write) — the flow's step 3 references the tool of the same
  name. The catalog lookup is kind-aware, so the two never collide.
- A flow is an authored template with bounded caller arguments substituted as
  **data only**; the content is **deterministic** for its inputs and carries no
  secret/credential/token (FR-S7-022, AC-S7-001).

## How a prompt is served

Prompts are surfaced on the standard MCP surface (`list_prompts` / `get_prompt`)
from the **same** catalog the tools come from (FR-S7-020). A `get_prompt` request
is served through a **thin governed path**:

- **Bounded arguments.** Arguments are validated against the entry's `arg_schema`;
  an out-of-range/over-long or undeclared argument is rejected, and any
  substituted value is treated as data only (FR-S7-032, AC-S7-006).
- **One audit event + one span.** Each prompt request emits exactly one audit
  event and one span (`mcp/prompt/<name>`, principal, prompt name, arguments
  digest) — consistently with a tool call (FR-S7-031, AC-S7-003).
- **No operation.** No policy gate, approval, tier check or rate-limit is applied
  — there is no operation to gate; the flow performs nothing (Art. I, III).

Where a flow's effect is a write, the caller then invokes the referenced tool,
which **is** gated (policy → approve → tier → rate-limit → submit → audit)
through the one pipeline. A catalog-only addition makes a flow appear and be
served with **no code change** (FR-S7-023, AC-S7-005).

## Catalog entry shape

A guided flow is a `kind: prompt` entry in the same catalog as tools:

```jsonc
{
  "name": "promote_app_to_prod",
  "kind": "prompt",
  "title": "Promote an app to production",
  "description": "Guided snd-to-prd promotion: plan, then apply under a prd grant. …",
  "risk_tier": "read_only",
  "operation_kind": "inline",
  "idempotent": true,
  "guides": ["render_plan", "promote"],
  "arg_schema": { "type": "object", "properties": { "project": {"type":"string"},
                    "app_name": {"type":"string"} }, "required": ["project","app_name"] },
  "messages": [ { "role": "user", "content": "…{app_name}…{project}…" } ]
}
```

`load_catalog` validates each entry: `risk_tier` must be `read_only`, `guides`
must be non-empty and name **existing** catalog tools, `messages` must be
non-empty, and every `{placeholder}` in a message must be a declared argument.

## Registration descriptor

The S5 registration descriptor (`GET /descriptor`) reflects the prompt surface —
`prompts.count`, derived from the catalog — so the AIOps tool-gateway /
mcp-broker registers prompts as part of the **same** standard MCP upstream
(FR-S7-050). Because prompts are catalog entries, `catalog.digest` already pins
their content.

## Configuration keys

All settings are environment-driven with the `LUBAN_CI_MCP_` prefix; see
[`src/luban_ci_mcp/config.py`](../../src/luban_ci_mcp/config.py). No flow —
name, guide list, or message — is hardcoded outside the catalog (FR-S7-041).

| Setting (env var) | Default | Meaning |
|---|---|---|
| `prompts_enabled` | `true` | Whether the MCP prompt surface is advertised. Enabled by default (the flows are guidance only and add no capability); a deployment may switch it off. |

## Related

- [Risk tiers & limits](risk-tiers-and-limits.md) — tier/rate-limit enforcement on the guided tools.
- [Read capabilities reference](read-capabilities.md) — the S1 read surface.
- [Write capabilities reference](write-capabilities.md) — the S2 write surface.
- [Build operations reference](build-operations.md) — the S6 build surface.
- [Promote-to-prod guide](../guides/promote-to-prod.md) — the human-facing flow prose.
- [S7 spec](../spec/stages/s7-guided-flows/spec.md) — requirements and ACs.
