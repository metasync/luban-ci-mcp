# Spec — S2 Sandbox writes

- **Version:** 0.1.0
- **Stage:** S2
- **Status:** Verified
- **Constitution:** [../constitution.md](../../constitution.md)
- **Product spec:** [../product-spec.md](../../product-spec.md)
- **Predecessor:** [S1 spec](../s1-read-only/spec.md) — Verified

## 1. Stage goal

Turn the read-only surface into a **governed write surface**: the server can
**plan** and then **submit** the sandbox (`snd`) workflows that Luban CI already
encapsulates, returning an asynchronous `Operation` handle and reporting status.

S2 replaces the S0 `MockOperationBackend` with a real, **Argo-backed**
`OperationBackend` behind the **same** `submit / poll / result / cancel`
interface — a backend swap, not a rewrite (product spec §7.1). It adds the
in-process `render-plan` capability (the "plan" half of plan/apply) and the
submit capabilities for the existing setup templates plus the new thin
`register-*` templates, and keeps the server a **trigger + observer**: it submits
`WorkflowTemplate`s and observes results, and never provisions, mutates Git, or
re-implements orchestration (Art. III).

**S2 is sandbox-only.** Every new mutating tool is `risk_tier: mutating_snd` and
targets `snd`. Production promotion, infra verbs, real risk-tier enforcement,
rate limiting, and per-principal identity are deferred to S3 (product spec §10).

## 2. In scope

- An **Argo-backed `OperationBackend`** implementing the existing `submit /
  poll / result / cancel` Protocol against the Kubernetes/Argo API.
- **Async `Operation` handles** for every mutating tool, with lifecycle
  (`submitted | running | succeeded | failed | partial | cancelled`), per-step
  progress, terminal results, and partial-failure reporting (Art. IV, VIII).
- **Attribution + idempotency**: the requesting principal is stamped on the
  submitted workflow and a client `idempotency_key` deduplicates retries to the
  same `Operation` (Art. VIII).
- The **`render-plan`** capability — in-process, read-only, deterministic, no
  mutation and no workflow submission (the "plan" half of plan/apply, product
  spec §7.2/§7.3).
- **Submit capabilities** for the existing setup `WorkflowTemplate`s:
  `luban-project-setup-template`, `luban-python-app-setup-template`,
  `luban-dagster-platform-setup-template`, `luban-dagster-gateway-setup-template`,
  `luban-dagster-code-location-setup-template`, and the dbt/StarRocks code-location
  variant.
- **`register_location` / `register_platform`** — submit the **new thin
  `register-*` `WorkflowTemplate`s** (added to Luban CI) that mutate the GitOps
  registry; the server performs **no CLI shell-out** (Art. III).
- **Least-privilege workflow-submit RBAC** for the server ServiceAccount: create/
  get/list/watch on `workflows` in the allowlisted Luban CI namespace(s), and
  get on the `workflowtemplates` it references.
- **Cluster + namespace resolution** for every submission, server-side from the
  target/environment and configuration — never from a raw caller argument
  (Art. VI, Art. VIII).
- New machine-readable contracts for the plan payload, with Pydantic mirrors and
  contract tests (Art. VII).

## 3. Out of scope

- **Production / promotion.** `promote` (snd→prd), `mutating_prod`, and
  `destructive` tools are S3 (product spec §10).
- **Infra verbs.** `infra init` / `infra update` are S3.
- **Real risk-tier enforcement, approval, and rate limiting.** S2 declares risk
  tiers and keeps the `PolicyDecisionProvider` seam (AllowAll stub), but
  run-time authorization, approval, and rate limiting are S3 (Art. X).
- **Per-principal platform identities / impersonation.** S2 submits under the
  server identity and records attribution; distinct agent identities and token
  forwarding are S3.
- **Build operations.** The webhook/dispatcher build path (product spec §7.4) is
  not part of S2.
- **Multi-cluster execution** beyond carrying the `target_cluster` dimension
  (S4).
- **AIOps tool-gateway / mcp-broker registration** (S5).
- **Mutating Git from the server.** `register-*` mutate Git *inside the
  workflow*; the server only submits the template (Art. III).

## 4. Requirements

### 4.1 Operation backend (Argo-backed)

- **FR-S2-010** Implement an Argo-backed `OperationBackend` that satisfies the
  **existing** `submit / poll / result / cancel` Protocol — no tool schema or
  `Runtime.call()` pipeline change (product spec §7.1, Art. IV).
- **FR-S2-011** Map the Argo workflow lifecycle onto `Operation.phase` and
  `OperationStep`s: pending/queued → `submitted`; running → `running`;
  succeeded → `succeeded`; failed/error → `failed`; a workflow that terminated
  with some steps failed → `partial`; a terminated/deleted workflow →
  `cancelled`. Populate per-step phases from workflow node status and set
  `links.workflow_url` / `links.logs_url` from configuration.
- **FR-S2-012** On `submit`, stamp the requested `WorkflowTemplate` with the
  requesting principal (`luban.io/requested-by`, `luban.io/on-behalf-of`) and an
  idempotency label derived from the client `idempotency_key`, so a retry returns
  the same `Operation` and submits no second workflow (Art. VIII).
- **FR-S2-013** Resolve the **submission namespace server-side** from the target
  environment plus configuration; a caller-supplied namespace is not accepted
  (Art. VIII).
- **FR-S2-014** `cancel` maps to workflow termination; `result` returns the
  terminal `Operation` with per-step outcomes and any partial-failure detail
  (Art. VIII).
- **FR-S2-015** The backend is **selected by configuration** so tests and local
  runs retain the mock backend; no handler branches on which backend is live.

### 4.2 Authorization & least privilege

- **FR-S2-020** Grant the server ServiceAccount the **minimum** write verbs to
  submit, observe, and (where granted) terminate workflows in the allowlisted
  Luban CI namespace(s): `create`/`get`/`list`/`watch` on
  `argoproj.io/workflows`, plus `get` on the referenced `workflowtemplates`; the
  ClusterRole MUST NOT grant `secrets` access or mutating verbs on resources
  beyond this (Art. V).
- **FR-S2-021** The server MUST NOT run as, or hold the credentials of, the
  workflow's own ServiceAccount (`luban-ci-sa`); workflows execute under their
  own identity (Art. III, Art. V).
- **FR-S2-022** Preserve the coarse `authorize()` guard (tenant/environment/
  cluster scope); the platform RBAC remains the source of truth (Art. II).

### 4.3 In-process render-plan

- **FR-S2-030** Provide `render_plan`: given a target plus a template type and
  its bounded parameters, return the **exact** workflow submission the server
  would perform (template reference, namespace, resolved parameters,
  attribution/idempotency labels) — computed **in-process** and **read-only**: it
  **mutates nothing and submits no workflow** (the target cluster is resolved via
  a read-only cluster-map lookup) (`operation_kind: inline`, `risk_tier:
  read_only`) (product spec §7.2/§7.3).
- **FR-S2-031** `render_plan` is **deterministic**: identical inputs yield
  byte-identical plans (sorted, stable output).
- **FR-S2-032** A mutating tool invoked with `dry_run: true` returns the **same**
  plan object that `render_plan` returns for the same inputs, and submits
  nothing (product spec §7.3; `tool-invocation.schema.json` `dry_run`).

### 4.4 Submit capabilities (sandbox)

- **FR-S2-033** `setup_project` — submit `luban-project-setup-template` with a
  bounded parameter set derived from the target/registry (project name,
  environments, git organization/provider, admin/developer groups,
  registry visibility). `risk_tier: mutating_snd`, `operation_kind:
  argo_workflow`, `idempotent: true`, `tenant_scoped: true`.
- **FR-S2-034** `setup_python_app` — submit `luban-python-app-setup-template`.
- **FR-S2-035** `setup_dagster_platform` — submit
  `luban-dagster-platform-setup-template`.
- **FR-S2-036** `setup_dagster_gateway` — submit
  `luban-dagster-gateway-setup-template`.
- **FR-S2-037** `setup_dagster_code_location` and the dbt/StarRocks variant —
  submit `luban-dagster-code-location-setup-template` /
  `luban-dagster-dbt-starrocks-code-location-setup-template`.
- **FR-S2-038** `register_location` / `register_platform` — submit the **new
  thin `register-*` `WorkflowTemplate`s** that mutate the GitOps registry
  (platform `dagster-workspace` / gateway `registry.json`). The server MUST NOT
  shell out; the mutation happens inside the workflow (product spec §7.2,
  Art. III).
- **FR-S2-039** Every mutating tool's `arg_schema` is **bounded and enumerated**
  — no free-form repository URL, no arbitrary namespace, no shell string; targets
  and derived parameters are resolved server-side from the registry/identity
  (Art. VIII).
- **FR-S2-040** Every mutating tool returns an `Operation` handle **immediately**
  (Art. IV); the response envelope is `{accepted: true, operation: …}`.
- **FR-S2-041** Every mutating tool declares the full machine-readable metadata
  — `risk_tier`, `requires_approval`, `idempotent`, `tenant_scoped`,
  `environment_scope`, `operation_kind` — and validates against
  `tool-catalog.schema.json` (Art. X).

### 4.5 Async status & observability of operations

- **FR-S2-050** A submitted operation is retrievable by id via the existing
  `get_operation` capability, returning live phase, per-step progress, and
  links; tenant scope is enforced on the operation's target (Art. I, Art. IV).
- **FR-S2-060** Every mutating invocation emits exactly one audit event and one
  OpenTelemetry span, correlated by `trace_id` and carrying the resulting
  `operation_id`, reusing the S0 pipeline (Art. IX). Deletions/terminations and
  partial failures are recorded.

### 4.6 Contracts & models

- **FR-S2-070** Define a JSON Schema (draft 2020-12) for the `render-plan`
  payload with a Pydantic mirror and contract tests guarding drift; the
  `Operation` lifecycle contract (`operation.schema.json`) is reused unchanged
  (Art. VII).

### 4.7 Transports

- **FR-S2-071** The write surface is exposed identically over the stdio bridge
  and streamable HTTP, sharing one catalog and semantics; the bridge holds no
  cluster credentials (it forwards to the remote server) (Art. I, Art. V).

### 4.8 Documentation

- **FR-S2-080** Document the write surface for both consumer classes: an
  architecture note on the trigger+observe boundary and the Argo-backed backend,
  a reference of the write capabilities and their template-parameter mapping, a
  guide for the plan/apply (`render_plan` + `dry_run`) flow, and the stage's
  changelog/README status.

## 5. Acceptance criteria

- **AC-S2-001** A setup tool submits a real workflow to the live cluster and
  returns an `Operation` handle; `get_operation` reflects phase transitions to a
  terminal state.
- **AC-S2-002** The submitted workflow carries the requesting-principal
  attribution labels (`luban.io/requested-by`, `luban.io/on-behalf-of`).
- **AC-S2-003** An `idempotency_key` deduplicates: a retry returns the same
  `operation_id` and submits no second workflow.
- **AC-S2-004** `render_plan` and `dry_run` mutate nothing and return the same
  plan the apply would submit; the plan is deterministic.
- **AC-S2-005** The ClusterRole grants no more than the workflow-submit verbs
  required and no access to `secrets` (RBAC negative test).
- **AC-S2-006** A caller scoped to project X cannot submit for project Y; the
  attempt is denied and audited.
- **AC-S2-007** No write capability performs a shell-out; `register_*` submits a
  `WorkflowTemplate` and the Git mutation happens inside the workflow.
- **AC-S2-008** Every mutating invocation produces exactly one audit event and
  one span, correlated by `trace_id` and carrying the `operation_id`.
- **AC-S2-009** All new payloads validate against the shared contracts.
- **AC-S2-010** Both transports return identical results for the same mutating
  call and caller.
- **AC-S2-011** The server does not run as, or hold credentials for, the
  workflow's ServiceAccount (`luban-ci-sa`).

## 6. Constitution compliance

| Article | How S2 honors it | Requirements |
|---|---|---|
| I — One governed surface | Writes flow through the same `Runtime.call()` pipeline; both transports share one catalog | FR-S2-050/071 |
| II — Platform is authz source of truth | Coarse scope guard retained; submit RBAC delegated to the platform | FR-S2-022 |
| III — Trigger and observe only | Submits `WorkflowTemplate`s; no server-side provisioning or Git mutation; no shell-outs | FR-S2-021/038, AC-S2-007/011 |
| IV — Async by nature | Every mutating tool returns an `Operation`; lifecycle + partial failure modeled | FR-S2-010/011/040/050 |
| V — Least privilege | Minimal submit ClusterRole; no secrets; workflows run under their own SA; bridge holds no creds | FR-S2-020/021/071 |
| VI — Multi-cluster ready | `target_cluster` carried and resolved server-side on every submission | FR-S2-013 |
| VII — Versioned contracts | `render-plan` schema + Pydantic mirror + contract tests; reuses the `Operation` contract | FR-S2-070 |
| VIII — Safe by default | Bounded/enumerated args; server-resolved namespace; idempotency; explicit partial failure | FR-S2-012/013/038/039 |
| IX — Auditable | Audit event + span per write, carrying the operation id | FR-S2-060 |
| X — Risk-tiered, policy-driven | Every write declares `mutating_snd`; approval stays behind `PolicyDecisionProvider` | FR-S2-041 |

## 7. Assumptions & dependencies

- A reachable Luban CI cluster (the `orbstack` context for local verification)
  with the setup `WorkflowTemplate`s installed in a namespace the server can
  reach.
- The server ServiceAccount is granted the S2 submit ClusterRole by this stage's
  deploy overlay (extending the S1 read ClusterRole).
- `luban-config` (and the app-type ConfigMaps) remain readable, so plan
  parameters and cluster/namespace resolution stay server-side.
- **Cross-repo dependency:** the new thin `register-location` /
  `register-platform` `WorkflowTemplate`s must be added to **Luban CI**
  (`luban-ci/manifests/workflows`). S2 depends on these templates existing;
  until they land, `register_*` plans render but submission fails closed with a
  clear, audited "template not found" error (mirroring the S1 error taxonomy).

## 8. Resolved decisions

1. **`render-plan` is in-process and read-only.** The "plan" half of plan/apply
   is computed inside the server with no mutation and no workflow submission (the
   target cluster is resolved via a read-only cluster-map lookup), catalogued as
   a `resource` with `operation_kind: inline`; `dry_run: true` on a mutating tool
   reuses the same computation (product spec §7.2/§7.3, FR-S2-030/032).
2. **`register-*` are new thin `WorkflowTemplate`s, not CLI shell-outs.** They
   mutate the GitOps registry *inside the workflow*; the server only submits the
   template — preserving Art. III and avoiding free-form Git parameters
   (FR-S2-038).
3. **Backend swap, not rewrite.** The `OperationBackend` Protocol is unchanged;
   the Argo-backed implementation is added and selected by configuration, with
   the mock retained for tests (FR-S2-010/015).
4. **Namespace and cluster are resolved server-side** from the target
   environment and configuration; a caller-supplied namespace is rejected
   (FR-S2-013).
5. **S2 is sandbox-scoped.** Default risk tier is `mutating_snd`; production
   promotion, `mutating_prod`/`destructive`, real policy enforcement, rate
   limiting, and per-principal identities are S3 (product spec §10).
6. **Idempotency via a workflow label + dedup lookup.** The client
   `idempotency_key` becomes a label; a repeat submit with the same key finds
   and returns the existing `Operation` instead of creating a second workflow
   (FR-S2-012, AC-S2-003).
