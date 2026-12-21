# Read capabilities reference

The S1 read surface. Every entry is a catalog capability with
`risk_tier: read_only` (Art. X); the authoritative source is
[`src/luban_ci_mcp/tool_catalog.json`](../../src/luban_ci_mcp/tool_catalog.json) and
the schemas under [`shared/contracts/schemas/`](../../shared/contracts/schemas/).

| Capability | Tenant-scoped | Arguments | Result schema |
|---|---|---|---|
| `list_workflow_runs` | yes | `cluster`, `namespace`, `phase`, `label_selector`, `since_hours` | [workflow-summary](../../shared/contracts/schemas/workflow-summary.schema.json) |
| `get_workflow_run` | yes | `name` (required), `namespace`, `cluster` | [workflow-summary](../../shared/contracts/schemas/workflow-summary.schema.json) |
| `list_applications` | yes | `cluster` | [application-summary](../../shared/contracts/schemas/application-summary.schema.json) |
| `list_tenants` | yes | `cluster` | [tenant](../../shared/contracts/schemas/tenant.schema.json) |
| `get_platform_registry` | yes | `cluster` | [platform-registry](../../shared/contracts/schemas/platform-registry.schema.json) |
| `get_code_location_registry` | yes | `cluster` | [code-location-registry](../../shared/contracts/schemas/code-location-registry.schema.json) |
| `get_cluster_config` | no | `cluster` | [cluster-config](../../shared/contracts/schemas/cluster-config.schema.json) |

Notes:

- `cluster` is **validated** against the server-resolved cluster, never trusted as a
  raw target (see [../architecture/read-surface.md](../architecture/read-surface.md)).
- Workflow history is **best-effort**: the response echoes `retention_window_hours`
  and `best_effort: true` (TTL is 30 min–24 h).
- `get_cluster_config` returns a **reconstruction** (`scope: "cluster"`,
  `reconstruction: true`), never a source of truth. Per-project/per-app overlays live
  in GitOps (deferred to S2).

## Configuration keys

All settings are environment-driven with the `LUBAN_CI_MCP_` prefix; see
[`src/luban_ci_mcp/config.py`](../../src/luban_ci_mcp/config.py).

| Setting (env var) | Default | Meaning |
|---|---|---|
| `platform_argocd_namespace` | `argocd` | Namespace holding `Application`/`AppProject` CRs. |
| `platform_gateway_namespace` | `gateway` | Shared namespace treated as an extra registry candidate. |
| `platform_luban_config_namespace` | `luban-ci` | Namespace of the system `luban-config`. |
| `platform_luban_config_name` | `luban-config` | System ConfigMap holding the `cluster_registry`. |
| `platform_registry_app` | `dagster-gateway` | Gateway app whose `<app>-registry` ConfigMap records platforms. |
| `platform_code_location_configmap` | `dagster-workspace` | Platform ConfigMap holding `workspace.yaml`. |
| `platform_app_type_configmaps` | `[]` | Extra app-type ConfigMaps layered onto `luban-config`. |
| `workflow_namespace_prefix` | `ci-` | Namespace prefix for workflow reads. |
| `workflow_system_namespace` | `luban-ci` | System namespace also read for workflows. |
| `workflow_retention_window_hours` | `24` | Upper bound of the echoed retention window. |
