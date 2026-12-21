# Tasks — S4 Multi-cluster

- **Stage:** S4
- **Spec:** [S4 spec](spec.md)
- **Plan:** [S4 plan](plan.md)
- **Status:** Verified

Every task references the requirement(s) it satisfies. A task is done only when its "Done when" condition holds.

Status markers: ⬜ todo · 🚧 doing · ✅ done (see [Status tracking](../../../README.md#status-tracking)).

## Progress

| Milestone | Done | Total |
|---|---|---|
| M1 — Fail-closed cluster registry | 2 | 2 |
| M2 — Cluster-scoped resolution & authorization | 3 | 3 |
| M3 — Cluster-aware routing | 3 | 3 |
| M4 — Per-cluster caller identity | 3 | 3 |
| M5 — Operation ↔ cluster correlation, observability & audit | 4 | 4 |
| M6 — Contracts & configuration | 2 | 2 |
| M7 — Acceptance | 11 | 11 |
| M8 — Documentation | 4 | 4 |
| **Overall** | **32** | **32** |

The stage is **Verified**: M1–M6 (code + unit/contract coverage), M8 (docs) and M7 (two-cluster live acceptance) are complete. M7 was accepted live against the `snd` server plus a disposable `k3d` second cluster registered by configuration only, following the S3.5 rhythm.

## M1 — Fail-closed cluster registry

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S4-010 | ✅ | Reshape the registry from the conflated env-name→URL `cluster_map` to a **name→descriptor** registry (server + auth mode), read from `luban-config`. | FR-S4-010, FR-S4-011 | Cluster identity is separated from environment; the registry loads from configuration. |
| T-S4-011 | ✅ | Make registry resolution fail-closed: an unknown/unregistered cluster denies; no default/first-entry substitution. | FR-S4-010, AC-S4-002 | An unknown cluster is denied, not resolved to another. |

## M2 — Cluster-scoped resolution & authorization

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S4-020 | ✅ | Change `resolve_cluster()` to strict resolution: grants ∩ registry; empty intersection → deny (remove the first-entry fallback). | FR-S4-012, AC-S4-003 | A principal with no intersecting grant is denied; no silent fallback. |
| T-S4-021 | ✅ | Accept a caller-supplied `target.cluster`/`cluster` only when it equals the resolved authorized cluster; else `scope_violation`. | FR-S4-013, AC-S4-007 | A mismatched cluster is denied and audited; no workflow submitted. |
| T-S4-022 | ✅ | Keep the cluster grant a coarse fail-closed guard in the single `Runtime.call()` pipeline. | FR-S4-014, AC-S4-004 | A no-grant principal is denied before any handler runs. |

## M3 — Cluster-aware routing

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S4-030 | ✅ | Generalize the single in-cluster client to a per-cluster client factory keyed by cluster name. | FR-S4-022 | The capability interface is unchanged; clients resolve by cluster. |
| T-S4-031 | ✅ | Route submissions through the resolved cluster's client (submit lands on the target cluster, not the local one). | FR-S4-020, AC-S4-001 | A write for cluster *B* reaches *B*'s API server. |
| T-S4-032 | ✅ | Route poll/result/cancel to the operation's cluster so `get_operation` reads back from the right cluster. | FR-S4-021, AC-S4-006 | An operation on *B* is read from *B* and reflects its phase. |

## M4 — Per-cluster caller identity

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S4-040 | ✅ | Present the caller identity per cluster: forward the bearer token when the cluster is OIDC-enabled. | FR-S4-030, AC-S4-005 | An `oidc` cluster request carries the caller's token. |
| T-S4-041 | ✅ | Otherwise impersonate the caller (subject/groups) using the server SA on that cluster. | FR-S4-030/031, AC-S4-005 | An `impersonate` cluster request sets `Impersonate-User/-Group`. |
| T-S4-042 | ✅ | Surface a cluster-local RBAC denial as `rbac_denied`; never retry against another cluster/identity. | FR-S4-032, AC-S4-005 | A cluster 403 is surfaced and not retried; no shared broad credential. |

## M5 — Operation ↔ cluster correlation, observability & audit

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S4-050 | ✅ | Stamp the resolved cluster as a workflow label; populate `Operation.target.cluster` and `RenderPlan.cluster` (never caller-supplied). | FR-S4-040, AC-S4-007 | An operation is reconstructible from the workflow; plan/operation carry the cluster. |
| T-S4-051 | ✅ | Make cluster resolution deterministic for identical identity + registry inputs. | FR-S4-041 | Repeated resolution yields the same cluster. |
| T-S4-052 | ✅ | Carry the resolved cluster on the span and the (single) audit event; audit cluster denials with cluster + machine-readable reason. | FR-S4-050, AC-S4-008 | Every invocation carries the cluster; denials carry cluster + reason. |
| T-S4-053 | ✅ | Map a registered-but-unreachable cluster to `cluster_unreachable`; never substitute another cluster. | FR-S4-051, AC-S4-011 | An unreachable cluster surfaces as an error, not a redirect. |

## M6 — Contracts & configuration

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S4-060 | ✅ | Reuse the existing `clusters`/`cluster` contract fields; add and contract-test any new shape (registry/label constant). | FR-S4-060 | Contract tests fail on any schema drift. |
| T-S4-061 | ✅ | Add environment-driven settings (registry source, per-cluster auth mode) with safe defaults; no hardcoded cluster. | FR-S4-061 | Settings select the registry/auth mode; no cluster value is hardcoded. |

## M7 — Acceptance

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S4-070 | ✅ | Provision a disposable second cluster (`k3d`, fallback `kind`) and register it in the registry. | AC-S4-001, AC-S4-010 | A second cluster is registered via configuration only (no code change). |
| T-S4-071 | ✅ | A write targeting cluster *B* is submitted to *B*; the returned `Operation.target.cluster` is *B*. | AC-S4-001 | Verified live against the second cluster. |
| T-S4-072 | ✅ | An unregistered cluster (or one not in the principal's grants) is denied and audited; no workflow submitted. | AC-S4-002 | Verified live (denial recorded, no submit). |
| T-S4-073 | ✅ | A principal with no intersecting grant is denied — no silent fallback. | AC-S4-003 | Verified (fail-closed resolution). |
| T-S4-074 | ✅ | A caller with no cluster grants is denied (no default-cluster fallback). | AC-S4-004 | Verified. |
| T-S4-075 | ✅ | Each cluster request presents the caller identity; a RBAC negative test shows no shared credential and a cluster 403 → `rbac_denied`. | AC-S4-005 | Verified (token forward / impersonation headers observed). |
| T-S4-076 | ✅ | `get_operation` for an operation on cluster *B* is read back from *B* and reflects its phase. | AC-S4-006 | Verified live. |
| T-S4-077 | ✅ | Every operation/plan carries the resolved `target_cluster`; a caller cluster cannot override it. | AC-S4-007 | Verified. |
| T-S4-078 | ✅ | Every invocation emits a span and exactly one audit event carrying the resolved cluster; denials carry cluster + reason. | AC-S4-008 | Verified across outcomes. |
| T-S4-079 | ✅ | Both transports behave identically for the same call; the bridge holds no cluster credential. | AC-S4-009 | Same call, identical result over stdio and HTTP. |
| T-S4-080 | ✅ | A registered-but-unreachable cluster surfaces as `cluster_unreachable` and is not substituted; tear down the disposable cluster. | AC-S4-011 | Verified; the second cluster is removed. |

## M8 — Documentation

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S4-090 | ✅ | Guide/runbook: registering a new cluster into the registry. | FR-S4-080 | A guide under `docs/guides/`. |
| T-S4-091 | ✅ | Reference: the cluster registry shape and the per-cluster auth model (forward vs. impersonate). | FR-S4-080 | Documented under `docs/reference/` or `docs/concepts/`. |
| T-S4-092 | ✅ | Document transport parity and the no-credential bridge in the cluster context. | FR-S4-070 | Documented. |
| T-S4-093 | ✅ | Update `CHANGELOG.md` and the `README.md` status line. | FR-S4-080 | Both reflect S4. |
