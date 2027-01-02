# Plan — S7 Guided flows (prompts)

- **Version:** 0.1.0
- **Stage:** S7
- **Spec:** [spec.md](spec.md)
- **Status:** Verified

## 1. Approach

S0–S6 delivered two of the three primitives the product spec's tool-surface model
names (product spec §7.3): **resources** and **tools**. The third — **prompts
(guided flows)** — was never scheduled. S7 completes the surface by exposing
**guidance that composes the existing governed tools**, without adding any
capability:

- §7.3 already commits the shape: "**Prompts** (guided flows): e.g. 'onboard a dbt
  code location', 'promote app to prod'";
- the [tool catalog schema](../../../../shared/contracts/schemas/tool-catalog.schema.json)
  already **reserves** `kind: prompt` — no entry uses it;
- the MCP SDK the server pins **already supports** prompts
  (`MCPServer.prompt` / `list_prompts` / `get_prompt`).

A prompt is **guidance, not an operation**. It returns instructions that point a
client/agent at the governed tools in the right order and carries **no** effect of
its own. So S7 adds the surface primitive that **composes** capabilities, behind
the **same** `Runtime.call()` pipeline and the **same** tool catalog (Art. I).

The work splits into three concerns:

1. **Surface.** Advertise MCP prompts (list/get) from the catalog, with bounded
   arguments and deterministic content.
2. **Compose.** Ship a small, catalogued set of guided flows that reference only
   existing governed tools (plan → apply; precondition read → write).
3. **Govern faithfully.** A prompt request is surfaced through the one governed
   surface — audited + spanned; any live read a flow makes rides `Runtime.call()`;
   the flow adds no privilege and no bypass (Art. I, II, IX).

## 2. Technology choices

| Concern | Choice | Rationale |
|---|---|---|
| Language / build | Python 3.12, `uv`, `hatchling` | Continuity with S0–S6. |
| Prompt serving | The MCP SDK's `MCPServer.prompt` (list/get) | The standard MCP primitive; no bespoke protocol (§7.3). |
| Prompt definition | **Catalog entries** (`kind: prompt`) | Single source of truth; flows are data, not code (FR-S7-020/023). |
| Prompt content | **Authored, deterministic** templates + bounded args | No request-time generation; no secrets (FR-S7-022, Art. VIII). |
| Governance | The existing `Runtime.call()` pipeline | One governed surface; prompts add no path (FR-S7-030/031, Art. I). |
| Prompt tier | `read_only`; **declare** guided tools | A prompt acts nothing; the flow's impact is visible from the catalog (FR-S7-012/021). |
| Registration | The S5 `descriptor.py` seam | The broker registers prompts with the same upstream (FR-S7-050). |
| Config | `LUBAN_CI_MCP_*` (enable/limit) | Environment-driven with safe defaults (FR-S7-041). |
| Testing | Unit tests over the catalog + a contract test + a live acceptance | Deterministic; one real `orbstack` `snd` proof. |

## 3. Design

### 3.1 Prompts are guidance, not operations (Art. I, III)

```text
  client ──list_prompts/ get_prompt──▶ [ server ] ──▶ instructions (messages)
                                                  │       │
                                                  │       └─ reference ONLY the existing tools:
                                                  │          render_plan ─▶ promote
                                                  │          platform_status ─▶ bootstrap_platform
                                                  │          list_builds ─▶ rebuild_app
                                                  ▼
                                   the caller then invokes those tools,
                                   each governed by its own tier + policy
```

A prompt returns **instructions**; it never submits, mutates, or holds a
credential (FR-S7-010). Its effect is reachable **only** through the referenced
tools, under their own tiers and policy — the flow adds no privilege and no second
path to any effect (FR-S7-011/012, AC-S7-002).

### 3.2 Catalog-driven flows (Art. VII)

```text
  tool_catalog.json           load_catalog()            server.prompt(...)
  ├─ tools:     [ … ]   ─▶  Catalog(prompts=[…])  ─▶  one generic handler per prompt
  └─ kind:"prompt"          validates + risk-check      renders messages from the entry
      name/title/desc
      arg_schema (bounded)
      guides: [tool, …]
      messages / template
```

Prompts live in the **same catalog** as tools, as `kind: prompt` entries carrying a
`title`, `description`, a bounded `arg_schema`, the tools they `guides`, and their
authored `messages`/`template`. `load_catalog` validates them against the extended
(versioned) catalog schema; the server registers one prompt per entry and renders
the messages from the entry. **Adding a flow is a catalog change, not a code
change** (FR-S7-020/023, AC-S7-005). The catalog entry shape is:

```jsonc
{
  "name": "promote_app_to_prod",
  "kind": "prompt",
  "title": "Promote an app to production",
  "description": "Guided snd→prd promotion: plan, then apply under a prd grant.",
  "risk_tier": "read_only",
  "operation_kind": "inline",
  "idempotent": true,
  "tenant_scoped": true,
  "guides": ["render_plan", "promote"],
  "arg_schema": { "type": "object", "properties": { "project": {"type":"string"},
                    "app_name": {"type":"string"} }, "required": ["project","app_name"] },
  "messages": [ { "role": "user", "content": "…{app_name}…{project}…" } ]
}
```

### 3.3 Governance, scoping & safety (Art. I, II, VIII, IX)

A prompt request is served by the same server that backs the one pipeline. To keep
the surface governed rather than a side channel:

- **Audited + spanned.** A prompt request emits one audit event + one span
  (principal, prompt name, arguments digest), consistently with a tool call
  (FR-S7-031, AC-S7-003). This is a **thin, read-only** path through the runtime —
  no submit, no rate limit (a prompt performs no operation).
- **Bounded arguments.** Arguments are validated against the entry's `arg_schema`;
  an out-of-range/over-long argument is rejected, and any substituted value is
  treated as **data only** — never a free-form value that reaches a submission
  (FR-S7-032, AC-S7-006).
- **No secrets.** Rendered content carries no credential/token; it is deterministic
  for its inputs (FR-S7-022, AC-S7-001).
- **Live reads ride the pipeline.** If a future flow reads live state to pre-fill
  itself, that read goes through `Runtime.call()` (tenant-scoped, authorized,
  audited). v1 flows are static, so this path is exercised only if a flow opts in
  (§8 decision 3, FR-S7-030).

### 3.4 Registration descriptor (Art. VII; ties S5)

The S5 descriptor (`descriptor.py`) is extended to reflect the prompt surface — the
prompt count and/or digest derived from the catalog — so the AIOps broker registers
prompts as part of the **same standard MCP upstream** (FR-S7-050). Because prompts
are catalog entries, the existing `catalog.digest` already covers their content;
S7 surfaces the prompt count explicitly for clarity.

## 4. Testing strategy

- **Surface tests** — `list_prompts` returns the catalogued flows; `get_prompt`
  renders deterministic messages for given arguments; content contains no secrets.
- **Composition test** — every prompt's `guides` reference **existing catalog
  tools**; a prompt performs no mutation (no submit path is reachable from it).
- **Catalog-driven test** — adding a flow **only** in the catalog makes it appear
  (and its handler serve it) with no code change (AC-S7-005).
- **Governance test** — a prompt request is audited + spanned with the principal,
  prompt name and arguments digest; a denial (policy) carries a reason.
- **Argument tests** — a bounded/valid argument renders; an out-of-range/over-long
  argument is rejected; a substituted value cannot reach a submission (AC-S7-006).
- **Contract test** — the extended catalog schema validates prompt entries
  (`kind: prompt` with flow/guided tools); the reserved kind is now populated.
- **Descriptor test** — the registration descriptor reflects the prompt surface.
- **Live acceptance** — against the `orbstack` `snd` environment: list the prompts,
  fetch one (e.g. `promote_app_to_prod`), and confirm its guidance points only at
  governed tools that the caller then invokes under the normal pipeline.

## 5. Rollout

1. Extend the **catalog schema** with the prompt entry shape (`kind: prompt`:
   guided tools + messages/template) and bump the catalog/contract version
   (Art. VII).
2. Add the prompt **catalog entries** (the shipped v1 flows) to `tool_catalog.json`.
3. Add the **prompt handler** (a generic renderer) and register the prompts on the
   server (`server.prompt(...)`), serving list/get from the catalog.
4. Route a prompt request through the **thin governed path** (audit + span;
   bounded-argument validation) — no submit, no bypass (Art. I).
5. Extend the **registration descriptor** to reflect the prompt surface (FR-S7-050).
6. Add `LUBAN_CI_MCP_*` settings (enable/limit) with safe defaults (FR-S7-041).
7. Run the **live acceptance** against `orbstack` `snd` (list + fetch a flow).
8. Write the docs; flip S7 tasks and stage status (Proposed → In progress →
   Implemented → Verified) per the [status convention](../../../README.md#status-tracking).

## 6. Risks & mitigations

| Risk | Mitigation |
|---|---|
| A prompt becomes a hidden operation / bypass path | A prompt returns instructions only; the composition test asserts it references tools and reaches no submit path (FR-S7-010/011, AC-S7-002). |
| A guided flow drifts from the real tools (stale guidance) | `guides` are validated against the catalog at load; the composition test fails on a reference to a non-existent tool (FR-S7-021). |
| Prompt content leaks a secret/token | Content is authored and deterministic; a test asserts no secret material is rendered (FR-S7-022, AC-S7-001). |
| A prompt argument injects into a later submission | Arguments are bounded/validated and treated as data only; no free-form value reaches a submission (FR-S7-032, AC-S7-006). |
| Flows are hardcoded, not extensible | Flows are catalog entries; a test adds one via the catalog alone (FR-S7-023, AC-S7-005). |
| The prompt surface becomes an unaudited side channel | A prompt request is audited + spanned; any live read rides `Runtime.call()` (FR-S7-030/031, AC-S7-003). |
| The broker misses the prompt surface | The descriptor reflects the prompt count/digest; registered with the same upstream (FR-S7-050). |
