# Tasks — S8 Production hardening

- **Stage:** S8
- **Spec:** [S8 spec](spec.md)
- **Plan:** [S8 plan](plan.md)
- **Status:** Proposed

Every task references the requirement(s) it satisfies. A task is done only when its "Done when" condition holds.

Status markers: ⬜ todo · 🚧 doing · ✅ done (see [Status tracking](../../../README.md#status-tracking)).

## Progress

| Milestone | Done | Total |
|---|---|---|
| M1 — Release gate | 0 | 3 |
| M2 — Immutable deploys | 0 | 3 |
| M3 — Shared / externalized state | 0 | 4 |
| M4 — Day-2 runbooks | 0 | 2 |
| M5 — Acceptance | 0 | 6 |
| M6 — Documentation & release | 0 | 2 |
| **Overall** | **0** | **20** |

The stage is **Proposed** — not yet approved to start. M1–M4 and M6 are
implementation milestones; **M5** is the live acceptance (proved at >1 replica on
`orbstack` `snd`).

## M1 — Release gate

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S8-010 | ⬜ | Add `make check` composing `lint` + `test` + `gitops-diff`, exiting non-zero when any gate fails. | FR-S8-010/012 | `make check` fails on a broken lint/test/drift change. |
| T-S8-011 | ⬜ | Document `make check` as the single release-gate entrypoint (README + a release/ops guide) — host-agnostic; the suite's CI is Argo-native. | FR-S8-011 | The gate is documented as the release path. |
| T-S8-012 | ⬜ | Enforce the gate in-repo with a `pre-push` git hook (or a documented equivalent) that runs `make check`. | FR-S8-013 | A push is blocked when `make check` fails. |

## M2 — Immutable deploys

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S8-020 | ⬜ | Add the image **digest** to the deployer model and templates; render `repo@sha256:…` instead of a mutable tag. | FR-S8-020/050 | The rendered manifest references a digest. |
| T-S8-021 | ⬜ | Capture the **pushed artifact's** digest from the gate's push and emit it for promotion. | FR-S8-022 | The gate reports the digest of the image that was built/pushed. |
| T-S8-022 | ⬜ | Pin the digest in the overlay and the GitOps tree for `snd` and `prd`. | FR-S8-021 | The GitOps tree references `repo@sha256:…`; no mutable-tag path remains. |

## M3 — Shared / externalized state

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S8-030 | ⬜ | Introduce a `RateLimitStore` seam behind the limiter; the in-process store stays the default (unchanged behaviour when unset). | FR-S8-030/050 | The limiter works with the in-process default unchanged. |
| T-S8-031 | ⬜ | Implement the **shared** rate-limit backend and select it in the production config so the limit holds across replicas. | FR-S8-030 | Two limiter instances over one store enforce one limit. |
| T-S8-032 | ⬜ | Make the idempotency key **required or server-derived** (derived from the resolved invocation) in the write path. | FR-S8-032 | A call without a key is deduped by the derived key. |
| T-S8-033 | ⬜ | Select the `policy-center` **approval provider** in production and confirm it fails closed on outage. | FR-S8-031 | Prod uses `policy-center`; an outage denies and submits nothing. |

## M4 — Day-2 runbooks

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S8-040 | ⬜ | Author the runbook set under `docs/ops/runbooks/` (server unavailable, ArgoCD drift, stuck operation, denied call, bad rollout/rollback) with an index. | FR-S8-040 | The runbooks exist with a `README.md` index. |
| T-S8-041 | ⬜ | Make each runbook actionable — symptom, check, recovery with commands — and link them from the docs index. | FR-S8-041 | Each names symptom/check/recovery and is linked from `docs/README.md`. |

## M5 — Acceptance

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S8-050 | ⬜ | Prove `make check` fails a change that breaks lint, a test, or the drift gate, and passes a clean change. | AC-S8-001 | Verified (failing run + passing run). |
| T-S8-051 | ⬜ | Prove the deployed manifest and the GitOps tree pin a digest that matches the artifact the gate verified. | AC-S8-002 | Verified. |
| T-S8-052 | ⬜ | Prove the rate limit holds with more than one replica (denied at the configured limit, not replica-count × limit). | AC-S8-003 | Verified live at >1 replica. |
| T-S8-053 | ⬜ | Prove a pending approval is durable across a pod restart and visible across replicas; a provider outage denies. | AC-S8-004 | Verified live. |
| T-S8-054 | ⬜ | Prove a repeated mutating call (same or derived key) maps to the same `Operation` across replicas; no double-submit. | AC-S8-005 | Verified live. |
| T-S8-055 | ⬜ | Prove the runbooks exist and are linked from the docs index. | AC-S8-006 | Verified. |

## M6 — Documentation & release

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S8-060 | ⬜ | Document the hardening: the release gate and what each check protects, the immutable-deploy/digest model, the cross-replica state model, and the runbook set. | FR-S8-060 | Documented under `docs/`; `CHANGELOG.md` + `README.md` updated. |
| T-S8-061 | ⬜ | Add the S8 row to product spec §10 and reference the runbook set from `docs/README.md`. | FR-S8-061 | Product spec + docs index reflect S8. |
