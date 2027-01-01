# Cluster registry & per-cluster auth reference

The S4 surface. It makes the `target_cluster` dimension real end to end: a
**fail-closed cluster registry**, **cluster-scoped resolution and
authorization**, **cluster-aware routing**, and **per-cluster caller identity**.
It adds **no new governance path** — every call still flows through the single
`Runtime.call()` pipeline (Art. I), so a new tool cannot opt out of cluster
governance by omission.

Before S4 the cluster dimension was *carried but not honoured*: `resolve_cluster()`
silently fell back to the first registered cluster, the live `cluster_map`
conflated environment names with cluster names, and one in-cluster client served
every read and write. The authoritative source is
[`src/luban_ci_mcp/platform.py`](../../src/luban_ci_mcp/platform.py) and the
schemas under [`shared/contracts/schemas/`](../../shared/contracts/schemas/).

## The registry

The registry is server-side **configuration**, never caller-supplied (Art. VIII).
It lives in the `luban-config` ConfigMap (`platform_luban_config_namespace` /
`platform_luban_config_name`) under the key named by `cluster_registry_key`
(default `cluster_registry`). It maps a **logical cluster name** — a stable
identifier, *not* an `snd`/`prd` environment alias (FR-S4-011) — to a connection
**descriptor**:

```jsonc
// luban-config → data.cluster_registry
{
  "orbstack": "https://kubernetes.default.svc",   // bare URL → auth defaults
  "prd-eu":   { "server": "https://prd-eu.example:6443", "auth": "oidc" },
  "prd-us":   { "server": "https://prd-us.example:6443", "auth": "impersonate" }
}
```

A descriptor is either a bare URL string (auth defaults to
`cluster_default_auth`) or an object with:

| Field | Required | Meaning |
|---|---|---|
| `server` | yes | The cluster's API server URL. |
| `auth` | no | `oidc` (forward the caller's bearer token) or `impersonate` (server SA impersonates the caller). Defaults to `cluster_default_auth`. |

A malformed registry (a non-string, an unknown `auth`) is a fail-closed
`cluster_unreachable` — the server never guesses.

## Resolution & authorization

`resolve_cluster()` resolves the target **strictly** as the intersection of the
principal's granted `clusters` and the registered clusters (FR-S4-012):

```text
known = [ name for name in identity.clusters if name in registry ]
if known == []:                       → deny  (cluster_unreachable, no fallback)
if requested not in known:            → deny  (scope_violation)
resolved = requested or sorted(known)[0]      # deterministic (FR-S4-041)
```

- An **empty intersection is a denial** — there is **no** silent "first
  registered" fallback (AC-S4-003).
- A caller-supplied `target.cluster` (or top-level `cluster` argument) is
  honoured **only** when it is one of the principal's granted, registered
  clusters; otherwise `scope_violation` and no workflow is submitted
  (FR-S4-013, AC-S4-007).
- The cluster grant is a **coarse, fail-closed** guard in the one pipeline; the
  target cluster's own RBAC stays the source of truth (Art. II, FR-S4-014).

## Routing

The resolved cluster selects the API **client** used to submit a workflow and to
read it back. `KubernetesPlatformFactory` builds a per-cluster client keyed by
cluster name; `ArgoOperationBackend` submits on the resolved cluster's API server
and routes `poll`/`result`/`cancel` back to the cluster the operation was
submitted to (FR-S4-020/021). The `PlatformClient` / `OperationBackend`
interfaces are unchanged, so **no handler learns about clusters** (FR-S4-022,
Art. I).

## Per-cluster caller identity

Every cluster request presents the **caller's** identity to *that* cluster
(FR-S4-030); the server never uses a shared, broad credential to act for callers
(FR-S4-031, Art. V):

| `auth` | Header(s) sent | When |
|---|---|---|
| `oidc` | `Authorization: Bearer <caller token>` | The cluster API is OIDC-enabled against Keycloak; the per-request caller token is forwarded. |
| `impersonate` | `Impersonate-User: <subject>` + `Impersonate-Group: <group>…` | Otherwise; the server's ServiceAccount on that cluster performs the impersonation. |

A cluster-local RBAC denial surfaces as `rbac_denied` and is **never** retried
against another cluster or another identity (FR-S4-032).

## Correlation & observability

- Every submission stamps the resolved cluster as the workflow label
  `luban.io/cluster`, so an `Operation` is reconstructible from the workflow
  alone; `Operation.target.cluster` and `RenderPlan.cluster` always carry the
  resolved cluster — **never** a caller-supplied value (FR-S4-040, AC-S4-007).
- Every invocation's span carries `mcp.cluster`; the single audit event carries
  the resolved `target.cluster` (FR-S4-050, AC-S4-008).

## Error taxonomy

| Code | Raised when | Notes |
|---|---|---|
| `cluster_unreachable` | No granted cluster intersects the registry, the registry is malformed, or a registered cluster's API is unreachable. | Fail-closed; **never** substituted by another cluster (FR-S4-051, AC-S4-011). |
| `scope_violation` | A caller-supplied cluster is not one the principal is granted + the registry knows. | Audited; no workflow submitted (FR-S4-013). |
| `rbac_denied` | The cluster-local API returned 403. | Surfaced, not retried elsewhere (FR-S4-032). |

## Configuration keys

All settings are environment-driven with the `LUBAN_CI_MCP_` prefix; see
[`src/luban_ci_mcp/config.py`](../../src/luban_ci_mcp/config.py).

| Setting (env var) | Default | Meaning |
|---|---|---|
| `cluster_registry_key` | `cluster_registry` | The `luban-config` key holding the name→descriptor registry. |
| `cluster_default_auth` | `impersonate` | Per-cluster auth mode when a descriptor omits `auth`. |
| `platform_luban_config_namespace` | `luban-ci` | Namespace of the `luban-config` ConfigMap. |
| `platform_luban_config_name` | `luban-config` | Name of the ConfigMap that backs the registry. |

> **Migration note.** The env-name→URL `cluster_map` this registry replaces was a
> **breaking config change** (§11 Q5). The reshaped registry uses a **new key**
> (`cluster_registry`) so a deployment can migrate its `luban-config` data without
> a code change; a registered cluster name is a stable id, not an `snd`/`prd`
> alias.
>
> To read a `luban-config` that **still carries the legacy `cluster_map` key**
> (e.g. a platform config predating the S4 reshape), point the setting at it —
> set `LUBAN_CI_MCP_CLUSTER_REGISTRY_KEY=cluster_map` — instead of reshaping the
> ConfigMap first. Without it the write path fails `cluster_unreachable` ("no
> granted cluster is registered for this principal"); this is exactly the seam the
> S5 live acceptance had to set.

## Transports

Cluster semantics are **identical** over the stdio bridge and streamable HTTP;
the bridge holds **no** cluster credential and resolves no cluster — it forwards
the caller's token to the remote server, which does the resolution and routing
(FR-S4-070, AC-S4-009).

## What the server never does

- Never falls back to a default or first-registered cluster on a miss (Art. VIII).
- Never lets a caller-supplied cluster override the resolved one.
- Never provisions or manages cluster lifecycle — S4 *registers* clusters; the
  acceptance cluster is a test fixture, not a product capability (Art. III).
- Never uses a shared broad credential to act on behalf of callers (Art. V).

See the [register-a-cluster guide](../guides/register-cluster.md) for the
procedure to add a cluster.
