# Register a new cluster

Adding a cluster to `luban-ci-mcp` is a **registration step, not a refactor**
(Art. VI, AC-S4-010): a configuration entry plus a credential/identity
arrangement. **No code change** is required. This guide walks through it; the
mechanics live in
[`src/luban_ci_mcp/platform.py`](../../src/luban_ci_mcp/platform.py) and are
explained in the
[cluster registry reference](../reference/cluster-registry.md).

## Prerequisites

- A reachable cluster **API server** the `luban-ci-mcp` server can talk to.
- A **credential / identity arrangement** for that cluster (server-side
  configuration, never caller-supplied — Art. V, Art. VIII):
  - the cluster is **OIDC-enabled** against the same Keycloak (the caller's
    token is forwarded), **or**
  - the server's **ServiceAccount on that cluster** may impersonate the caller's
    subject/groups.
- The IdP issues the caller's `luban_clusters` claim with the new name, which the
  server normalizes into `IdentityContext.clusters`.

## Steps

### 1. Choose a stable cluster name

A cluster name is a **stable identifier**, not an environment alias (FR-S4-011).
Prefer a name that encodes the cluster's identity, not `snd`/`prd`:

```text
✅ orbstack, prd-eu, prd-us, edge-sg
✗ snd, prd        # conflates environment with cluster — the old cluster_map bug
```

### 2. Choose the per-cluster auth mode

| Mode | Use when | What the server sends |
|---|---|---|
| `oidc` | The cluster's API validates the same Keycloak tokens. | `Authorization: Bearer <caller token>` (forwarded). |
| `impersonate` | The cluster trusts the server SA to impersonate. | `Impersonate-User` / `Impersonate-Group` under the server SA. |

`impersonate` is the default (`cluster_default_auth`) — it needs no
trusting-cluster OIDC setup.

### 3. Add the descriptor to the registry

Edit the `luban-config` ConfigMap (`platform_luban_config_namespace` /
`platform_luban_config_name`) and add an entry under the `cluster_registry` key:

```sh
kubectl -n luban-ci get configmap luban-config -o jsonpath='{.data.cluster_registry}' | jq .
# then re-apply the ConfigMap with the new entry:

# bare URL → auth defaults to cluster_default_auth (impersonate)
{ "cluster_registry": { "orbstack": "https://kubernetes.default.svc",
                        "prd-eu":   { "server": "https://prd-eu.example:6443", "auth": "oidc" } } }
```

A descriptor is either a bare URL string or `{ "server": ..., "auth": "oidc" |
"impersonate" }`. A malformed value fails closed (`cluster_unreachable`).

### 4. Grant callers the cluster

In the IdP, add the cluster name to the callers' `luban_clusters` claim so it
normalizes into `IdentityContext.clusters`. Resolution is the **intersection** of
the caller's grants and the registry, so a cluster in the registry that the
caller is not granted is simply unreachable to that caller (and vice versa).

### 5. (impersonate mode only) Allow the server SA to impersonate

Confirm the ServiceAccount the server uses **on the new cluster** may impersonate
the caller's subject/groups (for example via
`system:auth-delegator`-style grants), scoped to those identities — never
cluster-admin. A too-broad impersonation grant violates Art. V.

## Verify (no code change)

Run a read or a plan against the new cluster and confirm the result carries it:

```jsonc
// render_plan(tool="setup_project", target={"project": "demo", "cluster": "prd-eu"})
{
  "cluster": "prd-eu",                 // resolved server-side
  "labels": { "luban.io/cluster": "prd-eu", "…": "…" },
  "target": { "project": "demo", "cluster": "prd-eu" }
}
```

A write targeting `prd-eu` is submitted to **that** cluster's API server and its
`Operation.target.cluster` is `prd-eu` (AC-S4-001); `get_operation` reads it back
from the same cluster (AC-S4-006).

## Expected denials

| Situation | Result |
|---|---|
| Cluster not in the registry | `cluster_unreachable` — denied, not substituted (AC-S4-002). |
| Caller not granted the cluster | `scope_violation` (or `cluster_unreachable` when nothing intersects). |
| Registered but the API is down | `cluster_unreachable` — never a silent redirect (AC-S4-011). |

## Roll back

Remove the descriptor from `cluster_registry` (and the IdP claim). The cluster
becomes unavailable to every caller; no code or redeploy is needed.
