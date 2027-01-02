# Runbook: stuck or failed Operation

A write returned an `Operation`, but it is not progressing, or it finished
`failed` / `partial`. The server only **triggers and observes** — the work runs
as an Argo `Workflow` in the submit namespace under its own ServiceAccount
(Art. III/V), so the fix is on the workflow, not on the server (S8, FR-S8-040).

```sh
NS=snd-luban-ci-mcp
SUBMIT_NS=luban-ci      # server-resolved submit namespace
```

## Symptom

- `get_operation(operation_id=…)` stays `submitted` / `running` well past its
  expected duration, or reports a terminal `failed` / `partial` / `cancelled`.
- One step is stuck `running` (or retrying) while the others are
  `succeeded` / `skipped`.
- A build is stuck: `list_builds` / `get_build` shows a run that never completes.

## Check

1. The operation and its per-step detail — the authoritative view:

```jsonc
// get_operation(operation_id="setup-abcde")
{
  "phase": "running",                              // submitted | running | succeeded | failed | partial | cancelled
  "steps": [ { "name": "…", "phase": "running" } ],// pending | running | succeeded | failed | skipped
  "links": { "workflow_url": "…", "logs_url": "…" }// when workflow_ui_base_url is set
}
```

2. The backing workflow, by the operation's labels:

```sh
kubectl -n "$SUBMIT_NS" get workflows \
  -l luban.io/tool=<tool>,luban.io/requested-by=<principal>
kubectl -n "$SUBMIT_NS" describe workflow <name>
argo -n "$SUBMIT_NS" get <name>
argo -n "$SUBMIT_NS" logs <name>
kubectl -n "$SUBMIT_NS" get pods -l workflows.argoproj.io/workflow=<name>
```

3. Cross-check through the read surface (tenant-scoped, best-effort history):

```jsonc
// list_workflow_runs(namespace="luban-ci", label_selector="luban.io/tool=<tool>")
// get_workflow_run(name="<name>", namespace="luban-ci")
```

## Common causes

- The `WorkflowTemplate` is not installed in the submit namespace → submission
  fails closed with an audited `not_found` (FR-S2-038). Check the reason and
  `kubectl -n "$SUBMIT_NS" get workflowtemplate`.
- A referenced secret/credential is missing — the pod is stuck
  `ContainerCreating`, or the step errors on auth.
- The workflow is genuinely long-running (a real build); confirm the step log is
  advancing before acting.

## Recovery

- **Transient / retryable.** Re-issue the **same** intent with the **same**
  `idempotency_key` (or none — the server derives one), so the retry maps to the
  **same** `Operation` and creates no duplicate (FR-S8-032):

```jsonc
// promote(target={ "project": "demo" }, app_name="api", idempotency_key="chg-4711")
```

- **Genuinely stuck.** Terminate the backing workflow (the server exposes no
  cancel verb — it observes only), fix the cause, then re-submit:

```sh
argo -n "$SUBMIT_NS" terminate <name>   # or: kubectl -n "$SUBMIT_NS" delete workflow <name>
```

  The `Operation` then reads `cancelled`; re-submitting the same key is safe.

- **Failed build.** Read the machine-readable reason on the build status
  (`failure_reason`: `build_failed`, or `superseded` when a newer revision of the
  same `app+ref` stream replaced it, FR-S6-021) and rebuild or retry — see
  [build operations](../../reference/build-operations.md).
