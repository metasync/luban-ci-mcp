# Spec — S3.5 Governed prod

- **Version:** 0.1.0
- **Stage:** S3.5
- **Status:** Verified
- **Constitution:** [../constitution.md](../../constitution.md)
- **Product spec:** [../product-spec.md](../../product-spec.md)
- **Predecessor:** [S3 spec](../s3-platform-bootstrap/spec.md) — Verified

## 1. Stage goal

Complete the **production-facing half** that S2 and S3 deferred: make the
production promotion verb reachable, and turn the risk-tier / policy /
rate-limit / identity metadata that earlier stages *declared* into behaviour the
runtime actually **enforces** — before a `prd`-scoped workflow can be submitted.

S2 shipped the governed write path but is **sandbox-only** (`mutating_snd`).
S3 added the governed bring-up and the `mutating_infra` tier but left
`PolicyDecisionProvider` an `AllowAllPolicy` stub and never enforced a declared
tier, an environment grant, or a rate limit. As a result:

- `promote` (snd→prd) is **not reachable** through the governed surface at all,
  even though `luban-ci` already publishes the `luban-promotion-template`, and
- any future `mutating_prod`/`destructive` capability would be **ungoverned**:
  the metadata exists (`risk_tier`, `requires_approval`, `environment_scope`)
  but nothing consumes it beyond the coarse tenant/environment/cluster guard.

S3.5 closes both gaps with **one new capability and four enforcement concerns**:

1. a **`promote` write** (snd→prd) that submits the existing
   `luban-promotion-template` through the **unchanged** S2 submission path,
2. **risk-tier enforcement** — a declared `mutating_prod`/`destructive` tier is
   checked in the runtime, not merely reported,
3. a **run-time authorization** `PolicyDecisionProvider` (replacing the
   allow-all stub) with a declarative, config-driven provider,
4. **per-principal rate limiting** on writes, and
5. **per-principal identity + audit hardening** so every allow/deny/rate-limit
   decision is attributable, correlated, and recorded exactly once.

All of it flows through the **same** `Runtime.call()` pipeline (Art. I); no
handler branches on policy, tier, or limits.

## 2. In scope

- A **`promote` write capability**: submit `luban-promotion-template` (the
  existing `luban-promotion-workflow-template`, entrypoint
  `promote-snd-to-prd`) with a bounded parameter set, returning an async
  `Operation` and reusing the S2 backend, idempotency, and attribution
  (Art. IV, Art. VIII).
- **Risk-tier enforcement**: the runtime enforces the semantics of the declared
  tier — `mutating_prod` and `destructive` require the corresponding
  environment grant, and `destructive` is **fail-closed** (denied unless policy
  explicitly allows it).
- A **config-driven `PolicyDecisionProvider`** (`local-config`) returning
  `allow | deny | require_approval` per (principal kind, risk tier,
  environment, tool) from a declarative policy document, wired into the single
  `Runtime.call()` pipeline; `require_approval` is surfaced as a
  denial-with-reason until an approval path exists (S5).
- **Per-principal, per-tool rate limiting** on writes, enforced before submit;
  exceeding the limit denies the call with a structured reason and submits **no**
  workflow (constitution Art. VIII).
- **Per-principal identity**: each agent is a distinct service principal
  (`agent:<name>`), and attribution labels (`luban.io/requested-by`,
  `luban.io/on-behalf-of`) are **mandatory** on every submission and audited.
- **Audit hardening**: exactly one audit event per invocation covering
  `allow` / `deny` / `require_approval` / `rate_limited`, carrying the risk tier,
  the policy provenance (provider + matched rule), an arguments digest, and the
  trace id; denials and rate-limits are audited with a machine-readable reason.
- New/extended machine-readable contracts: the audit-event payload gains policy
  provenance and a rate-limit reason, with Pydantic mirrors and contract tests
  (Art. VII).

## 3. Out of scope

- **Multi-cluster.** The `target_cluster` dimension is already carried; making
  more than one cluster live is S4.
- **Externalizing policy to the AIOps `policy-center`.** S3.5 ships the
  `PolicyDecisionProvider` seam and a **local-config** provider only; delegating
  to `policy-center` is S5.
- **A manual approval queue / interactive approval UI.** Approval is a *policy
  outcome* here; a `require_approval` decision is surfaced as a denial-with-reason
  in v1 (product spec §8, §13 open question 2).
- **Infra verbs and platform bring-up** — owned by S3.
- **Build operations** (webhook/dispatcher path).
- **A shared cluster-wide mutating verb.** No new mutating RBAC verb is added;
  promotion runs inside the workflow under the template's own ServiceAccount
  (Art. III, Art. V).
- **ArgoCD rollback / app-teardown verbs.** No additional `destructive` *verbs*
  ship in S3.5 — the tier is enforced, but the only new verb is `promote`.

## 4. Requirements

### 4.1 Prod promotion (`promote`, governed write)

- **FR-S3.5-010** Provide `promote`: submit the existing
  `luban-promotion-template` through the **unchanged** S2 submission path
  (`render_submission()` + `Runtime.backend.submit()`), returning an `Operation`
  handle immediately (Art. IV). The server MUST NOT mutate Git or re-implement
  promotion (Art. III).
- **FR-S3.5-011** The parameter set is **bounded and enumerated** (Art. VIII):
  `project_name` (required; tenant-scoped) and `app_name` (required), with
  `git_organization` / `git_provider` resolved server-side (provider enum
  `github | azure | ado`). No free-form URL, namespace, or shell string.
- **FR-S3.5-012** `promote` targets **`prd`**: the effective
  `Target.environment` is `prd`, and the caller MUST hold a `prd` environment
  grant; a caller without it is **denied** and audited, and no workflow is
  submitted (Art. II coarse guard, Art. VIII).
- **FR-S3.5-013** `promote` declares full, machine-readable metadata —
  `risk_tier: mutating_prod`, `requires_approval` (policy-decided),
  `idempotent: true`, `tenant_scoped: true`, `environment_scope: prd`,
  `operation_kind: argo_workflow` — and validates against
  `tool-catalog.schema.json` (Art. X).
- **FR-S3.5-014** `promote` is **idempotent** (reuses the S2 key→label dedup:
  a repeat key returns the same `operation_id` and submits no second workflow)
  and stamps `luban.io/requested-by` / `luban.io/on-behalf-of` on the submission
  (Art. VIII).
- **FR-S3.5-015** `render_plan`/`dry_run` produce the **exact** plan the apply
  would submit for `promote` and mutate nothing — byte-identical to the S2
  helper's output (product spec §7.2).

### 4.2 Risk-tier enforcement

- **FR-S3.5-020** The runtime MUST **enforce** a declared risk tier, not merely
  report it: a tool declaring `mutating_prod` or `destructive` MUST NOT be
  submitted unless the caller holds the corresponding `prd` environment grant;
  `destructive` is **fail-closed** (denied by default unless policy explicitly
  allows it for the principal/tool).
- **FR-S3.5-021** Tier enforcement happens in the **single** `Runtime.call()`
  pipeline (Art. I) — never inside an individual handler — so a new tool cannot
  bypass it by omission.

### 4.3 Run-time authorization (policy provider)

- **FR-S3.5-030** Replace the `AllowAllPolicy` stub with a **config-driven**
  `PolicyDecisionProvider` (`local-config`) that evaluates a declarative policy
  document and returns `allow | deny | require_approval` per (principal kind,
  risk tier, environment, tool). The provider is selected server-side by
  configuration; the seam and interface are unchanged.
- **FR-S3.5-031** The decision's **provenance** — the provider name and the
  matched rule id — MUST be carried on the audit event; `require_approval` is
  surfaced to the caller as a denial-with-reason until an approval path exists
  (S5).
- **FR-S3.5-032** Policy evaluation MUST happen in the single `Runtime.call()`
  pipeline (Art. I); no handler branches on a policy outcome.
- **FR-S3.5-033** The platform (Kubernetes / Argo RBAC) remains the **source of
  truth** for authorization (Art. II): the provider is a coarse, fail-closed
  guard for good error messages and pre-submission ordering, not a replacement.

### 4.4 Per-principal rate limiting

- **FR-S3.5-040** The runtime MUST enforce **per-principal, per-tool** rate
  limits on writes before submitting; exceeding a limit MUST **deny** the call
  with a structured, machine-readable reason and submit **no** workflow
  (Art. VIII).
- **FR-S3.5-041** Limits are **configuration-driven** (window + maximum) with
  safe defaults; write tiers (`mutating_snd | mutating_infra | mutating_prod |
  destructive`) are limited; read-only invocations are not throttled by this
  mechanism.
- **FR-S3.5-042** Rate limiting is **deterministic and testable** — an
  injectable clock and counter store — and is applied uniformly in the pipeline
  (Art. I).

### 4.5 Per-principal identity & attribution

- **FR-S3.5-050** Each agent authenticates as a **distinct service principal**
  (`agent:<name>`); no shared broad credential. Identity resolution preserves
  `agent_id` and `on_behalf_of`, and a principal is rate-limited and revoked
  independently (Art. V).
- **FR-S3.5-051** Attribution labels (`luban.io/requested-by`,
  `luban.io/on-behalf-of`) are **mandatory** on every submission and recorded on
  the audit event; a submission that would lack attribution MUST be refused
  rather than submitted anonymously (Art. IX).

### 4.6 Audit hardening

- **FR-S3.5-060** Every invocation emits **exactly one** audit event covering
  all outcomes (`allow`, `deny`, `require_approval`, `rate_limited`),
  carrying `risk_tier`, the `decision` (with provenance), `arguments_digest`,
  `trace_id`, and `result_status`; denials and rate-limits carry a
  machine-readable `reason`.
- **FR-S3.5-061** The server MUST NOT write secrets or credentials to the audit
  trail — only a digest of the arguments (Art. V).
- **FR-S3.5-062** Operationally correlated events include `operation_id`;
  policy/rate-limit denials (no workflow submitted) carry no `operation_id`.

### 4.7 Contracts & models

- **FR-S3.5-070** Extend the versioned JSON Schemas and their Pydantic mirrors
  for the new fields (policy provenance on `Decision`, a rate-limit reason /
  result status), with contract tests guarding drift; the `Operation` lifecycle
  contract is reused unchanged (Art. VII).

### 4.8 Transports

- **FR-S3.5-071** All new behaviour (promotion, enforcement, policy, rate
  limiting) is exposed **identically** over the stdio bridge and streamable
  HTTP, sharing one catalog and semantics; the bridge holds no cluster
  credentials and no policy/rate state (Art. I, Art. V).

### 4.9 Documentation

- **FR-S3.5-080** Document production promotion (a guide/runbook), the policy
  provider and its rule shape, the rate-limit configuration, and the
  risk-tier enforcement semantics, aligned with the Luban CI promotion path.

## 5. Acceptance criteria

- **AC-S3.5-001** `promote` submits a real `luban-promotion-template` workflow to
  the live cluster and returns an `Operation`; `get_operation` reflects phase
  transitions to a terminal state.
- **AC-S3.5-002** A caller **without** a `prd` environment grant is denied and
  audited, and **no** workflow is submitted.
- **AC-S3.5-003** A `destructive`-tier tool is **denied by default**
  (fail-closed) unless policy explicitly allows it.
- **AC-S3.5-004** Exceeding the rate limit denies the call with a structured
  reason, submits no workflow, and emits exactly one audit event.
- **AC-S3.5-005** A `require_approval` decision is surfaced as a
  denial-with-reason and audited (no approval workflow in v1).
- **AC-S3.5-006** Every invocation (allow / deny / require_approval /
  rate-limited) produces **exactly one** audit event; denials carry the policy
  provenance (provider + matched rule) and reason.
- **AC-S3.5-007** Two distinct agent principals are authenticated, attributed,
  and rate-limited **independently**; each submission carries its own
  `requested-by` / `on-behalf-of`.
- **AC-S3.5-008** `render_plan`/`dry_run` for `promote` mutate nothing and equal
  the applied plan; the plan is deterministic.
- **AC-S3.5-009** A repeat `promote` with the same `idempotency_key` returns the
  same `operation_id` and submits no second workflow.
- **AC-S3.5-010** Both transports return identical results for the same call and
  caller; the bridge holds no credential.
- **AC-S3.5-011** The server's ClusterRole gains **no** mutating verb beyond the
  S2/S3 set and no `secrets` access; the promotion executes under the template's
  own ServiceAccount (RBAC negative test).

## 6. Constitution compliance

| Article | How S3.5 honors it | Requirements |
|---|---|---|
| I — One governed surface | Promotion + all enforcement flow through the single `Runtime.call()` pipeline; both transports share one catalog | FR-S3.5-021/032/071 |
| II — Platform is authz source of truth | The policy provider and tier checks are coarse, fail-closed guards; RBAC remains the truth | FR-S3.5-012/033 |
| III — Trigger and observe only | Submits `luban-promotion-template`; never mutates Git or re-implements promotion | FR-S3.5-010 |
| IV — Async by nature | `promote` returns an `Operation` immediately | FR-S3.5-010 |
| V — Least privilege | Per-agent principals; no shared credential; no new mutating RBAC verbs; no secrets; audit carries only a digest | FR-S3.5-050/061/011, AC-S3.5-011 |
| VI — Multi-cluster ready | `target_cluster` carried and resolved server-side on the promotion submission | FR-S3.5-010 |
| VII — Versioned contracts | Audit-event / catalog schemas + Pydantic mirrors + contract tests extended | FR-S3.5-070 |
| VIII — Safe by default | Bounded params; idempotency; **enforced** rate limiting; fail-closed denial instead of an ungoverned prod submit | FR-S3.5-011/014/020/040 |
| IX — Auditable | Exactly one audit event per invocation with provenance, digest, trace, and operation correlation; mandatory attribution | FR-S3.5-051/060/062 |
| X — Risk-tiered, policy-driven | Declared tiers are **enforced**; decisions flow through the `PolicyDecisionProvider`, never hardcoded in a tool | FR-S3.5-020/030/032 |

## 7. Assumptions & dependencies

- A reachable Luban CI cluster (the `orbstack` context for local verification)
  with `luban-promotion-template` installed and reachable. The template is a
  `ClusterWorkflowTemplate` (entrypoint `promote-snd-to-prd`, ServiceAccount
  `workflow-runner`) taking `project_name`, `app_name`, `git_organization`,
  `git_provider`; it uses the `*-creds` secrets **inside the workflow** — the
  server never holds them (Art. III, Art. V).
- An OIDC/identity provider (Keycloak) issuing per-principal tokens whose
  `luban_*` claims (`luban_roles`, `luban_tenants`, `luban_environments`,
  `luban_clusters`, `agent_*`) the server normalizes into an `IdentityContext`
  (already modelled in `identity-context.schema.json`).
- A committed, config-referenced **policy document** and the
  `LUBAN_CI_MCP_*` rate-limit settings are available to the server (server-side
  configuration only — never caller-supplied, Art. VIII).
- The rate-limit counter store is **in-process** for single-replica v1; a shared
  store is an open question (§11) for multi-replica deployments.

## 8. Resolved decisions

1. **Ship the seam, not an engine.** S3.5 replaces `AllowAllPolicy` with a
   **local-config** provider that evaluates a declarative document; integrating
   the AIOps `policy-center` is S5 (FR-S3.5-030).
2. **`require_approval` is a denial-with-reason in v1.** There is no approval
   queue yet, so a `require_approval` outcome blocks the submit and is audited;
   the seam lets an approval path attach later without re-architecture
   (FR-S3.5-031; product spec §8).
3. **Enforcement lives in the one pipeline.** Tier checks, policy, and rate
   limiting are applied centrally so no new tool can bypass them
   (FR-S3.5-021/032/042).
4. **`destructive` is fail-closed.** The tier is enforced (deny unless explicitly
   allowed) even though no `destructive` verb ships in S3.5 — the only new verb
   is `promote` (`mutating_prod`) (FR-S3.5-020).
5. **Promotion reuses the S2 submission path unchanged.** `promote` is another
   `render_submission()` caller; idempotency, attribution, and audit are
   inherited (FR-S3.5-010/014).
6. **Rate limiting is per-principal + per-tool, in-process, writes-only.** Safe
   defaults; reads are not throttled by this mechanism (FR-S3.5-040/041).

## 9. Relationship to the product spec & stage numbering

This stage is the **completion of the original "S3 — Governed prod"** bucket.
The S3 stage ([spec §9](../s3-platform-bootstrap/spec.md)) re-scoped the
delivery so that bring-up & readiness shipped first; S3.5 delivers the remainder
that the product spec §10 and S2/S3 specs deferred:

> **S3.5 — Governed prod** | promote→prd, `mutating_prod`/`destructive`,
> run-time authorization, rate limiting, per-principal identity, audit hardening.

The product-spec §10 table already schedules S3.5; S4 (multi-cluster) and S5
(AIOps integration / `policy-center`) remain after it.

## 10. Constitution impact

**None.** The five-value risk-tier enum (`read_only | mutating_snd |
mutating_infra | mutating_prod | destructive`) was added in constitution
`0.2.0` by S3, and Article X already requires decisions to flow through a
pluggable `PolicyDecisionProvider` while Article VIII already requires writes to
be "idempotent or deduplicated **and rate-limited**". S3.5 does not amend the
constitution — it is the stage that **enforces** what the constitution already
mandates. No migration note or version bump is required.

## 11. Open questions (resolved at review)

1. **Rate-limit store — in-process (v1).** A single-replica in-process counter
   store is sufficient; a shared store is deferred to the multi-replica era.
2. **Policy document — a committed, config-referenced file.** Reviewable and
   version-controlled; a ConfigMap/CRD or hot-reload is deferred.
3. **Promotion target surface — a bounded caller parameter.** `project_name`
   stays a caller-supplied value validated server-side against the caller's
   tenant grants (S2-style). The fixed `luban-infra` name is **bootstrap-only**
   (S3) and does not apply to `promote`.
4. **Approval path — deferred to S5.** v1 surfaces `require_approval` as a
   denial-with-reason; a real approver/queue lands with the AIOps
   `policy-center` integration (S5).
5. **Read throttling — none in S3.5.** Writes are rate-limited; reads are not
   throttled by this mechanism (may be revisited for noisy agents).
