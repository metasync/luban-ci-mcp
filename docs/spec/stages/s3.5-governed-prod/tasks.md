# Tasks — S3.5 Governed prod

- **Stage:** S3.5
- **Spec:** [S3.5 spec](spec.md)
- **Plan:** [S3.5 plan](plan.md)
- **Status:** Verified

Every task references the requirement(s) it satisfies. A task is done only when its "Done when" condition holds.

Status markers: ⬜ todo · 🚧 doing · ✅ done (see [Status tracking](../../../README.md#status-tracking)).

## Progress

| Milestone | Done | Total |
|---|---|---|
| M1 — Prod promotion capability (`promote`) | 6 | 6 |
| M2 — Risk-tier enforcement | 2 | 2 |
| M3 — Run-time authorization (policy provider) | 4 | 4 |
| M4 — Per-principal rate limiting | 3 | 3 |
| M5 — Per-principal identity & attribution | 2 | 2 |
| M6 — Audit hardening | 3 | 3 |
| M7 — Contracts & models | 3 | 3 |
| M8 — Acceptance | 11 | 11 |
| M9 — Documentation | 4 | 4 |
| **Overall** | **38** | **38** |

The stage is **Verified**: M1–M7 (code), M9 (docs) are done and M8 (live acceptance on `orbstack`) has passed.

## M1 — Prod promotion capability (`promote`)

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S3.5-010 | ✅ | Implement `promote` submitting `luban-promotion-template` through the **unchanged** `render_submission()` + `Runtime.backend.submit()`. | FR-S3.5-010 | Returns an `Operation` handle immediately; the server mutates no Git. |
| T-S3.5-011 | ✅ | Bound and enumerate the parameter set: required `project_name`/`app_name`, server-resolved `git_organization`/`git_provider` (enum). | FR-S3.5-011 | No free-form URL, namespace, or shell string; every value resolved server-side. |
| T-S3.5-012 | ✅ | Target `prd`: fix the effective environment to `prd` and deny a caller without a `prd` grant. | FR-S3.5-012, AC-S3.5-002 | A caller without the grant is denied and audited; no workflow is submitted. |
| T-S3.5-013 | ✅ | Declare full catalog metadata: `risk_tier: mutating_prod`, `requires_approval`, `idempotent: true`, `tenant_scoped: true`, `environment_scope: prd`, `operation_kind: argo_workflow`. | FR-S3.5-013 | Entry validates against `tool-catalog.schema.json`. |
| T-S3.5-014 | ✅ | Idempotency (reuse the S2 key→label dedup) and attribution (`requested-by`/`on-behalf-of` labels) on the submission. | FR-S3.5-014, AC-S3.5-009 | A repeat key returns the same `operation_id`; both labels are present. |
| T-S3.5-015 | ✅ | `render_plan`/`dry_run` return the exact apply plan for `promote` and mutate nothing. | FR-S3.5-015, AC-S3.5-008 | Plan equals the applied submission, byte-identical to the S2 helper's output. |

## M2 — Risk-tier enforcement

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S3.5-020 | ✅ | Enforce the declared tier: `mutating_prod`/`destructive` require the `prd` environment grant; `destructive` is fail-closed. | FR-S3.5-020, AC-S3.5-003 | A `destructive` tool is denied unless policy explicitly allows it. |
| T-S3.5-021 | ✅ | Apply tier enforcement in the single `Runtime.call()` pipeline, never in a handler. | FR-S3.5-021 | A new tool cannot bypass the check by omission. |

## M3 — Run-time authorization (policy provider)

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S3.5-030 | ✅ | Implement the `local-config` `PolicyDecisionProvider` evaluating a declarative document to `allow`/`deny`/`require_approval`. | FR-S3.5-030 | The provider replaces `AllowAllPolicy` when configured; the interface is unchanged. |
| T-S3.5-031 | ✅ | Record the decision provenance (provider + matched rule) on the audit event; surface `require_approval` as a denial-with-reason. | FR-S3.5-031, AC-S3.5-005 | A `require_approval` outcome blocks the submit and is audited with its rule. |
| T-S3.5-032 | ✅ | Evaluate policy in the single `Runtime.call()` pipeline; select the provider in `build_runtime()`. | FR-S3.5-032 | No handler branches on a policy outcome. |
| T-S3.5-033 | ✅ | Keep the provider a coarse, fail-closed guard; platform RBAC remains the source of truth. | FR-S3.5-033 | Docs and tests assert RBAC remains authoritative. |

## M4 — Per-principal rate limiting

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S3.5-040 | ✅ | Enforce per-principal, per-tool limits on writes before submit; on exceed, deny with a structured reason and submit nothing. | FR-S3.5-040, AC-S3.5-004 | The `n+1`-th write is denied, records one audit event, and creates no workflow. |
| T-S3.5-041 | ✅ | Make limits configuration-driven (window + max) with safe defaults; limit write tiers only, not reads. | FR-S3.5-041 | Settings change the limit; read-only calls are not throttled. |
| T-S3.5-042 | ✅ | Make the limiter deterministic and testable via an injectable clock and counter store. | FR-S3.5-042 | Unit tests exercise the window deterministically without sleeping. |

## M5 — Per-principal identity & attribution

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S3.5-050 | ✅ | Ensure each agent resolves to a distinct `agent:<name>` principal, independently rate-limited and revoked. | FR-S3.5-050, AC-S3.5-007 | Two agents are authenticated and limited independently. |
| T-S3.5-051 | ✅ | Refuse a submission that would lack attribution; record the principal on the audit event. | FR-S3.5-051 | A submission without `requested-by` is refused rather than submitted anonymously. |

## M6 — Audit hardening

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S3.5-060 | ✅ | Emit exactly one audit event per invocation across allow/deny/require_approval/rate_limited, carrying risk tier, decision provenance, digest, and trace id. | FR-S3.5-060, AC-S3.5-006 | Counts and fields asserted by test for every outcome. |
| T-S3.5-061 | ✅ | Write no secrets — only an arguments digest. | FR-S3.5-061 | No secret value appears in any audit event. |
| T-S3.5-062 | ✅ | Correlate operational events with `operation_id`; policy/rate-limit denials carry none. | FR-S3.5-062 | Correlation asserted by test. |

## M7 — Contracts & models

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S3.5-070 | ✅ | Extend `audit-event.schema.json` (+ Pydantic mirror) for policy provenance and a rate-limit reason; add contract tests. | FR-S3.5-070, AC-S3.5-006 | Contract tests fail on any schema drift. |
| T-S3.5-071 | ✅ | Add `promote` to `tool_catalog.json`; validate against the catalog schema. | FR-S3.5-013 | Catalog loads and validates with the new entry. |
| T-S3.5-072 | ✅ | Extend any code-side risk-tier validator for `mutating_prod`/`destructive` enforcement. | FR-S3.5-020 | The tier validator rejects an unenforced prod/destructive tool. |

## M8 — Acceptance

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S3.5-080 | ✅ | `promote` submits a real workflow to the live cluster; `get_operation` reaches a terminal phase. | AC-S3.5-001 | Verified on `orbstack`. |
| T-S3.5-081 | ✅ | A caller without a `prd` grant is denied and audited; no workflow is submitted. | AC-S3.5-002 | Verified live (denial recorded, no workflow). |
| T-S3.5-082 | ✅ | A `destructive`-tier tool is denied by default unless policy allows it. | AC-S3.5-003 | Fail-closed behaviour verified. |
| T-S3.5-083 | ✅ | Exceeding the rate limit denies with a structured reason, submits nothing, and emits one audit event. | AC-S3.5-004 | Verified with an injected limit. |
| T-S3.5-084 | ✅ | A `require_approval` decision is surfaced as a denial-with-reason and audited. | AC-S3.5-005 | Verified with a policy rule. |
| T-S3.5-085 | ✅ | Every invocation produces exactly one audit event; denials carry provenance and reason. | AC-S3.5-006 | Verified across outcomes. |
| T-S3.5-086 | ✅ | Two agent principals are attributed and rate-limited independently. | AC-S3.5-007 | Verified with two agent tokens. |
| T-S3.5-087 | ✅ | `render_plan`/`dry_run` for `promote` mutate nothing and equal the applied plan. | AC-S3.5-008 | Cluster state unchanged; plan equals apply. |
| T-S3.5-088 | ✅ | A repeat `promote` with the same key returns the same `operation_id` and submits no second workflow. | AC-S3.5-009 | Verified against the live cluster. |
| T-S3.5-089 | ✅ | Both transports behave identically; the bridge holds no credential. | AC-S3.5-010 | Same call, identical result over stdio and HTTP. |
| T-S3.5-090 | ✅ | RBAC negative test against the live ClusterRole. | AC-S3.5-011 | No mutating verb beyond S2/S3, no `secrets` access. |

## M9 — Documentation

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S3.5-091 | ✅ | Guide/runbook: promoting an app to prod. | FR-S3.5-080 | A guide under `docs/guides/`. |
| T-S3.5-092 | ✅ | Reference: the policy provider and its rule shape. | FR-S3.5-080 | Documented under `docs/reference/` or `docs/concepts/`. |
| T-S3.5-093 | ✅ | Reference: rate-limit configuration and risk-tier enforcement semantics. | FR-S3.5-080 | Settings and semantics documented. |
| T-S3.5-094 | ✅ | Update `CHANGELOG.md` and the `README.md` status line. | FR-S3.5-080 | Both reflect S3.5. |
