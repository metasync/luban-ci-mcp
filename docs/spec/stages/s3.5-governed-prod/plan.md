# Plan — S3.5 Governed prod

- **Version:** 0.1.0
- **Stage:** S3.5
- **Spec:** [spec.md](spec.md)
- **Status:** Verified

## 1. Approach

S2 proved the governed write path and S3 proved a governed, org-scoped bring-up.
Both left **policy, tier, and rate metadata declarative only**: nothing consumed
`risk_tier` beyond reporting it, `PolicyDecisionProvider` was an `AllowAllPolicy`
stub, and no limit applied. S3.5 adds **no new governance path** — it adds one
production verb (`promote`) and *activates* the governance seams that already
exist in `Runtime.call()`.

The work splits into five concerns:

1. **Trigger.** `promote` submits the existing `luban-promotion-template` through
   the **unchanged** S2 submission path (`render_submission()` +
   `Runtime.backend.submit()`), inheriting idempotency, attribution, and audit
   (Art. III, Art. IV).
2. **Enforce the tier.** The runtime rejects a `mutating_prod`/`destructive`
   submission without the matching environment grant, and treats `destructive`
   as fail-closed — turning a declared tier into a gate.
3. **Decide.** A **local-config** `PolicyDecisionProvider` replaces the allow-all
   stub and returns `allow | deny | require_approval` from a declarative
   document, with the matched rule recorded on the audit event.
4. **Limit.** A per-principal, per-tool rate limiter guards writes *before*
   submit, with a structured denial on exceed.
5. **Attribute & audit.** Per-agent identities and mandatory attribution labels,
   plus an audit event that is emitted exactly once per invocation and carries
   the decision provenance, the risk tier, a digest, and the trace id.

All five run inside the single `Runtime.call()` pipeline (Art. I) so a new tool
cannot opt out by omission.

## 2. Technology choices

| Concern | Choice | Rationale |
|---|---|---|
| Language / build | Python 3.12, `uv`, `hatchling` | Continuity with S0–S3. |
| Promotion submission | Existing `render_submission()` + `Runtime.backend.submit()` | No new code path; governance/idempotency inherited (FR-S3.5-010). |
| Risk-tier enforcement | A central tier check in `Runtime.call()` / `authorize()` | One place; no handler branches (FR-S3.5-020/021). |
| Policy provider | A `local-config` implementation of the existing `PolicyDecisionProvider` | Seam already exists; `policy-center` is S5 (FR-S3.5-030). |
| Policy document | A committed, config-referenced declarative file (rules → outcome) | Reviewable, version-controlled, no new infra (§11 Q2). |
| Rate limiting | In-process token-bucket/counter per (principal, tool), injectable clock | Deterministic, testable, single-replica v1 (FR-S3.5-040/042). |
| Identity | Existing Keycloak token → `IdentityContext`; per-agent `agent:<name>` | Already modelled (`identity-context.schema.json`) (FR-S3.5-050). |
| Audit | Extend `audit-event.schema.json` + Pydantic mirror; one emit per call | Contract-first hardening (FR-S3.5-060/070). |
| Testing | Unit tests against a fake client + one live-cluster acceptance | Deterministic CI; one real-cluster proof for AC-S3.5-001/002. |

## 3. Design

### 3.1 Promotion capability (`promote`)

A thin handler that (a) builds a bounded parameter set (`project_name`,
`app_name`, server-resolved `git_organization`/`git_provider`), (b) builds the
submission via the **shared** `render_submission()`, and (c) calls
`Runtime.backend.submit(...)` (FR-S3.5-010/011). `promote` is a
`WRITE_SPECS` entry whose template is `luban-promotion-template`; the effective
`Target.environment` is `prd`, so the existing `authorize()` environment-grant
check and the new tier check both apply before submit (FR-S3.5-012/020).
Idempotency reuses the S2 label + dedup lookup; `render_plan` and `dry_run`
return the same plan (FR-S3.5-014/015). Catalogue metadata:
`risk_tier: mutating_prod`, `tenant_scoped: true`, `environment_scope: prd`,
`idempotent: true`, `operation_kind: argo_workflow` (FR-S3.5-013).

### 3.2 Risk-tier enforcement

A single central guard maps a tier to its precondition: `mutating_prod` and
`destructive` require the caller's `environments` to include `prd`; `destructive`
additionally requires an explicit policy allow (fail-closed otherwise). The guard
lives beside the existing `authorize()` call inside `Runtime.call()` so it runs
for every tool, before any handler (FR-S3.5-020/021, Art. I).

### 3.3 Policy provider (`local-config`)

```text
PolicyDecisionProvider (interface, unchanged)
        ▲
        │ implements
LocalConfigPolicy  ── reads ──▶  policy document (rules: match → outcome)
```

The document matches on (principal kind, risk tier, environment, tool) and yields
`allow | deny | require_approval`. The provider name and matched rule id are
returned in the `PolicyDecision` and carried onto the audit event
(FR-S3.5-030/031/033). `require_approval` is surfaced as a denial-with-reason
until an approval path (S5) exists. The provider is selected in
`build_runtime()` by configuration, mirroring how the backend is selected — no
handler branches on it (FR-S3.5-032).

### 3.4 Rate limiting

A per-(principal, tool) limiter is consulted in the pipeline **before** the
handler runs for write tiers. On exceed it denies with a structured reason and
records the outcome as `rate_limited`; no workflow is submitted
(FR-S3.5-040/041). The clock and counter store are injectable so tests are
deterministic (FR-S3.5-042). Limits come from `LUBAN_CI_MCP_*` settings with safe
defaults.

### 3.5 Per-principal identity & attribution

Identity resolution already produces a distinct `IdentityContext` per principal,
including `agent.agent_id` and `on_behalf_of`; S3.5 makes attribution
**mandatory**: the submission builder refuses to build a submission without
`requested-by` (and `on-behalf-of` when the principal is an agent acting for a
human), and the audit event records the same principal triple
(FR-S3.5-050/051, Art. IX).

### 3.6 Audit hardening

`Runtime._audit()` already emits one event per call; S3.5 extends the payload
with the policy provenance and a rate-limit reason, and ensures the denial and
rate-limit paths emit the same shape as the success path (FR-S3.5-060/062). Only
a digest of the arguments is written — never a secret (FR-S3.5-061, Art. V).
Schema + Pydantic mirror are updated together so the contract test guards drift
(FR-S3.5-070).

### 3.7 Governance inheritance

`promote` is a catalog entry dispatched through `Runtime.call()`; there is no
second path (Art. I). Audit + span correlation, idempotency, and plan/apply
parity come from the S2/S3 runtime, so FR-S3.5-071 and AC-S3.5-010/011 are
satisfied by registration plus the new contract fields.

## 4. Testing strategy

- **Contract tests** — the extended audit-event (provenance, rate-limit reason)
  and the `promote` catalog entry validate against their schemas.
- **Unit tests** — tier enforcement (`mutating_prod` without `prd` grant →
  deny), the `local-config` provider (allow / deny / require_approval + matched
  rule), and the rate limiter against an injectable clock, all against a fake
  client; no live cluster.
- **Authorization test** — `promote` for a principal without a `prd` grant is
  denied and audited; no submit call is recorded.
- **Fail-closed test** — a `destructive`-tier tool is denied unless policy
  explicitly allows it.
- **Rate-limit test** — the `n+1`-th write is denied with a structured reason,
  records one audit event, and submits nothing.
- **Audit test** — exactly one event per invocation across allow/deny/
  require_approval/rate_limited, carrying risk tier + provenance + trace id.
- **Attribution test** — an agent submission carries distinct
  `requested-by`/`on-behalf-of`; a submission that would lack attribution is
  refused.
- **Plan/apply parity + idempotency tests** — `render_plan` equals `dry_run` for
  `promote`; a repeated key returns the same operation id and creates no second
  workflow.
- **RBAC negative test** — the ClusterRole adds no mutating verb beyond S2/S3 and
  no `secrets` access.
- **Live-cluster acceptance** — prove AC-S3.5-001/002 on the `orbstack` context
  (promote submits a real workflow → terminal phase; a `prd`-ungranted caller is
  denied).

## 5. Rollout

1. Add the `promote` entry to `tool_catalog.json` and the `WRITE_SPECS` registry
   (template `luban-promotion-template`, `prd` scope).
2. Implement the tier guard, the `local-config` policy provider, and the rate
   limiter; wire them into `Runtime.call()`; select the provider/limiter in
   `build_runtime()`.
3. Extend `audit-event.schema.json` + its Pydantic mirror; add contract tests.
4. Enforce mandatory attribution in the submission builder.
5. Add the `LUBAN_CI_MCP_*` policy/rate-limit settings and deploy-overlay
   defaults.
6. `make deploy`, then verify: promote submit → `get_operation` → terminal
   phase; denied-without-grant; rate-limit deny; audit shape.
7. Flip S3.5 tasks and stage status (Proposed → In progress → Implemented →
   Verified) per the [status convention](../../../README.md#status-tracking).

## 6. Risks & mitigations

| Risk | Mitigation |
|---|---|
| Turning on enforcement blocks previously-working sandbox writes | Defaults allow the S2/S3 sandbox + bring-up tiers; only `mutating_prod`/`destructive` tighten (FR-S3.5-020). |
| A future tool bypasses the tier check | The guard is central in `Runtime.call()`, not per-handler (FR-S3.5-021, Art. I). |
| Policy provider drifts from platform RBAC | The provider is a coarse guard only; RBAC stays the truth (FR-S3.5-033, Art. II). |
| Rate limiting is not shared across replicas | v1 is single-replica; a shared store is tracked as an open question (§11 Q1). |
| `require_approval` silently drops prod requests | It is surfaced as an explicit denial-with-reason and audited (FR-S3.5-031), not a silent no-op. |
| Audit trail leaks sensitive values | Only an arguments digest is written; no secrets (FR-S3.5-061, Art. V). |
| The promotion duplicates the S2 path | It *is* the S2 path — one shared `render_submission()`; parity test (FR-S3.5-015). |
| Promotion runs with the wrong ServiceAccount | The template's own SA (`workflow-runner`) runs it; the server adds no mutating RBAC (AC-S3.5-011, Art. V). |
