# Spec — S3 Platform bootstrap & readiness

- **Version:** 0.1.0
- **Stage:** S3
- **Status:** Verified
- **Constitution:** [../constitution.md](../../constitution.md)
- **Product spec:** [../product-spec.md](../../product-spec.md)
- **Predecessor:** [S2 spec](../s2-sandbox-writes/spec.md) — Verified

## 1. Stage goal

Make the **platform bring-up** (the one-time, per-organization bootstrap of the
shared infrastructure repositories) observable and triggerable through the **same
governed surface** as everything else, and make project-scoped writes
**self-ordering** so they fail with an actionable precondition instead of a
downstream Git clone error.

Today the bootstrap is reachable only as a raw
`argo submit --from workflowtemplate/luban-infra-setup-template`. Nothing in the
MCP surface says whether the platform has been bootstrapped, so a caller (human
or agent) that submits `setup_project` first fails deep inside
`ci-infra-provision → update-infra-ci-repo` with:

```text
remote: TF200016: The following project does not exist: luban-infra.
fatal: repository '.../luban-infra/_git/luban-infra-ci' not found
```

S3 closes that gap with **two capabilities and one precondition**:

1. a **read-only readiness capability** (`platform_status`) that reports whether
   the infra repositories exist, so callers can self-order, and
2. a **governed bootstrap write** (`bootstrap_platform`) that submits the
   existing `luban-infra-setup-template` through the S2 submission path, and
3. a **fail-fast precondition** on project-scoped writes that turns the opaque
   downstream failure into a clear, machine-readable `PLATFORM_NOT_BOOTSTRAPPED`
   error that names the remedy.

S3 keeps the trigger+observe boundary (Art. III): the server submits a
`WorkflowTemplate` and reads platform state; it never creates the Git project,
repos, or `luban-infra` itself.

## 2. In scope

- A **read-only `platform_status` capability** (resource + read tool) reporting
  whether the platform infra is bootstrapped, from a server-side signal
  (§4.1), with the reporting **source** and confidence made explicit.
- A **governed `bootstrap_platform` write** that submits the existing
  `luban-infra-setup-template` with a bounded parameter set, returning an async
  `Operation` handle and reusing the S2 Argo-backed backend, idempotency, and
  attribution (Art. IV, Art. VIII).
- A **project-write precondition**: `setup_project` (and the other
  project-scoped setup tools) check readiness first and fail fast with
  `PLATFORM_NOT_BOOTSTRAPPED` when the platform is authoritatively *not*
  bootstrapped, naming `bootstrap_platform` as the remedy.
- A **distinct authorization scope** for the bootstrap write
  (`platform:admin`), narrower than routine project writes, enforced through the
  existing coarse guard; the platform RBAC remains the source of truth (Art. II).
- A **new risk tier** (`mutating_infra`) for org-scoped, environment-independent
  bring-up operations — see §10 (constitution impact).
- New machine-readable contracts: a `platform-status` payload schema with a
  Pydantic mirror and contract tests (Art. VII).

## 3. Out of scope

- **Production promotion** (`promote` snd→prd, `mutating_prod`/`destructive`) —
  remains the separate "governed prod" work (§9).
- **Infra *update* verbs** beyond the bring-up bootstrap (`infra update` per
  project/environment) — the project lifecycle already drives these inside
  `luban-project-setup-template`/`namespace-provision-template`; exposing them as
  standalone MCP verbs is not part of S3.
- **Run-time authorization, rate limiting, and per-principal identities.** S3
  keeps the `PolicyDecisionProvider` seam (AllowAll stub); turning policy into
  enforcement remains the "governed prod" stage.
- **Mutating Git from the server.** The bootstrap mutates Git *inside the
  workflow*; the server only submits the template (Art. III).
- **Tearing down / deleting** a bootstrapped platform (no `destructive` verbs).
- **Un-bootstrapping or repairing** a partially-bootstrapped platform beyond what
  re-running the idempotent bootstrap already provides.

## 4. Requirements

### 4.1 Platform readiness (read-only)

- **FR-S3-010** Provide `platform_status`: a **read-only, in-process** capability
  that reports whether the platform infrastructure is bootstrapped
  (`bootstrapped`, `git_organization`, `infra_ci_repo`, `infra_cd_repo`,
  `bootstrapped_at`, `source`, `confidence`). `risk_tier: read_only`,
  `operation_kind: inline`; it performs **no mutation**.
- **FR-S3-011** The readiness **source** is resolved server-side in priority
  order: (a) a platform-maintained **status marker** (a ConfigMap the bootstrap
  writes — §7 cross-repo dependency); (b) a **workflow-history** heuristic
  (has a `luban-infra-setup-template` workflow ever reached `Succeeded`?).
  The chosen source and its confidence (`authoritative` \| `heuristic`) are
  reported in the payload; when neither is conclusive the result is
  `bootstrapped: false`, `confidence: heuristic` — never silently "true".
- **FR-S3-012** `platform_status` output is **bounded and deterministic**
  (sorted, stable), validates against the `platform-status` schema (§4.5), and
  is exposed identically as an MCP **resource** (`luban://platform/status`) and a
  read-only tool.

### 4.2 Platform bootstrap (governed write)

- **FR-S3-020** Provide `bootstrap_platform`: submit the existing
  `luban-infra-setup-template` through the **unchanged** S2 submission path
  (`render_submission()` + `Runtime.backend.submit()`), returning an `Operation`
  handle immediately (Art. IV). The server MUST NOT create the Git project or
  repos itself (Art. III).
- **FR-S3-021** The parameter set is **bounded and enumerated** (Art. VIII):
  `git_organization` (required unless resolvable from identity/config),
  `git_provider` (enum `github | azure | ado`, default from config), and
  `project_name` (fixed default `luban-infra`). No free-form URL, namespace, or
  shell string; every value is resolved server-side.
- **FR-S3-022** `bootstrap_platform` is **idempotent**: a repeat call with the
  same `idempotency_key` returns the same `operation_id` and submits no second
  workflow (Art. VIII), reusing the S2 dedup lookup. The template is itself
  re-runnable.
- **FR-S3-023** `bootstrap_platform` declares full, machine-readable metadata —
  `risk_tier: mutating_infra`, `requires_approval: false` (policy seam),
  `idempotent: true`, `tenant_scoped: false`, `environment_scope: none`,
  `operation_kind: argo_workflow` — and validates against
  `tool-catalog.schema.json` (Art. X).
- **FR-S3-024** `render_plan` and `dry_run: true` produce the **exact** plan the
  apply would submit for `bootstrap_platform` (template reference, resolved
  namespace, resolved parameters, attribution/idempotency labels), byte-identical
  to the S2 helper's output, mutating nothing (product spec §7.2/§7.3).

### 4.3 Project-write precondition (self-ordering)

- **FR-S3-030** Project-scoped setup tools (`setup_project`, and the app/platform
  setup tools whose workflow clones `luban-infra-ci`) MUST perform a **read-only
  readiness check** before submitting, and when readiness is
  `bootstrapped: false` with `confidence: authoritative` (or `heuristic`), MUST
  fail fast with a structured `PLATFORM_NOT_BOOTSTRAPPED` error that (a) names
  the failed precondition, (b) includes the `bootstrap_platform` capability as
  the remedy, and (c) submits **no** workflow.
- **FR-S3-031** The precondition check is **read-only and side-effect free** and
  adds no cluster write. When readiness is `unknown`/`heuristic-true`, the tool
  proceeds (does not over-block) and annotates the audit event with the advisory.
- **FR-S3-032** The precondition result is surfaced in `render_plan`/
  `dry_run` output as a non-fatal `preconditions` block, so a caller can see the
  ordering requirement before applying.

### 4.4 Authorization & least privilege

- **FR-S3-040** `bootstrap_platform` is gated behind a **distinct authorization
  scope** (`platform:admin`) enforced through the existing coarse
  `authorize()` guard — narrower than the project-write scope. It is a coarse,
  fail-fast guard only; platform RBAC remains the source of truth (Art. II).
- **FR-S3-041** The server ServiceAccount gains **no new mutating verbs** beyond
  the S2 submit ClusterRole: the bootstrap is a workflow *submission*, and the
  readiness read only needs `get` on the status ConfigMap (§7). No `secrets`
  access is added (Art. V).
- **FR-S3-042** The server MUST NOT hold the Git token or any provider
  credential; the credential is used **inside the workflow** under
  `luban-ci-sa` (Art. III, Art. V).

### 4.5 Contracts & models

- **FR-S3-050** Define a JSON Schema (draft 2020-12) for the `platform-status`
  payload with a Pydantic mirror and contract tests guarding drift; the
  `Operation` lifecycle contract (`operation.schema.json`) is reused unchanged
  (Art. VII).

### 4.6 Transports

- **FR-S3-051** The readiness resource/tool and the bootstrap write are exposed
  **identically** over the stdio bridge and streamable HTTP, sharing one catalog
  and semantics; the bridge holds no cluster credentials (Art. I, Art. V).

### 4.7 Documentation

- **FR-S3-060** Document the bring-up flow: a reference for `platform_status` and
  `bootstrap_platform`, the `PLATFORM_NOT_BOOTSTRAPPED` error taxonomy and its
  remedy, and the canonical **setup order** (platform → infra bootstrap →
  project → application), aligned with the Luban CI
  `day-0-install` / `getting-started` guides.

## 5. Acceptance criteria

- **AC-S3-001** On a cluster where the platform is **not** bootstrapped,
  `platform_status` reports `bootstrapped: false`.
- **AC-S3-002** `bootstrap_platform` submits a real workflow to the live cluster
  and returns an `Operation` handle; `get_operation` reflects phase transitions
  to a terminal state.
- **AC-S3-003** After a successful bootstrap, `platform_status` reports
  `bootstrapped: true`; the reported source matches how readiness was resolved.
- **AC-S3-004** Calling `setup_project` **before** bootstrap returns
  `PLATFORM_NOT_BOOTSTRAPPED` (naming `bootstrap_platform`) and submits **no**
  workflow; the same call **after** bootstrap proceeds.
- **AC-S3-005** `bootstrap_platform` is denied (and audited) for a caller without
  the `platform:admin` scope.
- **AC-S3-006** The server's ClusterRole gains no mutating verb beyond the S2
  submit verbs and no `secrets` access (RBAC negative test).
- **AC-S3-007** `render_plan` and `dry_run` for `bootstrap_platform` mutate
  nothing and return the same plan the apply would submit; the plan is
  deterministic and carries the `preconditions` block.
- **AC-S3-008** A repeat `bootstrap_platform` with the same `idempotency_key`
  returns the same `operation_id` and submits no second workflow.
- **AC-S3-009** The submitted bootstrap workflow carries the requesting-principal
  attribution labels (`luban.io/requested-by`, `luban.io/on-behalf-of`).
- **AC-S3-010** The `platform-status` payload validates against its schema; every
  S3 invocation produces exactly one audit event and one span, correlated by
  `trace_id` and carrying the `operation_id`.
- **AC-S3-011** Both transports return identical results for the same call and
  caller.

## 6. Constitution compliance

| Article | How S3 honors it | Requirements |
|---|---|---|
| I — One governed surface | Bootstrap write and readiness read flow through the same `Runtime.call()` pipeline; both transports share one catalog | FR-S3-010/020/051 |
| II — Platform is authz source of truth | Distinct `platform:admin` scope is a coarse guard only; RBAC remains truth | FR-S3-040 |
| III — Trigger and observe only | Submits `luban-infra-setup-template`; reads a status marker; never creates the Git project/repos or holds Git credentials | FR-S3-020/042 |
| IV — Async by nature | `bootstrap_platform` returns an `Operation` immediately | FR-S3-020 |
| V — Least privilege | No new mutating verbs; no secrets; bootstrap runs under `luban-ci-sa`; bridge holds no creds | FR-S3-041/042/051 |
| VI — Multi-cluster ready | `target_cluster` carried and resolved server-side on the bootstrap submission | FR-S3-020 |
| VII — Versioned contracts | `platform-status` schema + Pydantic mirror + contract tests | FR-S3-050 |
| VIII — Safe by default | Bounded/enumerated params; idempotency; fail-fast precondition instead of downstream failure; explicit partial failure via the reused backend | FR-S3-021/022/030 |
| IX — Auditable | Audit event + span per invocation carrying the operation id; advisory annotated | FR-S3-031, AC-S3-010 |
| X — Risk-tiered, policy-driven | New `mutating_infra` tier declared; approval stays behind the `PolicyDecisionProvider` seam | FR-S3-023, §10 |

## 7. Assumptions & dependencies

- A reachable Luban CI cluster (the `orbstack` context for local verification)
  with `luban-infra-setup-template` installed in a namespace the server can
  reach, and the server ServiceAccount granted the S2 submit ClusterRole.
- **Cross-repo dependency (Luban CI):** for **authoritative** readiness, the
  infra-setup workflow SHOULD write a status marker on success — a ConfigMap
  (proposed `luban-platform-status` in `luban-ci`) with
  `git_organization`, `infra_ci_repo`, `infra_cd_repo`, `bootstrapped_at`,
  `template_version`. Until it lands, `platform_status` degrades to the
  workflow-history heuristic (`confidence: heuristic`) and the precondition
  (FR-S3-030) treats heuristic-`false` as not bootstrapped.
- **Read RBAC:** the server needs `get` on the status ConfigMap (a read verb,
  added to the S1 read ClusterRole) — no new mutating verb (FR-S3-041).
- `luban-config` remains readable so `git_organization`/`git_provider` defaults
  resolve server-side.

## 8. Resolved decisions

1. **Two capabilities + one precondition.** Readiness is a separate read-only
   capability from the bootstrap write, because the higher-value fix for the
   observed failure is *self-ordering*, not merely exposing the write
   (FR-S3-010/030).
2. **Readiness is observed, not probed.** The server does **not** call the Git
   provider to test repo existence (which would require provider credentials —
   Art. III/V). It reads a platform-maintained marker, with a workflow-history
   heuristic as the fallback (FR-S3-011).
3. **Bootstrap reuses the S2 submission path unchanged.** `bootstrap_platform`
   is another `render_submission()` caller; governance, idempotency, attribution,
   and audit are inherited (FR-S3-020/022/024).
4. **The precondition fails fast, but never over-blocks on `unknown`.** Only an
   authoritative/heuristic `false` blocks; `unknown` proceeds with an advisory
   (FR-S3-030/031).
5. **A new `mutating_infra` risk tier.** Platform bring-up is org-scoped and
   environment-independent, so it does not fit `mutating_snd`/`mutating_prod`;
   see §10 for the required constitution amendment (FR-S3-023).
6. **Bootstrap is `tenant_scoped: false`.** It seeds org-level shared
   infrastructure, not a tenant's resources; the distinct `platform:admin` scope
   gates it instead (FR-S3-023/040).

## 9. Relationship to the product spec & stage numbering

Product spec [§10](../../product-spec.md) currently schedules **S3 — Governed prod**
("Promote→prd, infra verbs, risk tiers + run-time authorization + audit hardening
+ per-principal identity"). The bootstrap work in this document is the
**"infra verbs / bring-up"** subset of that bucket, plus a readiness capability
that the original S3 sketch did not anticipate.

This spec therefore **proposes a re-scope of the delivery stages**:

| Stage | Proposed scope |
|---|---|
| **S2 — Sandbox writes** | *(unchanged, Verified)* |
| **S3 — Platform bootstrap & readiness** | *this document* — readiness + governed bring-up + precondition + `platform:admin` scope. |
| **S3.5 / S4 — Governed prod** | The remainder of the original S3: promote→prd, `mutating_prod`/`destructive`, run-time authorization, rate limiting, per-principal identity, audit hardening. |

This keeps each stage independently verifiable and avoids shipping the entire
"governed prod" scope before the bring-up gap is closed. The product-spec §10
table has been updated accordingly (S3 = bring-up & readiness; the prod remainder
scheduled as S3.5).

## 10. Constitution impact (amendment applied)

Article X originally enumerated the risk tiers as
`read_only | mutating_snd | mutating_prod | destructive`. This stage needs a tier
for **org-scoped, environment-independent bring-up** that is neither ephemeral
sandbox work nor production-environment mutation. The amendment:

> **Article X (amended):** every tool MUST declare a risk tier
> (`read_only | mutating_snd | mutating_infra | mutating_prod | destructive`),
> where `mutating_infra` denotes org-scoped platform bring-up that affects shared
> infrastructure but targets no single environment.

This amendment has been **applied**: [constitution.md](../../constitution.md) is
bumped `0.1.0 → 0.2.0` with a migration note, and product-spec §10 is re-scoped
(§9). **Fallback if the amendment were reverted:** catalogue `bootstrap_platform`
as `mutating_prod` (reusing the existing highest non-destructive tier) and rely
on the `platform:admin` scope for the real gating.

## 11. Open questions

1. **Marker ownership.** Should the status marker be written by the infra-setup
   workflow (recommended, keeps the server credential-free) or maintained by an
   out-of-band operator step?
2. **Marker scope.** Org-wide (`luban-ci`) vs. per-`git_organization` — a single
   org in v1, but the schema should not preclude multiple orgs.
3. **`platform:admin` source.** Keycloak group, an ArgoCD `AppProject` binding,
   or a service-identity attribute (ties into product spec §13 open question 3).
4. **Bootstrap parameter surface.** Whether `project_name` stays fixed at
   `luban-infra` or becomes a bounded, config-derived parameter.
