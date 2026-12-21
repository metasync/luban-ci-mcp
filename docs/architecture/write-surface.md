# The write surface

S2 turns `luban-ci-mcp` from a read/observation surface into a **governed write
surface** over the sandbox (`snd`) workflows Luban CI already encapsulates (see
[../spec/stages/s2-sandbox-writes/spec.md](../spec/stages/s2-sandbox-writes/spec.md)).
It **plans** (in-process) and then **submits** setup workflows, returning an
asynchronous `Operation` handle. This note covers the trigger+observe boundary,
the Argo-backed operation backend, and how plan and apply stay in lockstep. The
read side is described separately in [read-surface.md](read-surface.md).

## Trigger + observe only (Art. III)

The server **submits Argo `WorkflowTemplate`s and observes the results**. It does
not provision resources, mutate Git, or re-implement orchestration:

- Each write handler builds a bounded parameter set, renders a submission, and
  calls `runtime.backend.submit(...)`, returning an `Operation` immediately
  (Art. IV).
- `register_location` / `register_platform` submit the thin `register-*`
  `WorkflowTemplate`s; the GitOps registry mutation happens **inside the
  workflow** — the server never shells out (AC-S2-007).

## One backend boundary: `OperationBackend`

Writes flow through the **unchanged** `submit / poll / result / cancel` Protocol
in [`src/luban_ci_mcp/operations.py`](../../src/luban_ci_mcp/operations.py). S2
swaps the S0 `MockOperationBackend` for `ArgoOperationBackend` — a **backend swap,
not a rewrite** (FR-S2-010):

| Operation | Against Argo |
|---|---|
| `submit` | Create a `Workflow` with a `workflowTemplateRef` (server-resolved namespace, stamped labels). `operation_id` is the workflow name. |
| `poll` / `result` | Read the `Workflow` and map its phase + node status onto `Operation.phase`/`OperationStep`s. |
| `cancel` | Terminate the workflow; map to `cancelled`. |

The backend is **selected by configuration** (`LUBAN_CI_MCP_OPERATION_BACKEND`,
`mock` \| `argo`); no handler branches on which backend is live — tests and local
runs keep the mock (FR-S2-015).

## Phase mapping

Argo has no native "partial", so a workflow that ended `Failed` with some nodes
`Succeeded` is reported as `partial` — consumers handle the mixed outcome
explicitly (Art. VIII):

```
Argo workflow.status.phase        Operation.phase
  Pending / ""            ──────▶  submitted
  Running                 ──────▶  running
  Succeeded               ──────▶  succeeded
  Failed / Error          ──────▶  failed
  (terminal, some nodes failed) ─▶  partial
  (workflow terminated)   ──────▶  cancelled
```

## Namespace + cluster resolution (server-side)

The **submission namespace** is resolved from the target environment plus
configuration (`LUBAN_CI_MCP_WORKFLOW_SUBMIT_NAMESPACE`); a caller-supplied
namespace is rejected as a `scope_violation`. The **cluster** is
resolved from the `luban-config` `cluster_registry` intersected with the caller's
granted clusters, exactly as S1 reads do; a mismatched caller-supplied cluster is
rejected (FR-S2-013, Art. VI, Art. VIII). The resolved cluster selects the API
client the submission and read-back use (FR-S4-020/021).

## Attribution & idempotency

Every submitted workflow is stamped with:

- `luban.io/requested-by` — the requesting principal (label key configurable).
- `luban.io/on-behalf-of` — when the principal acts for another (FR-S2-012).
- `luban.io/idempotency-key` — derived from the client `idempotency_key`: before
  creating, the backend lists workflows carrying that label in the target
  namespace; a match returns the existing `Operation` and creates **no second
  workflow** (AC-S2-003).
- Internal bookkeeping (`luban.io/tool`, `luban.io/project`,
  `luban.io/environment`, `luban.io/cluster`) so an operation can be reconstructed
  from the workflow alone; `luban.io/cluster` is the **resolved** cluster, never a
  caller-supplied value (FR-S4-040).

## Plan and apply never diverge

A single shared `render_submission()` helper computes the exact submission.
Both `render_plan` and every mutating tool's `dry_run` path call it, so the plan
is **byte-identical** to what the apply submits, with **no mutation and no
workflow submission** — the target cluster is resolved via a read-only
cluster-registry lookup (FR-S2-030/031/032). See the
[plan/apply guide](../guides/plan-apply.md).

## Governance is inherited, not re-implemented

Every write is a catalog entry dispatched through the same `Runtime.call()`
pipeline as every other capability — identity → policy → coarse authorization →
span → handler → audit (Art. I). Each write therefore emits exactly one audit
event and one span, correlated by `trace_id` and carrying the resulting
`operation_id` (FR-S2-060). The write surface is exposed identically over the
stdio bridge and streamable HTTP; the bridge holds no cluster credentials
(Art. V, FR-S2-071).

## Least-privilege RBAC

The server ServiceAccount's ClusterRole is extended with the minimum submit
verbs — `create`/`get`/`list`/`watch` on `argoproj.io/workflows`, and `get` on the
referenced `workflowtemplates` — and **no** `secrets` access or other mutating
verbs (FR-S2-020, AC-S2-005). The submitted workflow executes under Luban CI's own
`luban-ci-sa`, which the server never assumes or holds credentials for
(FR-S2-021, AC-S2-011).

## Error semantics

Writes **fail closed** with the same distinct, audited codes as reads:

| Code | Raised when |
|---|---|
| `cluster_unreachable` | The API is unreachable, no granted cluster is registered, or `cluster_registry` is missing/invalid. |
| `rbac_denied` | The ServiceAccount is not permitted to submit (HTTP 403). |
| `not_found` | The referenced `WorkflowTemplate` or workflow does not exist (HTTP 404) — e.g. a `register-*` template not yet installed. |
| `scope_violation` | The target is outside the caller's tenant scope, a caller-supplied namespace is present, or a caller-supplied cluster does not match the resolved one. |

Every failure emits one audit event (`result_status: error`) and one span
carrying `mcp.error` (Art. IX).
