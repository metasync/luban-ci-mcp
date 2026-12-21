# Setup order guide

Luban bring-up has a **fixed order**, because each step consumes artifacts the
previous one creates. Getting the order wrong is the single most common cause of
a confusing failure: a project-scoped write submitted before the platform is
bootstrapped dies deep inside a Git clone step with a message that does not name
the real problem.

```text
  platform (cluster + Luban CI)      ← already installed by the operator
        │
        ▼
  bootstrap_platform                 ← one-time, per organization
        │  creates the shared infra-ci / infra-cd repositories
        ▼
  setup_project                      ← per project; needs the infra repos to exist
        │  creates the project namespaces + GitOps
        ▼
  setup_<app>                        ← per application; needs the project
        │  setup_python_app / setup_dagster_* / register_*
        ▼
  running applications
```

`luban-ci-mcp` is a **trigger + observer** (Art. III): it submits the workflows
that perform each step and reads their status. It never creates repositories or
namespaces itself.

This guide is aligned with the Luban CI `day-0-install` / `getting-started`
guides; the workflows it triggers are Luban CI's own.

## 0. Preconditions (operator, out of band)

The cluster, Luban CI, and the `WorkflowTemplate`s must already be installed —
this is `day-0-install`. Confirm `platform_status` is reachable:

```jsonc
// platform_status        (or the resource luban://platform/status)
{ "accepted": true, "result": { "bootstrapped": false, "source": "workflow_history", "confidence": "heuristic" } }
```

`bootstrapped: false` here is expected on a fresh cluster and is exactly what the
next step resolves.

## 1. Bootstrap the platform (`bootstrap_platform`)

One-time per organization. It seeds the **shared** infra repositories that every
project's CI/CD depends on.

```text
render_plan(tool="bootstrap_platform", git_organization="metasync")
  → review { template: "luban-infra-setup-template", parameters: { … } }

bootstrap_platform(git_organization="metasync", dry_run=true)   # identical object
bootstrap_platform(git_organization="metasync", idempotency_key="day0-2026-12-20")
  → Operation { operation_id: "…", phase: "submitted" }

get_operation(operation_id="…")   # poll until terminal
```

- Requires the `platform:admin` scope; without it the call is denied and audited.
- It is **idempotent / re-runnable**: pass `idempotency_key` and a retry returns
  the same operation and creates no second workflow.
- The template's steps are `init-ci-repo`, `init-cd-repo`, and
  `write-status-marker` (the marker write).

When the workflow reaches `Succeeded`, the platform is bootstrapped. Re-run
`platform_status` to confirm:

```jsonc
{ "accepted": true, "result": { "bootstrapped": true, "source": "workflow_history", "confidence": "heuristic" } }
```

Once Luban CI's infra-setup workflow writes the `luban-platform-status` marker
(cross-repo dependency), the same read upgrades to `source: "marker"`,
`confidence: "authoritative"`.

## 2. Set up the project (`setup_project`)

Per project, and only **after** the platform is bootstrapped — the project
workflow clones `luban-infra-ci`, so it fails if the infra repositories do not
exist yet.

```text
render_plan(tool="setup_project", project="demo")
setup_project(project="demo", idempotency_key="proj-demo")
get_operation(operation_id="…")
```

If you skip step 1, `setup_project` **fails fast** instead of dying downstream:

```jsonc
{
  "accepted": false,
  "error": {
    "code": "platform_not_bootstrapped",
    "message": "'setup_project' requires a bootstrapped platform, … run 'bootstrap_platform' first"
  }
}
```

No workflow is created. Run `bootstrap_platform` (step 1) and retry.

## 3. Set up the application

Per application, after the project exists. Choose the tool that matches the
artifact:

| Artifact | Tool |
|---|---|
| A generic Python service | `setup_python_app` |
| A Dagster platform | `setup_dagster_platform` |
| A Dagster gateway | `setup_dagster_gateway` |
| A Dagster code location | `setup_dagster_code_location` |
| A dbt (StarRocks) code location | `setup_dagster_dbt_code_location` |
| Register an existing location / platform | `register_location` / `register_platform` |

```text
setup_python_app(project="demo", app_name="api", environment="snd")
get_operation(operation_id="…")
```

See the [plan/apply guide](plan-apply.md) for the full plan → apply flow.

## Why the order matters

| Step | Depends on | Fails without it as |
|---|---|---|
| `bootstrap_platform` | cluster + Luban CI | `not_found` (template not installed) |
| `setup_project` | the infra repositories | `platform_not_bootstrapped` (fail-fast) — or, if readiness is unreadable, the downstream `TF200016: … project does not exist` |
| `setup_<app>` | the project | a downstream Git clone error |

`platform_status` is the signal that tells you where you are in the order; the
`PLATFORM_NOT_BOOTSTRAPPED` precondition keeps you from discovering it the hard
way. Both are documented in the
[platform bootstrap & readiness reference](../reference/platform-bootstrap.md).
