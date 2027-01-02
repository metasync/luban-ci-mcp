# Tasks — S6 Build operations

- **Stage:** S6
- **Spec:** [S6 spec](spec.md)
- **Plan:** [S6 plan](plan.md)
- **Status:** Verified

Every task references the requirement(s) it satisfies. A task is done only when its "Done when" condition holds.

Status markers: ⬜ todo · 🚧 doing · ✅ done (see [Status tracking](../../../README.md#status-tracking)).

## Progress

| Milestone | Done | Total |
|---|---|---|
| M1 — Build contract & intent surface | 3 | 3 |
| M2 — Build observability | 5 | 5 |
| M3 — Build trigger | 5 | 5 |
| M4 — Governance, scoping & safety | 4 | 4 |
| M5 — Contracts & configuration | 2 | 2 |
| M6 — Acceptance | 7 | 7 |
| M7 — Documentation | 2 | 2 |
| **Overall** | **28** | **28** |

The stage is **Verified** — all milestones are ✅. M1–M5 and M7 landed earlier;
**M6 live acceptance** was captured against the deployed `0.4.2` server on
`orbstack` `snd`, reading a platform-shaped build stream in `ci-dwt` and driving
`rebuild_app` end-to-end (the server re-emitted the real CI dispatcher, which
accepted the resolved revision and then failed downstream on its own tenant
namespace — out of the server's scope, Art. III).

## M1 — Build contract & intent surface

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S6-010 | ✅ | Define the versioned **build status/log** contract under `shared/contracts/schemas/` and add its contract test. | FR-S6-050 | The schema validates and is contract-tested. |
| T-S6-011 | ✅ | Add the build **catalog entries**: `list_builds`/`get_build`/`get_build_logs` (`read_only`, `k8s_read`) and `rebuild_app` (`mutating_snd`, `operation_kind: webhook`). | FR-S6-041, FR-S6-050 | The catalog validates; `webhook` is populated. |
| T-S6-012 | ✅ | Register the build handlers into the **single pipeline** (`READ_HANDLERS`/`WRITE_HANDLERS`); no separate path. | FR-S6-040 | Build tools dispatch through `Runtime.call()`. |

## M2 — Build observability

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S6-020 | ✅ | Resolve an app's CI build stream **server-side** from the registry (repo coordinates + CI namespace); the caller supplies only an `app`. | FR-S6-043 | No caller URL/namespace is accepted; resolution is server-side. |
| T-S6-021 | ✅ | Implement `list_builds` + `get_build`: an app's builds and a single build's status/steps. | FR-S6-020 | An app's builds and a build's status are returned. |
| T-S6-022 | ✅ | Surface the **machine-readable failure reason** on a failed build. | FR-S6-021 | A failed build carries a machine-readable reason. |
| T-S6-023 | ✅ | Implement `get_build_logs`, **bounded** (tail/window with a server-side cap). | FR-S6-022 | Logs are returned bounded; the cap is enforced. |
| T-S6-024 | ✅ | Enforce **tenant + cluster scope** on build reads; a cross-tenant read is denied. | FR-S6-023 | A cross-tenant build read is denied. |

## M3 — Build trigger

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S6-030 | ✅ | Render the **dispatcher submission** server-side (resolved repo coordinates/namespace/`git_ref→revision`; no free-form values). | FR-S6-011, FR-S6-043 | The submission carries only server-resolved parameters. |
| T-S6-031 | ✅ | Submit via `OperationBackend.submit` and return an asynchronous **`Operation`**. | FR-S6-030 | A build trigger returns an `Operation` handle. |
| T-S6-032 | ✅ | Implement the single intent: `rebuild_app(app, ref?)` and retry via `rebuild_app(app, build=…)`. | FR-S6-031 | Both rebuild and retry resolve to one bounded verb. |
| T-S6-033 | ✅ | Inherit the dispatcher's **supersede/dedup**; **never** submit kpack. | FR-S6-010, FR-S6-012 | An in-flight build at a different revision is superseded; no kpack object is ever submitted. |
| T-S6-034 | ✅ | Make the trigger **idempotent/deduplicated** — a repeat maps to the existing build. | FR-S6-032 | A repeated intent does not create a duplicate stream. |

## M4 — Governance, scoping & safety

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S6-040 | ✅ | Declare the risk tiers (reads `read_only`, trigger `mutating_snd`) and **rate-limit** the write. | FR-S6-041 | The write is throttled; reads are not. |
| T-S6-041 | ✅ | Keep **least privilege**: no kpack credential, no CI webhook secret; reads use the per-cluster client. | FR-S6-042 | No kpack/CI credential is held. |
| T-S6-042 | ✅ | Carry the **multi-cluster** dimension: the build stream is resolved on `target_cluster`. | FR-S6-044 | No cross-cluster credential is introduced. |
| T-S6-043 | ✅ | Emit exactly one **audit event + span** per invocation, with a reason on denial/rate-limit/outcome. | FR-S6-060 | Denials/rate-limits/outcomes carry a machine-readable reason. |

## M5 — Contracts & configuration

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S6-050 | ✅ | Add environment-driven settings (CI stream/namespace resolution, dispatcher entry point, log cap) with safe defaults; nothing hardcoded. | FR-S6-051 | Settings resolve the stream/entry point; no endpoint is hardcoded. |
| T-S6-051 | ✅ | Contract-test the build schema and the populated `webhook` kind; keep the `operation.schema.json` reuse and the `Operation` lifecycle unchanged. | FR-S6-050 | Contract tests pass; the Operation lifecycle is unchanged. |

## M6 — Acceptance

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S6-060 | ✅ | An app's builds are listable and a single build's status + failure reason are returned, server-resolved and tenant-scoped. | AC-S6-001 | Verified live. |
| T-S6-061 | ✅ | A failed build's logs are retrievable and bounded (server-capped). | AC-S6-002 | Verified (bounded). |
| T-S6-062 | ✅ | `rebuild_app` returns an `Operation`; the build runs via the dispatcher path; supersede/dedup is honored. | AC-S6-003 | Verified live. |
| T-S6-063 | ✅ | The server never submits kpack and holds no kpack/CI credential. | AC-S6-004 | Verified (no kpack submission, no credential). |
| T-S6-064 | ✅ | Build tools are equally governed (one pipeline; audited + spanned; rate-limited; policy-driven). | AC-S6-005 | Verified. |
| T-S6-065 | ✅ | Build reads are tenant/cluster-scoped; a cross-tenant read is denied; no free-form URL/namespace/secret is accepted. | AC-S6-006 | Verified. |
| T-S6-066 | ✅ | The build status/log contract is versioned + contract-tested; `webhook` is populated; the `Operation` lifecycle is unchanged. | AC-S6-007 | Contract tests pass; lifecycle unchanged. |

## M7 — Documentation

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S6-070 | ✅ | Reference: the build surface (intent vs. parameters, the observability reads, the reuse-the-dispatcher constraint, supersede/dedup). | FR-S6-070 | Documented under `docs/reference/`. |
| T-S6-071 | ✅ | Update `CHANGELOG.md` and the `README.md` status line. | FR-S6-070 | CHANGELOG + README reflect S6. |
