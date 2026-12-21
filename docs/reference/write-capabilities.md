# Write capabilities reference

The S2 write surface. Every entry is a catalog capability with
`risk_tier: mutating_snd` (sandbox-scoped) and `operation_kind: argo_workflow`; it
returns an `Operation` handle immediately (Art. IV, Art. X). The authoritative
source is [`src/luban_ci_mcp/tool_catalog.json`](../../src/luban_ci_mcp/tool_catalog.json)
and the schemas under [`shared/contracts/schemas/`](../../shared/contracts/schemas/).

## Capabilities

| Capability | Submits `WorkflowTemplate` | Required args | Result schema |
|---|---|---|---|
| `render_plan` | — (in-process plan) | `tool` | [render-plan](../../shared/contracts/schemas/render-plan.schema.json) |
| `setup_project` | `luban-project-setup-template` | `project` | [operation](../../shared/contracts/schemas/operation.schema.json) |
| `setup_python_app` | `luban-python-app-setup-template` | `project`, `app_name` | [operation](../../shared/contracts/schemas/operation.schema.json) |
| `setup_dagster_platform` | `luban-dagster-platform-setup-template` | `project` | [operation](../../shared/contracts/schemas/operation.schema.json) |
| `setup_dagster_gateway` | `luban-dagster-gateway-setup-template` | `project` | [operation](../../shared/contracts/schemas/operation.schema.json) |
| `setup_dagster_code_location` | `luban-dagster-code-location-setup-template` | `project`, `app_name` | [operation](../../shared/contracts/schemas/operation.schema.json) |
| `setup_dagster_dbt_code_location` | `luban-dagster-dbt-starrocks-code-location-setup-template` | `project`, `app_name` | [operation](../../shared/contracts/schemas/operation.schema.json) |
| `register_location` | `register-location-template` | `project`, `app_name` | [operation](../../shared/contracts/schemas/operation.schema.json) |
| `register_platform` | `register-platform-template` | `project` | [operation](../../shared/contracts/schemas/operation.schema.json) |

All write tools also accept `environment` (`snd`/`prd`), `cluster`,
`git_organization`, `git_provider`, `dry_run`, and `idempotency_key`. The set is
**bounded and enumerated** — there is no free-form repository URL, namespace, or
shell string (FR-S2-039).

## Template-parameter mapping

Caller arguments are translated into the `WorkflowTemplate`'s declared
parameters server-side; only parameters the template declares are ever produced.

| Capability | WorkflowTemplate parameters |
|---|---|
| `setup_project` | `project_name`, `environments` (JSON list), `developer_group`, `admin_group`, `registry_visibility`, `git_organization`, `git_provider` |
| `setup_python_app` | `project_name`, `app_name`, `environment`, `setup_source_repo`, `git_organization`, `git_provider` |
| `setup_dagster_platform` | `project_name`, `app_name` (default `dagster-platform`), `environment`, `setup_source_repo`, `register_in_gateway`, `dagster_gateway_project`, `dagster_gateway_app` (default `dagster-gateway`), `platform_access_groups` (default `dagster-access`), `git_organization`, `git_provider` |
| `setup_dagster_gateway` | `project_name`, `app_name` (default `dagster-gateway`), `environment`, `git_organization`, `git_provider` |
| `setup_dagster_code_location` | `project_name`, `app_name`, `environment`, `setup_source_repo`, `dagster_platform_project`, `dagster_platform_app` (default `dagster-platform`), `git_organization`, `git_provider` |
| `setup_dagster_dbt_code_location` | the code-location set plus `default_env` (default `sandbox`) |
| `register_location` | `project_name`, `app_name`, `environment`, `dagster_platform_project`, `dagster_platform_app` (default `dagster-platform`), `git_organization`, `git_provider` |
| `register_platform` | `project_name`, `app_name` (default `dagster-platform`), `environment`, `dagster_gateway_project`, `dagster_gateway_app` (default `dagster-gateway`), `platform_access_groups` (default `dagster-access`), `git_organization`, `git_provider` |

The `register-*` templates are **thin**: they only mutate the GitOps registry
(the platform's `dagster-workspace` ConfigMap / the gateway's `registry.json`)
and ship in **Luban CI** (`luban-ci/manifests/workflows/`). Until a template is
installed, its plan renders but submission fails closed with an audited
`not_found` (FR-S2-038).

## `render_plan`

`render_plan` takes a `tool` (one of the submit capabilities) plus the same
arguments, and returns the exact submission the apply would perform —
`template`, `namespace`, resolved `parameters`, and the attribution/idempotency
`labels` — computed in-process, read-only: no mutation and no workflow submission
(the target cluster is resolved via a read-only cluster-registry lookup)
(FR-S2-030/031). A mutating tool called with `dry_run: true` returns this same
object.

## Configuration keys

All settings are environment-driven with the `LUBAN_CI_MCP_` prefix; see
[`src/luban_ci_mcp/config.py`](../../src/luban_ci_mcp/config.py).

| Setting (env var) | Default | Meaning |
|---|---|---|
| `operation_backend` | `mock` | Live `OperationBackend`: `mock` (tests/local) or `argo` (production). |
| `workflow_submit_namespace` | `luban-ci` | Namespace submitted `Workflow` objects are created in (server-resolved). |
| `attribution_requested_by_label` | `luban.io/requested-by` | Label key for the requesting principal. |
| `attribution_on_behalf_of_label` | `luban.io/on-behalf-of` | Label key for `on_behalf_of`, when present. |
| `idempotency_label` | `luban.io/idempotency-key` | Label key for the client `idempotency_key` dedup. |
| `workflow_ui_base_url` | (unset) | Argo Workflows UI base URL; when set, operations expose `links.workflow_url`/`logs_url`. |
