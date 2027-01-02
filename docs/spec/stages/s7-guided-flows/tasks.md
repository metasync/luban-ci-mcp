# Tasks — S7 Guided flows (prompts)

- **Stage:** S7
- **Spec:** [S7 spec](spec.md)
- **Plan:** [S7 plan](plan.md)
- **Status:** Verified

Every task references the requirement(s) it satisfies. A task is done only when its "Done when" condition holds.

Status markers: ⬜ todo · 🚧 doing · ✅ done (see [Status tracking](../../../README.md#status-tracking)).

## Progress

| Milestone | Done | Total |
|---|---|---|
| M1 — Prompt surface & catalog | 3 | 3 |
| M2 — Shipped guided flows | 3 | 3 |
| M3 — Governance, scoping & safety | 3 | 3 |
| M4 — Contracts & configuration | 2 | 2 |
| M5 — Registration descriptor | 1 | 1 |
| M6 — Acceptance | 5 | 5 |
| M7 — Documentation | 2 | 2 |
| **Overall** | **19** | **19** |

The stage is **Verified** — all tasks are done and every acceptance criterion was
verified end to end against the deployed `0.5.0` server on `orbstack` `snd`
(M6). M1–M5 and M7 are implementation milestones; **M6** is the live acceptance.

## M1 — Prompt surface & catalog

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S7-010 | ✅ | Define the prompt entry shape (`kind: prompt`: guided tools + messages) in the catalog schema/loader; a catalog with a prompt validates. | FR-S7-020/040 | A `kind: prompt` entry loads and validates. |
| T-S7-011 | ✅ | Register the prompts on the server (`list_prompts`/`get_prompt`) from the catalog, with bounded arguments. | FR-S7-020 | `list_prompts`/`get_prompt` serve the catalogued flows. |
| T-S7-012 | ✅ | Render a prompt deterministically from its entry; content carries no secrets. | FR-S7-022 | Rendering is deterministic and secret-free. |

## M2 — Shipped guided flows

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S7-020 | ✅ | Author the v1 flows as catalog entries (the §7.3 examples + guides): `promote_app_to_prod`, `onboard_dbt_code_location`, `bootstrap_platform`, `setup_python_app`, `rebuild_app`. | FR-S7-020/023 | The flows are catalog entries only, no code. |
| T-S7-021 | ✅ | Make each flow reference **only** existing governed tools, in order (plan → apply; precondition → write). | FR-S7-011/021 | Every `guides` entry is a real catalog tool. |
| T-S7-022 | ✅ | Prove the surface is catalog-driven: adding a flow via the catalog alone makes it appear and be served. | FR-S7-023 | A catalog-only addition is served (AC-S7-005). |

## M3 — Governance, scoping & safety

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S7-030 | ✅ | Route a prompt request through the governed surface: emit **one audit event + span** (principal, prompt, arguments digest). | FR-S7-031 | A prompt request is audited + spanned. |
| T-S7-031 | ✅ | Keep a prompt **guidance-only**: it performs no mutation and reaches no submit path; any live read rides `Runtime.call()`. | FR-S7-010/011/030 | No mutation is reachable from a prompt. |
| T-S7-032 | ✅ | Validate prompt arguments against `arg_schema`; reject out-of-range/over-long values; treat substituted values as data only. | FR-S7-032 | An invalid argument is rejected (AC-S7-006). |

## M4 — Contracts & configuration

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S7-040 | ✅ | Extend the versioned catalog schema for prompt entries and add a **contract test**; the reserved `kind: prompt` is populated. | FR-S7-040 | The schema validates prompt entries; contract tests pass. |
| T-S7-041 | ✅ | Add `LUBAN_CI_MCP_*` settings (enable/limit the prompt surface) with safe defaults; nothing hardcoded outside the catalog. | FR-S7-041 | Settings gate the surface; no flow is hardcoded. |

## M5 — Registration descriptor

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S7-050 | ✅ | Reflect the prompt surface (count/digest) in the S5 registration descriptor; register with the same upstream. | FR-S7-050 | The descriptor advertises the prompt surface. |

## M6 — Acceptance

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S7-060 | ✅ | A client can list the prompts and fetch one by name; the content is deterministic and secret-free. | AC-S7-001 | Verified live. |
| T-S7-061 | ✅ | A guided flow references only existing governed tools and performs no mutation; the referenced tools remain the only path to effect. | AC-S7-002 | Verified live. |
| T-S7-062 | ✅ | A prompt request is audited + spanned; any live read is tenant-scoped and authorized via the one pipeline. | AC-S7-003 | Verified live. |
| T-S7-063 | ✅ | Prompts are versioned/contract-tested and the descriptor reflects them. | AC-S7-004 | Verified. |
| T-S7-064 | ✅ | Adding a flow is a catalog/config change with no code change; arguments are bounded/validated. | AC-S7-005/006 | Verified. |

## M7 — Documentation

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S7-070 | ✅ | Reference: the guided-flow surface (what a prompt is/is not, the governed-tools relationship, the shipped flows). | FR-S7-060 | Documented under `docs/reference/`. |
| T-S7-071 | ✅ | Update `CHANGELOG.md`, the `README.md` status line, and the product spec §10 stage table. | FR-S7-060 | CHANGELOG + README + product spec reflect S7. |
