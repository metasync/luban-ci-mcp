# Plan / apply guide

Every S2 write is a two-step **plan → apply** flow. You first render the exact
workflow the server *would* submit — cheaply, in-process and read-only: no
mutation and no workflow submission — then submit it when you are satisfied. The
plan and the apply come from one shared computation, so they can never diverge
([`write-capabilities.md`](../reference/write-capabilities.md),
[`write-surface.md`](../architecture/write-surface.md)).

There are two ways to get the plan, and they return the **identical object**:

| Route | Call | Mutates? |
|---|---|---|
| Explicit plan | `render_plan(tool=…, …)` | no |
| Dry run | `<write tool>(…, dry_run=true)` | no |
| Apply | `<write tool>(…)` | yes — submits a `Workflow` |

## 1. Plan

`render_plan` takes the name of a submit capability plus the same business
arguments, and returns the submission — no workflow is created:

```jsonc
{
  "accepted": true,
  "result": {
    "tool": "setup_project",
    "operation_kind": "argo_workflow",
    "template": "luban-project-setup-template",
    "namespace": "luban-ci",          // server-resolved
    "cluster": "snd",                 // server-resolved
    "parameters": { "project_name": "demo", "environments": "[\"snd\"]" },
    "labels": {
      "luban.io/requested-by": "dev",
      "luban.io/tool": "setup_project",
      "luban.io/project": "demo",
      "luban.io/environment": "snd"
    }
  }
}
```

The plan is **deterministic**: the same arguments produce a byte-identical plan,
so it is safe to diff, cache, or attach to a change request (FR-S2-031). It
submits no workflow and mutates nothing: the only cluster interaction is a
read-only cluster-registry lookup that resolves the target cluster exactly as the
apply path does — the fake platform records **zero** workflow calls during a plan
(FR-S2-030).

By default the plan is produced *in-process* rather than by a workflow
submission: it builds the bounded parameter set and renders the submission using
the same helper the apply uses.

## 2. Review

The plan is the review artifact. Read it and confirm:

- `template` — the `WorkflowTemplate` that will run.
- `parameters` — the bounded business values (there is no free-form repo URL,
  namespace, or shell string; FR-S2-039).
- `namespace` / `cluster` — both **server-resolved**; a caller-supplied
  `namespace` is rejected as `scope_violation` and a caller-supplied `cluster`
  that is not the resolved one is likewise rejected (FR-S2-013).
- `labels` — attribution (`requested-by`, `on-behalf-of`) and the idempotency
  key, if you supplied one (FR-S2-012).

## 3. Apply

Invoke the same capability **without** `dry_run`. It submits the plan's
`WorkflowTemplate` and returns an `Operation` handle immediately (Art. IV):

```jsonc
{
  "accepted": true,
  "result": {
    "operation_id": "setup-project-abcde",
    "tool": "setup_project",
    "phase": "submitted",
    "steps": [ { "name": "git-project-setup", "phase": "pending" }, … ],
    "target": { "project": "demo", "environment": "snd", "cluster": "snd" }
  }
}
```

Submitting is asynchronous — the call does **not** block on the workflow. Track
it with `get_operation(operation_id=…)` until the phase is terminal
(`succeeded` / `failed` / `partial` / `cancelled`). When `workflow_ui_base_url` is
configured, the operation also carries `links.workflow_url` / `links.logs_url`.

### Parity is guaranteed

The `dry_run` route and the apply both call the same `render_submission()`
helper, so `dry_run: true` returns **exactly** the object `render_plan` returns —
and that object is exactly what the apply submits (FR-S2-032). A dry run records
no create call on the backend.

### Idempotency

Pass `idempotency_key` to make the submit safely retryable. It is stamped as the
`luban.io/idempotency-key` label; before creating, the backend lists workflows
carrying that label in the target namespace and, on a match, returns the existing
`Operation` instead of creating a second workflow (AC-S2-003).

```jsonc
{ "tool": "setup_project", "target": { "project": "demo" }, "idempotency_key": "chg-4711" }
```

The **same arguments** yield the **same plan**, so the same key always maps to
the same submission; re-issuing the apply is a no-op.

## End-to-end example

```text
render_plan(tool="setup_dagster_platform", project="demo", app_name="plat")
  → review { template: "luban-dagster-platform-setup-template", … }

setup_dagster_platform(project="demo", app_name="plat", dry_run=true)
  → identical object; nothing submitted

setup_dagster_platform(project="demo", app_name="plat", idempotency_key="chg-4711")
  → Operation { operation_id: "…", phase: "submitted" }

get_operation(operation_id="…")   # poll until terminal
```

## Failure semantics

Writes **fail closed**. A rejected plan returns `accepted: false` with an
`error.code`; a rejected apply is denied *before* any workflow is created and is
audited (`result_status: denied`):

| Code | Raised when |
|---|---|
| `scope_violation` | The target is outside the caller's tenant scope, a caller-supplied namespace is present, or a caller-supplied cluster does not match the resolved one. |
| `not_found` | The referenced `WorkflowTemplate` does not exist (e.g. a `register-*` template not yet installed). |
| `cluster_unreachable` | The API is unreachable, or `cluster_map` is missing/invalid. |
| `rbac_denied` | The ServiceAccount is not permitted to submit. |

A write scoped to project X can never submit for project Y: the coarse
authorization stage denies it and emits exactly one audit event with
`result_status: denied` (AC-S2-006).

## What the server never does

- Never shells out to git, `kubectl`, or any subprocess (AC-S2-007) — the
  `register-*` GitOps mutations happen **inside** the workflow, not in the
  server.
- Never accepts a caller-supplied namespace, cluster, or free-form shell value.
- Never blocks the call on workflow completion.
