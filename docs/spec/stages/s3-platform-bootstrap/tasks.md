# Tasks — S3 Platform bootstrap & readiness

- **Stage:** S3
- **Spec:** [S3 spec](spec.md)
- **Plan:** [S3 plan](plan.md)
- **Status:** Verified

Every task references the requirement(s) it satisfies. A task is done only when its "Done when" condition holds.

Status markers: ⬜ todo · 🚧 doing · ✅ done (see [Status tracking](../../../README.md#status-tracking)).

## Progress

| Milestone | Done | Total |
|---|---|---|
| M1 — Readiness capability (`platform_status`) | 3 | 3 |
| M2 — Readiness signal resolution | 3 | 3 |
| M3 — Bootstrap capability (`bootstrap_platform`) | 6 | 6 |
| M4 — Project-write precondition | 4 | 4 |
| M5 — Authorization & least privilege | 3 | 3 |
| M6 — Contracts & models | 3 | 3 |
| M7 — Observability & transports | 3 | 3 |
| M8 — Cross-repo: platform status marker (Luban CI) | 2 | 2 |
| M9 — Acceptance | 9 | 9 |
| M10 — Documentation | 4 | 4 |
| **Overall** | **40** | **40** |

The stage is **Verified**. M1–M8 and M10 are implemented and the S3 unit,
contract, and RBAC tests pass as part of the suite (203 tests). M8 (the status
marker) landed in Luban CI — the infra-setup workflow now writes the
`luban-platform-status` ConfigMap on success — and M9 live acceptance ran on the
`orbstack` context against the `snd-luban-ci-mcp` deployment (server image
`0.3.0`): `platform_status` reported `false`/heuristic, `bootstrap_platform`
submitted the real `luban-infra-setup-template` to `Succeeded`, the marker
upgraded readiness to `true`/`marker`/authoritative, `setup_project` was
`PLATFORM_NOT_BOOTSTRAPPED` before and proceeded after, the scope denial and
idempotency were confirmed, and every payload validated against its contract.

## M1 — Readiness capability (`platform_status`)

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S3-001 | ✅ | Implement `platform_status` as an inline, read-only capability and the `luban://platform/status` resource. | FR-S3-010 | Registered in the catalog (`risk_tier: read_only`, `operation_kind: inline`); the resource and the tool return the same payload. |
| T-S3-002 | ✅ | Return the bounded readiness payload (`bootstrapped`, `git_organization`, `infra_ci_repo`, `infra_cd_repo`, `bootstrapped_at`, `source`, `confidence`). | FR-S3-010, FR-S3-012 | Payload validates against the `platform-status` schema (§4.5); every field present. |
| T-S3-003 | ✅ | Make the payload deterministic (sorted, stable) for identical cluster state. | FR-S3-012 | Two calls over unchanged state yield byte-identical output. |

## M2 — Readiness signal resolution

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S3-010 | ✅ | Resolve readiness from the `luban-platform-status` marker ConfigMap first. | FR-S3-011 | Marker present → `bootstrapped: true`, `source: marker`, `confidence: authoritative`. |
| T-S3-011 | ✅ | Fall back to the workflow-history heuristic when no marker is present. | FR-S3-011 | Any `luban-infra-setup-template` workflow reaching `Succeeded` → `true`/`heuristic`; otherwise `false`/`heuristic`. |
| T-S3-012 | ✅ | Never silently report "true": an inconclusive state resolves to `bootstrapped: false` and says so via `source`/`confidence`. | FR-S3-011, AC-S3-001 | Unit tests cover marker-present, marker-absent-succeeded, and marker-absent-none. |

## M3 — Bootstrap capability (`bootstrap_platform`)

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S3-020 | ✅ | Implement `bootstrap_platform` submitting `luban-infra-setup-template` through the **unchanged** `render_submission()` + `Runtime.backend.submit()`. | FR-S3-020 | Returns an `Operation` handle immediately; the server creates no Git project or repo. |
| T-S3-021 | ✅ | Bound and enumerate the parameter set: `git_organization` (required or config-resolved), `git_provider` (enum, default from config), fixed `project_name=luban-infra`. | FR-S3-021 | No free-form URL, namespace, or shell string; every value resolved server-side. |
| T-S3-022 | ✅ | Declare full catalog metadata: `risk_tier: mutating_infra`, `requires_approval: false`, `idempotent: true`, `tenant_scoped: false`, `environment_scope: none`, `operation_kind: argo_workflow`. | FR-S3-023 | Entry validates against `tool-catalog.schema.json`. |
| T-S3-023 | ✅ | Idempotency: reuse the S2 key→label dedup; a repeat key returns the same `operation_id` and submits no second workflow. | FR-S3-022, AC-S3-008 | A duplicate call creates no second workflow and returns a stable `operation_id`. |
| T-S3-024 | ✅ | `render_plan`/`dry_run` return the exact apply plan (template ref, resolved namespace, resolved params, attribution/idempotency labels) and mutate nothing. | FR-S3-024, AC-S3-007 | Plan equals the applied submission, byte-identical to the S2 helper's output. |
| T-S3-025 | ✅ | Stamp `luban.io/requested-by` and `luban.io/on-behalf-of` on the bootstrap submission. | FR-S3-020, AC-S3-009 | Both labels are present on the created workflow. |

## M4 — Project-write precondition

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S3-030 | ✅ | Implement the shared `require_platform_ready()` guard and invoke it in `setup_project` (and the other project-scoped setup tools) **before** building a submission. | FR-S3-030 | Every project-scoped setup tool consults readiness first; one shared implementation. |
| T-S3-031 | ✅ | On `bootstrapped: false`, raise a structured `PLATFORM_NOT_BOOTSTRAPPED` error naming `bootstrap_platform` as the remedy and submit **nothing**. | FR-S3-030, AC-S3-004 | Error is machine-readable and names the remedy; no `submit` call is recorded. |
| T-S3-032 | ✅ | On `unknown`/heuristic-`true`, proceed and annotate the audit event with the advisory. | FR-S3-031 | No over-block; the advisory appears on the audit event. |
| T-S3-033 | ✅ | Surface the precondition as a non-fatal `preconditions` block in `render_plan`/`dry_run` output. | FR-S3-032, AC-S3-007 | A caller can see the ordering requirement before applying. |

## M5 — Authorization & least privilege

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S3-040 | ✅ | Gate `bootstrap_platform` behind a distinct `platform:admin` scope in `authorize()` (narrower than the project-write scope). | FR-S3-040, AC-S3-005 | A caller without the scope is denied and audited. |
| T-S3-041 | ✅ | Add `get` on the `luban-platform-status` ConfigMap to the read ClusterRole; add no new mutating verb and no `secrets` access. | FR-S3-041, AC-S3-006 | RBAC negative test fails if an extra verb or secret access is introduced. |
| T-S3-042 | ✅ | Confirm the server holds no Git/provider credential; the token is used inside the workflow under `luban-ci-sa`. | FR-S3-042 | No provider-credential reference exists in the server. |

## M6 — Contracts & models

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S3-050 | ✅ | Author the `platform-status` JSON Schema (draft 2020-12) + Pydantic mirror + contract tests. | FR-S3-050, AC-S3-010 | Contract tests fail on any schema drift. |
| T-S3-051 | ✅ | Extend `tool_catalog.json` with `platform_status` and `bootstrap_platform`; validate against the catalog schema. | FR-S3-050 | Catalog loads and validates with the new entries. |
| T-S3-052 | ✅ | Add `mutating_infra` to the risk-tier enum in `tool-catalog.schema.json` and `audit-event.schema.json` (constitution 0.2.0), plus any code-side tier validator. | FR-S3-023, §10 | New tier validates; existing four tiers unaffected. |

## M7 — Observability & transports

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S3-060 | ✅ | Emit exactly one audit event and one span per S3 invocation, correlated by `trace_id` and carrying the `operation_id`. | AC-S3-010 | Counts and correlation asserted by test. |
| T-S3-061 | ✅ | Serve the readiness resource/tool and the bootstrap write identically over stdio and streamable HTTP. | FR-S3-051, AC-S3-011 | The same call returns identical results over both transports. |
| T-S3-062 | ✅ | Confirm the stdio bridge holds no cluster credentials. | FR-S3-051 | No credential source is read by the bridge. |

## M8 — Cross-repo: platform status marker (Luban CI)

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S3-070 | ✅ | Add the status-marker write (proposed `luban-platform-status` ConfigMap in `luban-ci`) to the Luban CI infra-setup workflow on success. | §7 cross-repo | Marker written with `git_organization`, `infra_ci_repo`, `infra_cd_repo`, `bootstrapped_at`, `template_version`. |
| T-S3-071 | ✅ | Confirm `platform_status` upgrades from `heuristic` to `authoritative` once the marker lands. | FR-S3-011, AC-S3-003 | With the marker present, `source: marker`, `confidence: authoritative`. |

## M9 — Acceptance

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S3-080 | ✅ | On a cluster where the platform is not bootstrapped, `platform_status` reports `bootstrapped: false`. | AC-S3-001 | Live read returns `false`. |
| T-S3-081 | ✅ | `bootstrap_platform` submits a real workflow; `get_operation` reflects phase transitions to a terminal state. | AC-S3-002 | A real workflow is submitted and observed to completion on `orbstack`. |
| T-S3-082 | ✅ | After a successful bootstrap, `platform_status` reports `bootstrapped: true`; the reported source matches how readiness was resolved. | AC-S3-003 | Live read returns `true` with the expected `source`. |
| T-S3-083 | ✅ | `setup_project` **before** bootstrap returns `PLATFORM_NOT_BOOTSTRAPPED` (naming `bootstrap_platform`) and submits no workflow; the same call **after** bootstrap proceeds. | AC-S3-004 | Both behaviours are verified live. |
| T-S3-084 | ✅ | `bootstrap_platform` without the `platform:admin` scope is denied and audited. | AC-S3-005 | Denial is recorded on the audit event. |
| T-S3-085 | ✅ | RBAC negative test against the live ClusterRole. | AC-S3-006 | No mutating verb beyond S2, no `secrets` access. |
| T-S3-086 | ✅ | `render_plan`/`dry_run` for `bootstrap_platform` mutate nothing, equal the applied plan, and carry the `preconditions` block. | AC-S3-007 | Cluster state unchanged; plan equals apply. |
| T-S3-087 | ✅ | Idempotency and attribution labels verified against the live cluster. | AC-S3-008, AC-S3-009 | A retry creates no second workflow; labels present. |
| T-S3-088 | ✅ | Validate every S3 payload against its contract; confirm audit/span correlation and transport parity. | AC-S3-010, AC-S3-011 | Every payload validates; one audit event + one span per call; both transports identical. |

## M10 — Documentation

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S3-090 | ✅ | Reference: `platform_status` and `bootstrap_platform` capabilities and their parameters. | FR-S3-060 | Docs under `docs/reference/`. |
| T-S3-091 | ✅ | Document the `PLATFORM_NOT_BOOTSTRAPPED` error taxonomy and its remedy. | FR-S3-060 | Documented with an example error and the fix. |
| T-S3-092 | ✅ | Guide: the canonical setup order (platform → infra bootstrap → project → application). | FR-S3-060 | A guide under `docs/guides/`, aligned with the Luban CI `day-0-install` / `getting-started` guides. |
| T-S3-093 | ✅ | Update `CHANGELOG.md` and the `README.md` status line. | FR-S3-060 | Both reflect S3. |
