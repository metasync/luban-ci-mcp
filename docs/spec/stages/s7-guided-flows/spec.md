# Spec — S7 Guided flows (prompts)

- **Version:** 0.1.0
- **Stage:** S7
- **Status:** Verified
- **Constitution:** [../constitution.md](../../constitution.md)
- **Product spec:** [../product-spec.md](../../product-spec.md)
- **Predecessor:** [S6 spec](../s6-build-operations/spec.md) — Verified

## 1. Stage goal

Complete the **MCP surface model** the product spec names but never scheduled.
Product spec §7.3 defines three primitives — "**Resources** (read-only) … **Tools**
(mutating) … **Prompts** (guided flows): e.g. 'onboard a dbt code location',
'promote app to prod'." S0–S6 delivered resources and tools; **prompts are the one
named primitive still absent**.

Today the prompt surface is **absent** and deliberately deferred:

- The server registers **resources** (`whoami`, `platform_status`) and **tools**
  (the read + write + build surface) but **no prompt** — `grep` finds no
  `@server.prompt`, and no catalog entry carries `kind: prompt`.
- The [tool catalog schema](../../../../shared/contracts/schemas/tool-catalog.schema.json)
  already **reserves** `kind: prompt` (the `ToolKind` enum) — but no entry uses it,
  and a prompt has no curated **flow** today beyond the prose in `docs/guides/`.

S7 closes this with a deliberately **small** stage. A prompt is **guidance, not an
operation**: it returns instructions that point a client/agent at the **existing
governed tools** in the correct order (plan → apply, precondition → write). It
**performs nothing** — it submits no workflow, holds no credential, and opens no
bypass path (Art. I, III). The value is that an agent or human gets the **canonical
safe flow** for a top task from the same governed surface, versioned in the same
catalog, and advertised to the AIOps broker through the same descriptor.

S7 adds **no new capability**. It adds the surface primitive that **composes** the
existing capabilities, behind the **same** `Runtime.call()` pipeline contract and
the **same** tool catalog (Art. I).

## 2. In scope

- **The prompt surface**: the server advertises MCP **prompts** (list/get) so a
  client can list the guided flows and fetch one by name with bounded arguments.
- **A bounded set of guided flows**: the two product-spec §7.3 examples
  ("promote app to prod", "onboard a dbt code location") plus a small set that
  mirrors the existing `docs/guides/` (bootstrap platform, set up a Python app,
  rebuild an app) — each a step-by-step flow that references **only** the existing
  governed tools.
- **Catalog as the source of truth**: prompts are declared in the **tool catalog**
  (`kind: prompt`) with a title, description, bounded `arg_schema`, and the tools
  they guide — so adding/removing a flow is a **catalog change, not a code change**
  (Art. VII, X).
- **Governance inheritance**: a prompt request is surfaced through the one
  governed surface; any live read a flow performs goes through `Runtime.call()`
  (tenant-scoped, authorized, audited) and a prompt request itself is **audited +
  spanned** (Art. I, II, IX).
- **Contracts & configuration**: the reserved `kind: prompt` is defined in the
  versioned catalog schema (a prompt entry's flow/guided-tools) and contract-tested;
  the surface is `LUBAN_CI_MCP_*`-driven with safe defaults (enable/disable).
- **Registration descriptor**: the S5 descriptor reflects the prompt surface
  (count/digest) so the AIOps broker registers prompts as part of the same
  upstream (FR-S5-010/012).
- **Documentation**: the guided-flow surface (what a prompt is and isn't, the
  guided-tools relationship, the shipped flows).
- **Live acceptance**: listing + fetching a prompt from the deployed server, and
  proving a guided flow adds no privilege (its effect is reachable only through the
  referenced governed tools).

## 3. Out of scope

- **Prompts that act.** A prompt MUST NOT submit a workflow, mutate anything, or
  hold a credential; it returns **instructions only** (Art. I, III).
- **A second path to any effect.** A guided flow MUST NOT introduce a way to reach
  an effect other than the referenced governed tools; it adds no privilege and no
  bypass (Art. I).
- **Server-state personalization.** v1 prompts are **static, deterministic**
  templates with bounded caller arguments — they do not read live tenant/app state
  to pre-fill themselves (a possible future refinement; §8 decision 3).
- **Free-form/LLM-generated content.** A prompt's content is authored and versioned
  in the catalog — never generated at request time, and never carrying secrets
  (Art. VIII).
- **A prompt-driven scheduler / automation.** Prompts guide a caller's next calls;
  they do not chain, schedule, or auto-execute anything.
- **New tools or capabilities.** S7 composes the existing surface; it adds no verb.
- **Changing the MCP transports.** Prompts are served by the existing server over
  both transports (Art. I); the stdio bridge gains nothing (Art. V).

## 4. Requirements

### 4.1 Guidance, not operations (Art. I, III)

- **FR-S7-010** The server MUST expose MCP **prompts** as **guided flows** that
  return instructions/messages referencing the governed tools. A prompt MUST NOT
  itself perform a mutation, submit a workflow, hold a credential, or bypass
  `Runtime.call()` (Art. I, III).
- **FR-S7-011** A guided flow MUST reference the **existing governed tools** in the
  correct order (e.g. `render_plan` → the apply tool; a precondition/status read →
  the write) and MUST NOT introduce a second path to any effect (Art. I).
- **FR-S7-012** A guided flow's effect MUST be attainable only through its
  referenced tools, under their declared **risk tiers** and policy — the prompt
  adds **no** privilege and no shortcut (Art. II, X).

### 4.2 Surface & catalog (Art. VII)

- **FR-S7-020** Prompts MUST be declared in the **tool catalog** (`kind: prompt`) —
  the single source of truth — with a `title`, `description`, a **bounded**
  `arg_schema`, and the **tool(s) the flow guides**.
- **FR-S7-021** Each prompt MUST declare the **tools it guides** so the flow's
  impact is visible from the catalog alone, without reading code (Art. VII, X).
- **FR-S7-022** A prompt's returned content MUST be **deterministic** for its
  inputs and MUST NOT embed server secrets, credentials, or caller tokens.
- **FR-S7-023** The available prompts MUST be **catalog/configuration-driven**:
  adding or removing a guided flow is a catalog change, not a code change (Art. VII).

### 4.3 Governance, scoping & safety (Art. I, II, VIII, IX)

- **FR-S7-030** A prompt request MUST be served by the same server that backs the
  one pipeline; where a flow reads live state, that read MUST go through
  `Runtime.call()` — tenant-scoped, authorized and audited — so there is no
  ungoverned data path (Art. I, II).
- **FR-S7-031** A prompt request MUST emit **one audit event + one OpenTelemetry
  span** (principal, prompt name, arguments digest) so an agent's use of a guided
  flow is auditable, consistently with a tool call (Art. IX).
- **FR-S7-032** A prompt's arguments MUST be **bounded** and validated against its
  `arg_schema`; an argument that is out of range/over-long is rejected, and any
  substituted argument is treated as **data only** (never a free-form value that
  could reach a submission) (Art. VIII).

### 4.4 Contracts & configuration (Art. VII)

- **FR-S7-040** The prompt surface MUST be expressed in the **versioned catalog
  schema** (the reserved `kind: prompt`, extended with a prompt entry's flow and
  guided tools) and **contract-tested**; any prompt payload schema is versioned
  under [`shared/contracts/schemas/`](../../../../shared/contracts/schemas/).
- **FR-S7-041** Prompt availability and limits MUST be environment-driven under
  `LUBAN_CI_MCP_*` with safe defaults (e.g. enable/disable the surface); no flow is
  hardcoded outside the catalog (FR-S0-020).

### 4.5 Registration descriptor (Art. VII; ties S5)

- **FR-S7-050** The S5 **registration descriptor** MUST reflect the prompt surface
  (count and/or digest) so the AIOps broker registers prompts as part of the **same
  standard MCP upstream** (FR-S5-010/012) — no bespoke protocol.

### 4.6 Documentation

- **FR-S7-060** Document the guided-flow surface: what a prompt is and is **not**
  (guidance, not an operation), the governed-tools relationship, and the shipped
  flows.

## 5. Acceptance criteria

- **AC-S7-001** A client can **list** the prompts and **fetch** a prompt by name
  with its arguments; the content is **deterministic** and free of secrets.
- **AC-S7-002** A guided flow references **only** existing governed tools and
  **performs no mutation**; the referenced tools remain the **only** path to the
  flow's effect (no added privilege).
- **AC-S7-003** A prompt request is **audited + spanned**; any live read a flow
  performs is tenant-scoped and authorized through the one pipeline.
- **AC-S7-004** Prompts are declared in the **versioned catalog** (source of truth)
  and contract-tested; the registration descriptor reflects them.
- **AC-S7-005** Adding/removing a guided flow is a **catalog/config change with no
  code change** — proven by a test that adds a flow via the catalog alone.
- **AC-S7-006** A prompt's arguments are **bounded** and validated; an invalid/
  over-long argument is rejected, and no argument can reach a submission unescaped.

## 6. Constitution compliance

| Article | How S7 honors it | Requirements |
|---|---|---|
| I — One governed surface | A prompt is **guidance** that points at the governed tools; it adds no bypass and no second path; any live read rides `Runtime.call()` | FR-S7-010/011/030, AC-S7-002/003 |
| II — Platform is authz source of truth | A flow's effect runs under the referenced tools' platform-authoritative authorization; the prompt adds no privilege | FR-S7-012/030, AC-S7-002 |
| III — Trigger and observe only | Prompts submit nothing and hold no credential; they compose existing trigger/observe tools | FR-S7-010, AC-S7-002 |
| IV — Asynchronous by nature | Unchanged: a guided flow's writes still return an `Operation` via the referenced tools; the prompt never runs work synchronously | FR-S7-011, AC-S7-002 |
| V — Least privilege | Prompts hold no credential and run no code; the stdio bridge gains nothing | FR-S7-010, AC-S7-002 |
| VI — Multi-cluster ready | A guided flow targets the same cluster dimension through its referenced tools; the prompt introduces no cross-cluster path | FR-S7-011 |
| VII — Versioned contracts | Prompts are catalog entries (`kind: prompt`) with a versioned schema, contract-tested; the descriptor reflects them | FR-S7-020/040/050, AC-S7-004 |
| VIII — Safe by default | Prompt content is authored/versioned; arguments are bounded/validated; content carries no secrets | FR-S7-022/032, AC-S7-001/006 |
| IX — Auditable | One audit event + span per prompt request; a live read is audited too | FR-S7-031/030, AC-S7-003 |
| X — Risk-tiered, policy-driven | Prompts declare the tools (and tiers) they guide; the prompt itself is read-only guidance; policy stays the authority | FR-S7-012/021, AC-S7-002 |

## 7. Assumptions & dependencies

- The **MCP Python SDK** supports server prompts — verified: `MCPServer.prompt` /
  `list_prompts` / `get_prompt` exist in the pinned `mcp` version.
- The **catalog schema** already reserves `kind: prompt` (the `ToolKind` enum); S7
  extends it (a prompt entry's flow/guided tools) — a versioned contract change
  (Art. VII).
- The S5 **registration descriptor** (`descriptor.py`) is the seam the broker
  registers from; S7 adds the prompt surface to it.
- The single `Runtime.call()` pipeline, the catalog loader, the audit/span
  pipeline, and both transports exist and are unchanged in shape.
- The referenced tools exist and are Verified: `render_plan`, `promote`,
  `bootstrap_platform`, `platform_status`, `setup_project`, `setup_python_app`,
  `setup_dagster_dbt_code_location`, `register_location`, `list_builds`,
  `get_build_logs`, `rebuild_app`, …

## 8. Resolved decisions

1. **A prompt is guidance, not an operation.** It returns instructions that point
   at the governed tools; a prompt's declared `risk_tier` is `read_only` (it acts
   nothing), and it **declares the tools it guides** so the flow's impact is
   visible. The referenced tools keep their own tiers and remain the only path to
   effect (FR-S7-010/012/021). *Considered and rejected:* tiering a prompt by its
   flow's max tier — that would gate *reading guidance* behind a prod grant the
   caller may not hold, without any effect to justify it (Art. X concerns
   *operations*).
2. **Prompts are catalog entries.** The catalog is the single source of truth;
   `kind: prompt` (already reserved) gains a flow definition, and adding a flow is
   a catalog change (FR-S7-020/023, AC-S7-005).
3. **v1 prompts are static and deterministic.** A flow is an authored template with
   bounded caller arguments; it does not read live tenant/app state to pre-fill
   itself. This keeps the surface simple, auditable, and free of a new governed
   read path in v1; personalization is a future refinement (FR-S7-022, §11 Q2).
4. **A prompt request is audited + spanned.** Even though a prompt performs no
   operation, its use is recorded (principal, prompt, arguments digest) so an
   agent's use of a guided flow is traceable alongside its tool calls (FR-S7-031,
   §11 Q3).
5. **Prompts are advertised through the descriptor.** The S5 descriptor is extended
   to reflect the prompt surface, so the AIOps broker registers prompts as part of
   the same upstream — no second integration (FR-S7-050).
6. **The shipped v1 flows are a small, reviewable set** mirroring the product-spec
   §7.3 examples and the existing guides: `promote_app_to_prod`,
   `onboard_dbt_code_location`, `bootstrap_platform`, `setup_python_app`,
   `rebuild_app` (§11 Q1).

## 9. Relationship to the product spec & stage numbering

This stage delivers product spec **§7.3** ("**Prompts** (guided flows)") — the last
of the three tool-surface primitives the product spec names — completing the v1
surface begun in S0 and closed for verbs in S6. It adds the **S7 row** to product
spec §10 and turns the §7.3 prompt examples into real, catalogued, governed flows.

## 10. Constitution impact

**None required.** S7 is deliberately shaped to avoid an amendment: a prompt is
guidance on the existing surface (Art. I), adds no privilege (Art. II), submits
nothing (Art. III), returns no operation of its own (Art. IV), holds no credential
(Art. V), carries no new cluster path (Art. VI), expresses the reserved
`kind: prompt` as a versioned catalog entry (Art. VII), authors bounded content
with no free-form value reaching a submission (Art. VIII), audits every request
(Art. IX), and keeps policy the authority while declaring guided tools (Art. X).
The catalog-schema extension is a **contract version change** (Art. VII), not a
constitution change.

## 11. Open questions (resolved at review)

1. **Which guided flows ship in v1?** Recommended: the two §7.3 examples plus a
   small set mirroring the guides —
   `promote_app_to_prod`, `onboard_dbt_code_location`, `bootstrap_platform`,
   `setup_python_app`, `rebuild_app` (§8 decision 6).
2. **Static vs. personalized prompts?** Resolved: **static + deterministic** in v1;
   server-state personalization is a future refinement (FR-S7-022, §8 decision 3).
3. **Are prompts audited?** Resolved: **yes** — one audit event + span per request,
   for consistency with the tool surface (FR-S7-031, §8 decision 4).
4. **What risk tier does a prompt carry?** Resolved: `read_only` (it acts
   nothing); it **declares** the tools it guides, whose tiers apply when called
   (FR-S7-012/021, §8 decision 1).
5. **How are prompts surfaced to the broker?** Resolved: through the existing
   **registration descriptor**, extended to reflect the prompt surface
   (FR-S7-050, §8 decision 5).
