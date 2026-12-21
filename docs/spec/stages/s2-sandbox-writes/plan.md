# Plan — S2 Sandbox writes

- **Version:** 0.1.0
- **Stage:** S2
- **Spec:** [S2 spec](spec.md)
- **Status:** Verified

## 1. Approach

Extend the S0/S1 governed runtime with an **Argo-backed `OperationBackend`** and
register the **write capabilities** into the existing pipeline. S0 already routes
every capability through `Runtime.call()` (identity → policy → coarse
authorization → span → handler → audit) and already models the mutation lifecycle
as an `Operation`; S2 therefore inherits governance and the async contract for
free. The work is: *what gets submitted*, *under whose identity and scope*, *how
retries deduplicate*, and *how the plan is exposed before apply* — not a new
governance path (Art. I, Art. IV).

The backend sits behind the **unchanged** `submit / poll / result / cancel`
Protocol, so the swap from `MockOperationBackend` to the Argo-backed
implementation changes no tool schema and no handler — the "backend swap, not a
rewrite" property S0 designed for (product spec §7.1).

`render-plan` is the one genuinely new *shape* of capability: a read-only,
in-process resource that computes the exact submission the apply path would
perform, with no mutation and no workflow submission. `dry_run: true` on a
mutating tool reuses the same computation, so plan and apply can never diverge.

## 2. Technology choices

| Concern | Choice | Rationale |
|---|---|---|
| Language / build | Python 3.12, `uv`, `hatchling` | Continuity with S0/S1. |
| Workflow submission | Official `kubernetes` Python client (custom-objects API) for `argoproj.io/v1alpha1` `Workflow`/`WorkflowTemplate` | Reuses the S1 client plumbing; no new dependency; in-cluster auth. |
| Plan rendering | Pure-Python, deterministic dict construction | No mutation/submission; byte-stable output for tests (FR-S2-031). |
| Backend selection | `Settings` switch (`mock` \| `argo`) | Tests stay cluster-free; production uses Argo (FR-S2-015). |
| Testing | Unit tests against a fake client + a live-cluster acceptance test | Deterministic CI; one real-cluster proof for AC-S2-001. |

## 3. Design

### 3.1 Argo-backed operation backend

`ArgoOperationBackend` implements the existing `OperationBackend` Protocol:

- `submit(tool, target, steps)` — build the `Workflow` (a `workflowTemplateRef`
  submission), resolve the namespace server-side (§3.4), stamp attribution and
  idempotency labels (§3.5), create it, and return an `Operation` whose
  `operation_id` is the workflow name.
- `poll(id)` / `result(id)` — read the `Workflow` and map its phase + node
  status onto `Operation.phase`/`OperationStep`s (§3.3), setting
  `links.workflow_url`/`logs_url` from configuration.
- `cancel(id)` — terminate the workflow; map to `cancelled`.

The mock backend is retained and selected by configuration; no handler knows
which backend is live (FR-S2-010/015).

### 3.2 Write capabilities

Each write capability is a thin handler that (a) builds a bounded parameter set
from the target/registry, (b) builds the submission (template + parameters +
labels) via a **single shared `render_submission()` helper**, and (c) calls
`runtime.backend.submit(...)`, returning the `Operation` (Art. IV, Art. VIII).

| Capability | Template | Template type |
|---|---|---|
| `setup_project` | `luban-project-setup-template` | project setup |
| `setup_python_app` | `luban-python-app-setup-template` | python-app setup |
| `setup_dagster_platform` | `luban-dagster-platform-setup-template` | dagster platform setup |
| `setup_dagster_gateway` | `luban-dagster-gateway-setup-template` | dagster gateway setup |
| `setup_dagster_code_location` | `luban-dagster-code-location-setup-template` | code-location setup |
| `setup_dagster_dbt_code_location` | `luban-dagster-dbt-starrocks-code-location-setup-template` | dbt code-location setup |
| `register_location` | **new** `register-location-template` (Luban CI) | GitOps registry mutation |
| `register_platform` | **new** `register-platform-template` (Luban CI) | GitOps registry mutation |

`register_*` submits the new thin templates; the server never shells out
(FR-S2-038). Every mutating tool declares `risk_tier: mutating_snd`,
`operation_kind: argo_workflow`, `idempotent: true`, and full tool metadata
(FR-S2-041).

### 3.3 Phase mapping

```
Argo workflow.status.phase        Operation.phase
  Pending / ""            ──────▶  submitted
  Running                 ──────▶  running
  Succeeded               ──────▶  succeeded
  Failed / Error          ──────▶  failed
  (terminal, some nodes failed) ─▶  partial
  (workflow terminated)   ──────▶  cancelled
```

`OperationStep`s are derived from workflow node status (one step per node name),
so partial failures are reported explicitly (Art. VIII).

### 3.4 Namespace + cluster resolution

The submission namespace is derived server-side from the **target environment**
plus configuration (a `Settings` map such as `snd → <snd namespace>`); the
cluster is resolved from `luban-config.cluster_map` and the identity context
exactly as S1 reads do. A caller-supplied namespace or mismatched cluster is
rejected as a `scope_violation` (Art. VI, Art. VIII).

### 3.5 Attribution & idempotency

- Labels stamped on every submitted workflow: `luban.io/requested-by` (the
  principal subject) and `luban.io/on-behalf-of` (when present) — the S1
  assumption that "no attribution labels exist" is resolved here (Art. VIII,
  product spec §8).
- `luban.io/idempotency-key` from the client `idempotency_key`: before creating,
  the backend lists workflows with that label in the target namespace; a match
  returns the existing `Operation` instead of creating a second workflow
  (FR-S2-012, AC-S2-003).

### 3.6 render-plan

`render_plan` calls the shared `render_submission()` helper and returns its
result — template reference, resolved namespace, resolved parameters, and the
attribution/idempotency labels — with **no** cluster call and **no** mutation,
sorted for determinism (FR-S2-030/031). A mutating tool with `dry_run: true`
returns this same object (FR-S2-032).

### 3.7 RBAC

Extend the S1 read ClusterRole with the minimum submit verbs: `create`
(plus the already-granted `get`/`list`/`watch`) on `workflows`, and `get` on the
referenced `workflowtemplates`. No `secrets` access; no delete on arbitrary
resources (FR-S2-020, Art. V). The workflow still executes under Luban CI's own
`luban-ci-sa` — the server never assumes it (FR-S2-021).

### 3.8 Governance inheritance

Every write is a catalog entry dispatched through `Runtime.call()`; there is no
second path (Art. I). `Runtime.call()` already records `operation_id` in the
audit event for a result carrying it, so audit/span correlation is inherited
(FR-S2-060). The `PolicyDecisionProvider` seam stays (AllowAll stub) until S3.

## 4. Testing strategy

- **Contract tests** — the `render-plan` payload validates against its schema.
- **Unit tests** — each write handler and the phase mapping against a fake
  Kubernetes client; no live cluster needed.
- **Idempotency test** — a repeated submit with the same key returns the same
  operation and creates no second workflow.
- **Plan/apply parity test** — `render_plan` output equals the submission the
  apply path builds; `dry_run` submits nothing (no client write call recorded).
- **No-shell-out test** — monkeypatch `subprocess.*`; assert `register_*` never
  shells out (mirrors the S1.6 `deployer` guarantee).
- **RBAC negative test** — the ClusterRole has no mutating verb beyond the
  submit verbs and no `secrets` access.
- **Tenant isolation test** — a cross-project submit is denied and audited.
- **Live-cluster acceptance** — one end-to-end run on the `orbstack` context
  proves AC-S2-001/002/008.

## 5. Rollout

1. Add the S2 submit ClusterRole to the deploy overlay.
2. Implement the Argo-backed backend and the write capabilities; register them.
3. Add the thin `register-*` templates to Luban CI (cross-repo dependency).
4. `make deploy`, then verify a real submit → `get_operation` → terminal phase.
5. Flip S2 tasks and stage status (Proposed → Implemented → Verified) per the
   [status convention](../../../README.md#status-tracking).

## 6. Risks & mitigations

| Risk | Mitigation |
|---|---|
| Write privilege weakens the least-privilege posture | Minimal submit ClusterRole; no secrets; workflows run under their own SA; RBAC negative test (FR-S2-020/021, AC-S2-005). |
| Retries create duplicate workflows | Idempotency label + dedup lookup before create; test asserts one workflow (FR-S2-012, AC-S2-003). |
| Plan and apply diverge | Single shared `render_submission()` helper; parity test (FR-S2-030/032). |
| `register-*` templates not yet in Luban CI | Fail closed with a clear, audited "template not found"; tracked as a cross-repo dependency (§7 of the spec). |
| Free-form parameters enable injection/typo risk | Bounded/enumerated schemas; targets resolved server-side from the registry (FR-S2-039, Art. VIII). |
| Backend swap leaks into tool schemas | Protocol unchanged; selection by configuration; no handler branches on backend (FR-S2-010/015). |
