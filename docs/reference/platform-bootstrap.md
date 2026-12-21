# Platform bootstrap & readiness reference

The S3 surface. It adds **one read capability** (`platform_status`), **one
governed write** (`bootstrap_platform`), and **one fail-fast precondition** on
project-scoped writes. Both capabilities are ordinary catalog entries dispatched
through the same `Runtime.call()` pipeline as everything else (Art. I). The
authoritative source is
[`src/luban_ci_mcp/tool_catalog.json`](../../src/luban_ci_mcp/tool_catalog.json)
and the schemas under [`shared/contracts/schemas/`](../../shared/contracts/schemas/).

The problem S3 closes: before bootstrap, a project-scoped write such as
`setup_project` dies **downstream**, deep inside
`ci-infra-provision → update-infra-ci-repo`:

```text
remote: TF200016: The following project does not exist: luban-infra.
fatal: repository '.../luban-infra/_git/luban-infra-ci' not found
```

`platform_status` lets a caller *self-order*, and the precondition turns that
opaque failure into a structured error that names the remedy.

## Capabilities

| Capability | Kind | Risk tier | Required scope | Tenant-scoped | Environment scope | Result schema |
|---|---|---|---|---|---|---|
| `platform_status` | inline read | `read_only` | — | no | `none` | [platform-status](../../shared/contracts/schemas/platform-status.schema.json) |
| `bootstrap_platform` | argo workflow | `mutating_infra` | `platform:admin` | no | `none` | [operation](../../shared/contracts/schemas/operation.schema.json) |

## `platform_status`

Read-only, in-process. Answers "is the platform infra (the shared `infra-ci` /
`infra-cd` repositories) bootstrapped?" It takes **no arguments** and is exposed
two ways that return the identical payload:

- as the resource `luban://platform/status`, and
- as the read-only tool `platform_status`.

The server resolves readiness **server-side**, in priority order (FR-S3-011):

1. **Marker (authoritative).** The `luban-platform-status` ConfigMap in the
   Luban CI namespace (`platform_luban_config_namespace`). Present →
   `bootstrapped: true`, `source: marker`, `confidence: authoritative`.
2. **Workflow history (heuristic).** No marker → list workflows labeled
   `luban.io/tool=bootstrap_platform`; if any reached `Succeeded` →
   `bootstrapped: true`, `source: workflow_history`, `confidence: heuristic`;
   otherwise `bootstrapped: false`, `confidence: heuristic`.

The result is **never silently "true"**: an inconclusive state resolves to
`bootstrapped: false` and reports its basis via `source`/`confidence`. The
payload is deterministic (sorted, stable) for identical cluster state.

### Payload

```jsonc
{
  "bootstrapped": true,
  "git_organization": "metasync",
  "infra_ci_repo": "luban-infra-ci",
  "infra_cd_repo": "luban-infra-cd",
  "bootstrapped_at": "2026-12-20T14:29:41Z",
  "source": "marker",              // "marker" | "workflow_history"
  "confidence": "authoritative"    // "authoritative" | "heuristic"
}
```

`bootstrapped`, `source`, and `confidence` are always present; the descriptive
fields (`git_organization`, `infra_ci_repo`, `infra_cd_repo`, `bootstrapped_at`)
are omitted when unknown.

## `bootstrap_platform`

Submits the existing `luban-infra-setup-template` (namespace `luban-ci`) through
the **unchanged** S2 submission path — `render_submission()` +
`Runtime.backend.submit()` — and returns an asynchronous `Operation` handle
immediately (Art. III, Art. IV). The server creates **no** Git project or
repository and holds **no** Git/provider credential; the token is used *inside*
the workflow under `luban-ci-sa` (FR-S3-042).

The submission is **re-runnable / idempotent**: pass `idempotency_key` and a
repeat returns the same `operation_id` and creates no second workflow.

### Arguments

| Argument | Required | Default | Notes |
|---|---|---|---|
| `git_organization` | yes* | `bootstrap_default_git_organization` (empty) | The Git org to bootstrap into. |
| `git_provider` | no | `azure` (`bootstrap_default_git_provider`) | One of `github`, `azure`, `ado`. |
| `project_name` | no | `luban-infra` (`bootstrap_project_name`) | Seeds the shared infra project. |
| `dry_run` | no | `false` | Returns the exact plan; submits nothing. |
| `idempotency_key` | no | — | Stamped as a label; dedups a retry. |

\* `git_organization` is required unless a non-empty
`bootstrap_default_git_organization` is configured; a request with neither is
rejected as `scope_violation`.

### WorkflowTemplate parameters

Caller arguments are translated server-side into the template's declared
parameters; only declared parameters are ever produced. There is **no free-form
repository URL, namespace, or shell string** (FR-S3-021).

| Parameter | Value |
|---|---|
| `git_organization` | resolved as above |
| `git_provider` | `github` \| `azure` \| `ado` |
| `project_name` | `luban-infra` by default |

The template resolves `luban_provisioner_image` itself. Its steps are
`init-ci-repo`, `init-cd-repo`, and `write-status-marker` (the marker write that
upgrades `platform_status` to `authoritative`).

### Plan / apply parity

`render_plan(tool="bootstrap_platform", …)` and
`bootstrap_platform(…, dry_run=true)` return the **exact** submission the apply
would make — template reference, resolved namespace, resolved parameters, and
attribution/idempotency labels — computed in-process, read-only: no mutation and
no workflow submission (FR-S3-024, AC-S3-007). The plan also carries a non-fatal
`preconditions` block declaring the ordering requirement (see below).

## `PLATFORM_NOT_BOOTSTRAPPED` precondition

Project-scoped setup tools (`setup_project`, and the app/platform setup tools
whose workflow clones `luban-infra-ci`) run a **read-only** readiness check
before building a submission (FR-S3-030). When readiness is conclusively
`bootstrapped: false` the tool **fails fast**, submits **nothing**, and returns a
structured error naming the remedy:

```jsonc
{
  "accepted": false,
  "error": {
    "code": "platform_not_bootstrapped",
    "message": "'setup_project' requires a bootstrapped platform, but readiness resolved to not-bootstrapped (source=workflow_history, confidence=heuristic); run 'bootstrap_platform' first"
  }
}
```

The call is audited with `result_status: error` and no workflow is created.

### Never over-blocks

Only a conclusive `false` blocks. When readiness **cannot be determined** (the
status ConfigMap and workflow list are unreadable — e.g. an RBAC or API
outage), the tool **proceeds** and annotates the audit event with an `advisory`
(`platform readiness could not be determined; proceeding without it`). When
readiness is heuristic-`true`, the tool likewise proceeds with an advisory
(`platform readiness is heuristic (no authoritative marker); …`) — FR-S3-031.

`render_plan` / `dry_run` surface the same requirement as a non-fatal
`preconditions` block, so a caller can see the ordering before applying:

```jsonc
{ "name": "platform_bootstrapped", "remedy": "run 'bootstrap_platform' to bootstrap the shared platform infrastructure first", "enforced": true }
```

### Error taxonomy

| Code | Raised when | Remedy |
|---|---|---|
| `platform_not_bootstrapped` | A project-scoped write runs while readiness is conclusively `false`. | Run `bootstrap_platform` first (see the [setup-order guide](../guides/setup-order.md)). |
| `scope_violation` | `bootstrap_platform` is called without `git_organization` and no default is configured. | Supply `git_organization` or configure `bootstrap_default_git_organization`. |
| `rbac_denied` | The ServiceAccount is not permitted to read the status ConfigMap or submit. | Grant the S1 read ClusterRole + the S2 submit verb. |
| `cluster_unreachable` | The API is unreachable, no granted cluster is registered, or `cluster_registry` is missing/invalid. | Restore cluster connectivity / `luban-config`. |

A caller **without** the `platform:admin` scope is denied (and audited) before
any workflow is created:

```jsonc
{ "accepted": false, "denied_reason": "…" }
```

## Configuration keys

All settings are environment-driven with the `LUBAN_CI_MCP_` prefix; see
[`src/luban_ci_mcp/config.py`](../../src/luban_ci_mcp/config.py).

| Setting (env var) | Default | Meaning |
|---|---|---|
| `platform_status_configmap` | `luban-platform-status` | Name of the status-marker ConfigMap read first (in `platform_luban_config_namespace`). |
| `platform_admin_scope` | `platform:admin` | The scope gating `bootstrap_platform` (`required_scope`). |
| `bootstrap_default_git_provider` | `azure` | Default `git_provider` when the caller omits it. |
| `bootstrap_project_name` | `luban-infra` | Fixed target project name for the bootstrap. |
| `bootstrap_default_git_organization` | `""` | Server-side default `git_organization`; empty means the caller must supply it. |
| `default_roles` | `[]` | Scopes granted to the dev/stdio identity (e.g. `["platform:admin"]` locally). |

## What the server never does

- Never calls the Git provider to test repository existence — that would need
  provider credentials (Art. III, Art. V). Readiness is **observed**, not probed.
- Never creates the Git project, the infra repositories, or `luban-infra`; it
  only *submits* the template that does (Art. III).
- Never reports readiness as "true" when it is unresolved.
