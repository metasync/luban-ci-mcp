# Plan — S3 Platform bootstrap & readiness

- **Version:** 0.1.0
- **Stage:** S3
- **Spec:** [spec.md](spec.md)
- **Status:** Verified

## 1. Approach

S2 already proved two things: the governed write path works end to end, and a
project-scoped submission can fail **downstream** for a reason the server never
surfaced (the missing `luban-infra` project). S3 adds no new governance path —
it adds a **readiness capability**, a **governed bring-up write**, and a
**fail-fast precondition**, all riding the existing runtime.

The work splits into three concerns:

1. **Observe.** A read-only `platform_status` capability answers "is the platform
   infra bootstrapped?" from a server-side signal. It is the piece that lets a
   caller *self-order*, which is the actual fix for the observed failure.
2. **Trigger.** `bootstrap_platform` submits the existing
   `luban-infra-setup-template` through the **unchanged** S2 submission path
   (`render_submission()` + `Runtime.backend.submit()`), inheriting idempotency,
   attribution, and audit for free (Art. III, Art. IV).
3. **Guard.** Project-scoped setup tools consult readiness first and fail fast
   with a structured `PLATFORM_NOT_BOOTSTRAPPED` error that names the remedy,
   instead of dying inside a Git clone step.

The bootstrap is org-scoped and environment-independent, so it does not fit the
existing `mutating_snd`/`mutating_prod` tiers; S3 introduces a `mutating_infra`
tier and gates the write behind a distinct `platform:admin` scope (§10 of the
spec).

## 2. Technology choices

| Concern | Choice | Rationale |
|---|---|---|
| Language / build | Python 3.12, `uv`, `hatchling` | Continuity with S0–S2. |
| Bootstrap submission | Existing `render_submission()` + `Runtime.backend.submit()` | No new code path; governance/idempotency inherited (FR-S3-020). |
| Readiness signal | Read the `luban-platform-status` ConfigMap; fall back to Argo workflow history | Keeps the server credential-free (no Git provider call); both are cluster-native reads (FR-S3-011). |
| Readiness exposure | MCP resource (`luban://platform/status`) **and** a read-only tool | Matches the S1 resource convention while staying callable like a tool (FR-S3-012). |
| Precondition | A shared `require_platform_ready()` guard invoked by project-scoped handlers | One implementation, applied consistently (FR-S3-030). |
| Risk tier | New `mutating_infra` tier + `platform:admin` scope | Org-scoped bring-up is neither sandbox nor production-env (FR-S3-023, §10). |
| Testing | Unit tests against a fake client + a live-cluster acceptance | Deterministic CI; one real-cluster proof for AC-S3-002/003/004. |

## 3. Design

### 3.1 Readiness capability (`platform_status`)

`platform_status` is a read-only capability (`risk_tier: read_only`,
`operation_kind: inline`) that resolves readiness server-side and returns a
bounded, deterministic payload:

```json
{
  "bootstrapped": true,
  "git_organization": "metasync",
  "infra_ci_repo": "luban-infra-ci",
  "infra_cd_repo": "luban-infra-cd",
  "bootstrapped_at": "2026-12-20T14:29:41Z",
  "source": "marker",
  "confidence": "authoritative"
}
```

It is exposed as the resource `luban://platform/status` and as a read-only tool.

### 3.2 Readiness signal resolution

Server-side, in priority order (FR-S3-011):

1. **Marker (authoritative).** Read the `luban-platform-status` ConfigMap in the
   Luban CI namespace (written by the bootstrap workflow on success — §7
   cross-repo dependency). Present → `bootstrapped: true`,
   `confidence: authoritative`.
2. **Workflow history (heuristic).** Absent marker → list workflows originating
   from `luban-infra-setup-template`; if any reached `Succeeded` →
   `bootstrapped: true`, `confidence: heuristic`; otherwise
   `bootstrapped: false`, `confidence: heuristic`.

The result is **never silently "true"**: an inconclusive state resolves to
`false` and says so via `source`/`confidence`.

### 3.3 Bootstrap capability (`bootstrap_platform`)

A thin handler that (a) builds a bounded parameter set (`git_organization`,
`git_provider`, fixed `project_name=luban-infra`), (b) builds the submission via
the **shared** `render_submission()`, and (c) calls `Runtime.backend.submit(...)`
(FR-S3-020/021). Idempotency reuses the S2 label + dedup lookup; `render_plan`
and `dry_run` return the same plan (FR-S3-022/024). Catalogue metadata:
`risk_tier: mutating_infra`, `tenant_scoped: false`, `environment_scope: none`,
`idempotent: true`, `operation_kind: argo_workflow` (FR-S3-023).

### 3.4 Precondition on project writes

A shared `require_platform_ready()` guard is invoked by `setup_project` (and the
other project-scoped setup tools whose workflow clones `luban-infra-ci`) **before**
building a submission. When readiness is `false`, it raises a structured
`PLATFORM_NOT_BOOTSTRAPPED` error naming `bootstrap_platform`; no workflow is
submitted. When readiness is `unknown`/heuristic-`true`, it allows the call and
records an advisory on the audit event (FR-S3-030/031). `render_plan`/`dry_run`
surface the same check as a non-fatal `preconditions` block (FR-S3-032).

### 3.5 Authorization & RBAC

`bootstrap_platform` is gated behind a coarse `platform:admin` scope check in
`authorize()` — narrower than the project-write scope — with platform RBAC
remaining the source of truth (FR-S3-040, Art. II). The server needs **no new
mutating verbs**: the bootstrap is a workflow *submission* (already granted in
S2), plus `get` on the `luban-platform-status` ConfigMap (a read verb). No
`secrets` access is added (FR-S3-041, Art. V). The Git token is used inside the
workflow under `luban-ci-sa`; the server never holds it (FR-S3-042).

### 3.6 Governance inheritance

Both capabilities are catalog entries dispatched through `Runtime.call()`; there
is no second path (Art. I). Audit + span correlation and idempotency come from the
S2 runtime, so FR-S3-050/051 and AC-S3-010 are satisfied by registration plus a
contract for the new payload.

## 4. Testing strategy

- **Contract tests** — the `platform-status` payload validates against its schema.
- **Unit tests** — readiness resolution (marker present / absent / neither) and
  the `require_platform_ready()` guard against a fake client; no live cluster.
- **Precondition test** — `setup_project` under `bootstrapped: false` raises
  `PLATFORM_NOT_BOOTSTRAPPED` and records **no** submit call.
- **Plan/apply parity test** — `render_plan` equals `dry_run` for
  `bootstrap_platform`, including the `preconditions` block; nothing is submitted.
- **Idempotency test** — a repeated `bootstrap_platform` with the same key returns
  the same operation id and creates no second workflow.
- **Authorization test** — `bootstrap_platform` without `platform:admin` is denied
  and audited.
- **RBAC negative test** — the ClusterRole adds no mutating verb beyond S2 and no
  `secrets` access.
- **Live-cluster acceptance** — prove AC-S3-002/003/004 on the `orbstack` context
  (bootstrap → `platform_status` true → `setup_project` proceeds).

## 5. Rollout

1. Add the status-ConfigMap read to the deploy overlay's read ClusterRole.
2. Implement `platform_status`, `bootstrap_platform`, and
   `require_platform_ready()`; register the capabilities.
3. Add the status-marker write to the Luban CI infra-setup workflow
   (cross-repo dependency, §7).
4. `make deploy`, then verify: readiness read → bootstrap submit →
   `get_operation` → terminal phase → `setup_project` proceeds.
5. Flip S3 tasks and stage status (Proposed → In progress → Implemented →
   Verified) per the [status convention](../../../README.md#status-tracking).

## 6. Risks & mitigations

| Risk | Mitigation |
|---|---|
| A once-per-org write widens the privilege surface | Distinct `platform:admin` scope; no new mutating RBAC verbs; no secrets (FR-S3-040/041). |
| Readiness is wrong → agents mis-order | Never silently "true"; `source`/`confidence` reported; inconclusive resolves to `false` (FR-S3-011). |
| The precondition over-blocks legitimate setups | Only an authoritative/heuristic `false` blocks; `unknown` proceeds with an advisory (FR-S3-031). |
| Status marker not yet in Luban CI | Degrade to the workflow-history heuristic; track as a cross-repo dependency (§7 of the spec). |
| The bootstrap duplicates the S2 path | It *is* the S2 path — one shared `render_submission()`; parity test (FR-S3-024). |
| Correlation with the "governed prod" scope | Re-scope product spec §10 so S3 is bring-up & readiness and the prod work moves later (§9 of the spec). |
