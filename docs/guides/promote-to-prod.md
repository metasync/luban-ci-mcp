# Promote an app to production

`promote` is the S3.5 production verb: it submits the `luban-promotion-template`
to roll an application from sandbox (`snd`) to production (`prd`). It rides the
**unchanged** S2 submission path — `render_submission()` + `Runtime.backend.submit()`
— so it inherits idempotency, attribution, plan/apply parity and audit; the
server only **triggers + observes** and never mutates Git (Art. III).

Because it targets production it is a higher-risk verb than the S2 sandbox writes:
it is `risk_tier: mutating_prod`, its effective environment is pinned to `prd`,
and it is subject to run-time policy, tier enforcement and rate limiting
(see the [risk-tiers & limits reference](../reference/risk-tiers-and-limits.md)).

## When to use it

Use `promote` once an application is already set up and verified in the sandbox
and you want the same application rolled out to production. It is **not** a
setup tool: it does not create projects or apps (use the S2 setup tools for
that) and it does not bootstrap the platform (use `bootstrap_platform` for that).

## Prerequisites

- The caller holds the **`prd` environment grant**. `mutating_prod` pins the
  effective environment to `prd`, so a caller without the grant is denied before
  any workflow is submitted ([environment grants](../concepts/tenancy.md)).
- The caller is attributed: every submission carries a
  `luban.io/requested-by` label; a principal with no attribution is refused
  rather than submitted anonymously.
- The `luban-promotion-template` is installed in the submit namespace.

## 1. Plan

Render the exact submission first — cheaply, in-process and read-only:

```jsonc
// render_plan(tool="promote", target={ "project": "demo" }, app_name="api")
{
  "accepted": true,
  "result": {
    "tool": "promote",
    "operation_kind": "argo_workflow",
    "template": "luban-promotion-template",
    "namespace": "luban-ci",              // server-resolved
    "cluster": "snd",                     // server-resolved
    "parameters": {
      "project_name": "demo",
      "app_name": "api",
      "git_organization": "",
      "git_provider": "azure"
    },
    "labels": {
      "luban.io/requested-by": "agent:release",
      "luban.io/tool": "promote",
      "luban.io/project": "demo",
      "luban.io/environment": "prd"
    },
    "target": { "project": "demo", "environment": "prd" }
  }
}
```

The plan is **deterministic** and read-only. Note that the environment is `prd`
even though the caller did not supply one: a `mutating_prod` capability's
effective environment is forced to `prd`, so the plan shows exactly what the
apply will authorize against (FR-S3.5-012/015). The template takes no
`environment` parameter — the environment is **not** a caller-supplied value.

## 2. Review

- `parameters` — the bounded set: `project_name` (tenant-scoped), `app_name`,
  and the server-resolved `git_organization`/`git_provider`. There is no
  free-form repository URL, namespace, or shell string (FR-S3.5-011).
- `target.environment` — always `prd` (pinned, not caller-supplied).
- `labels` — attribution (`requested-by`, `on-behalf-of`) and the idempotency
  key, if supplied.

## 3. Apply

Invoke `promote` **without** `dry_run`. It submits the template and returns an
`Operation` handle immediately:

```jsonc
// promote(target={ "project": "demo" }, app_name="api", idempotency_key="chg-4711")
{
  "accepted": true,
  "result": {
    "operation_id": "promote-abcde",
    "tool": "promote",
    "phase": "submitted",
    "steps": [ { "name": "promote-snd-to-prd", "phase": "pending" } ],
    "target": { "project": "demo", "environment": "prd" }
  }
}
```

Track it with `get_operation(operation_id=…)` until the phase is terminal
(`succeeded` / `failed` / `partial` / `cancelled`). The Git mutation and the
production rollout happen **inside** the workflow under its own ServiceAccount —
the server never holds a provider credential (Art. V).

Pass `idempotency_key` to make the submit safely retryable: a repeat with the
same key returns the same `operation_id` and creates no second workflow
(AC-S3.5-009).

## Denials

A denied `promote` returns `accepted: false` and emits exactly one audit event;
**no workflow is submitted**. The denial reason is returned in `denied_reason`
and recorded on the audit event (with `result_status`):

| Cause | `result_status` | Reason |
|---|---|---|
| No `prd` environment grant | `denied` | tier enforcement pins the environment to `prd`, then the coarse environment-grant check denies it (FR-S3.5-012/020). |
| Policy `deny` | `denied` | the matched policy rule denied the call (FR-S3.5-030/031). |
| Policy `require_approval` | `approval_pending` | the call is **held** behind an `Approval` handle and submits nothing until granted; a denial/expiry of that handle is then `denied` (S5, FR-S5-030/032). |
| `destructive`-tier, not explicitly allowed | `denied` | fail-closed tier (FR-S3.5-020). |
| Rate limit exceeded | `rate_limited` | per-principal, per-tool write limit (FR-S3.5-040). |
| Missing attribution | `error` (`scope_violation`) | the principal has no `requested-by`; refused rather than submitted anonymously (FR-S3.5-051). |

## End-to-end example

```text
render_plan(tool="promote", project="demo", app_name="api")
  → review { template: "luban-promotion-template", target.environment: "prd", … }

promote(target={ "project": "demo" }, app_name="api", dry_run=true)
  → identical object; nothing submitted

promote(target={ "project": "demo" }, app_name="api", idempotency_key="chg-4711")
  → Operation { operation_id: "…", phase: "submitted" }

get_operation(operation_id="…")   # poll until terminal
```

The plan/apply parity, `dry_run`, idempotency and failure semantics are shared
with every other write — see the [plan/apply guide](plan-apply.md) for the full
treatment.
