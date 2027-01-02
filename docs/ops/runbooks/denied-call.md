# Runbook: denied call

A call came back `accepted: false` — the one governed pipeline (Art. I) refused
it. **Nothing was submitted** (Art. VIII) and exactly one audit event records the
decision. The reason is structured: read it rather than retry blindly (S8,
FR-S8-040).

## Symptom

- The tool result is `{"accepted": false, "denied_reason": "…"}`.
- No `Operation` was created; no workflow appears in the submit namespace.
- A submission you expected (a build, a promote) simply did not happen.

## Check

1. Read the denial without side effects. `render_plan` — or any tool with
   `dry_run: true` — returns the **same** decision and submits nothing; use it to
   interrogate a denial safely:

```jsonc
// render_plan(tool="promote", target={ "project": "demo" }, app_name="api")
{ "accepted": false, "denied_reason": "…" }
```

2. Map the reason to a cause via the `result_status` recorded on the audit event:

| Cause | `result_status` | What it means |
|---|---|---|
| No environment grant (e.g. no `prd`) | `denied` | Risk-tier enforcement pins `mutating_prod`/`destructive` to `prd`, then the coarse environment-grant check denies (FR-S3.5-012/020). |
| Policy `deny` | `denied` | The matched policy rule denied the call (FR-S3.5-030/031). |
| `destructive`, not explicitly allowed | `denied` | Fail-closed tier: only an explicit `allow` that **names a matched rule** qualifies (FR-S3.5-020). |
| `require_approval` | `approval_pending` | Held behind an `Approval` handle; nothing is submitted until it is granted (S5). |
| Rate limit exceeded | `rate_limited` | Per-principal, per-tool write limit (FR-S3.5-040). |
| Missing attribution | `error` (`scope_violation`) | The principal has no `requested-by`; refused rather than submitted anonymously (FR-S3.5-051). |
| Approval provider unavailable | `denied` | `policy-center` unreachable → fail-closed, submits nothing (FR-S8-031). |
| Rate-limit store unavailable | `rate_limited` | Shared store unreachable → fail-closed deny (FR-S8-030). |

3. The audit event (structured log + span), with its `trace_id`:

```sh
NS=snd-luban-ci-mcp
kubectl -n "$NS" logs deploy/luban-ci-mcp-server --tail=200 | grep -i denied
```

## Common causes & recovery

- **`rate_limited`.** The caller hit the per-`(principal, tool)` write limit. Wait
  for the window — the reason names the retry seconds — then retry. If the limit
  is genuinely too low for the workload, raise `rate_limit_max_writes` /
  `rate_limit_window_seconds` in the GitOps ConfigMap (a policy decision, not a
  code change).

- **`approval_pending`.** The call is **held**, not lost. An approver must decide
  the handle; on grant the (idempotent) submission proceeds. See the
  [approval flow](../../reference/approval-flow.md). A denial/expiry is then
  `denied` and submits nothing.

- **`denied` (policy / tier / grant).** A governance decision, not a failure. To
  proceed legitimately, obtain the required environment grant, or add an explicit
  policy `allow` rule that **names the invocation** — a **policy** change, not a
  code change (Art. X). Do not retry to "get past" it.

- **`scope_violation`.** The principal is unattributed; fix attribution at the
  identity/broker layer.

- **Whole-surface denies (backend down).** If **every** write is denied with an
  approval/store-unavailable reason, the backend is down — see
  [server-unavailable.md](server-unavailable.md). Reads keep working; the service
  itself is not down.
