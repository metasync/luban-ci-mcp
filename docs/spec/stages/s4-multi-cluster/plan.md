# Plan — S4 Multi-cluster

- **Version:** 0.1.0
- **Stage:** S4
- **Spec:** [spec.md](spec.md)
- **Status:** In progress

## 1. Approach

Article VI required the `target_cluster` dimension "from day one"; S0–S3.5
**carried** it (`Target.cluster`, `IdentityContext.clusters`, the `cluster` field
on the plan/operation/audit) but never **honoured** it. `resolve_cluster()`
silently falls back to the first registered cluster, the live `cluster_map`
conflates environment names with cluster names, and one in-cluster client serves
every read and write. S4 adds **no new governance path** — it turns the carried
dimension into a real one, behind the same `Runtime.call()` pipeline.

The work splits into four concerns:

1. **Register.** A **fail-closed cluster registry** (name → descriptor) replaces
   the conflated, single-endpoint `cluster_map`.
2. **Resolve & authorize.** `resolve_cluster()` resolves strictly from the
   principal's grants ∩ the registry; an empty intersection denies — no silent
   fallback (Art. VI, Art. VIII).
3. **Route.** The resolved cluster selects the API client used to submit and to
   poll an operation, over **that** cluster's API server.
4. **Authenticate.** Each cluster request presents the **caller's identity** —
   forward the token where the cluster is OIDC-enabled, else impersonate the
   caller's subject/groups via the server SA — so each cluster's RBAC decides
   (Art. II, Art. V).

All four run inside the single `Runtime.call()` pipeline (Art. I), so a new tool
cannot opt out of cluster governance by omission.

## 2. Technology choices

| Concern | Choice | Rationale |
|---|---|---|
| Language / build | Python 3.12, `uv`, `hatchling` | Continuity with S0–S3.5. |
| Registry | The existing `luban-config` ConfigMap, reshaped to name→descriptor | Reuses the S1 read path; no new infra (§11 Q1). |
| Resolution | Strict intersection in `resolve_cluster()` (remove the first-entry fallback) | One place; fail-closed; no handler branches (FR-S4-012, Art. I). |
| Routing | A per-cluster `PlatformClient` resolved from the registry by cluster name | Keeps the capability interface unchanged (FR-S4-022, Art. I). |
| Cluster auth | Forwarded bearer token (OIDC-enabled) else server-SA **impersonation** | Per-request, per-cluster; no shared broad credential (FR-S4-030/031, Art. V). |
| Operation correlation | A workflow **cluster label** (reconstruction) | Stateless; consistent with S2 reconstruction (§11 Q4). |
| Observability | Existing span + audit pipeline; add the resolved cluster | Art. IX without a new path. |
| Testing | Unit tests against fake per-cluster clients + a **two-cluster** live acceptance | Deterministic CI; one real two-cluster proof of routing. |
| Acceptance cluster | Disposable `k3d` (fallback `kind`) | Lightest on OrbStack/Docker; disposable (§11 Q3). |

## 3. Design

### 3.1 Fail-closed cluster registry

```text
luban-config (ConfigMap)
   └─ cluster_registry:  { "<clusterName>": { "server": "<api>", "auth": "oidc|impersonate", ... } }
                        │
KubernetesPlatformClient.cluster_registry() ──▶  ClusterRegistry  (fail-closed)
```

The registry separates **cluster identity** from **environment** — a cluster
name is a stable id, not an `snd`/`prd` alias (FR-S4-010/011). A name absent from
the registry is *unavailable*; the server never substitutes a default
(FR-S4-010). The descriptor carries the API server and the per-cluster auth mode
(§3.4).

### 3.2 Strict resolution & authorization

`resolve_cluster()` is changed to resolve the **exact** intersection:

```python
known = sorted(name for name in identity_clusters if name in registry)
if not known:                     # no intersection  →  DENY (no fallback)
    raise ClusterUnreachable("no granted cluster is registered for this principal")
if requested is not None:
    if requested not in known:    # not a granted, registered cluster
        raise TargetRejected(...) # caller-supplied cluster cannot override
    resolved = requested          # honour the authorized, registered target
else:
    resolved = known[0]           # deterministic default (FR-S4-041)
```

The cluster grant remains a coarse, fail-closed check inside `Runtime.call()`
(FR-S4-014); the target cluster's RBAC stays the truth (Art. II). A denial is
audited exactly once with a machine-readable reason (FR-S4-050).

### 3.3 Cluster-aware routing

```text
Runtime.platform_client()  ──▶  per-cluster client resolved from the registry
ArgoOperationBackend.submit/poll  ──▶  client(cluster).create/get_workflow(...)
```

The single in-cluster client becomes a small **factory keyed by cluster name**;
every submission and read-back resolves its client from the operation's cluster
(FR-S4-020/021). The `OperationBackend` / `PlatformClient` interfaces are
unchanged, so no capability learns about clusters (FR-S4-022, Art. I). An
operation stamped with cluster *B* is polled through *B*'s client (AC-S4-006).

### 3.4 Per-cluster caller identity

```text
resolved cluster descriptor.auth:
  "oidc"        → forward the caller's bearer token to that cluster's API
  "impersonate" → server SA + Impersonate-User/-Group headers (caller subject/groups)
```

Forwarded when the cluster is OIDC-enabled against Keycloak; otherwise the
server impersonates the caller using its own SA **on that cluster** (FR-S4-030).
No shared broad credential is used to act for callers (FR-S4-031, Art. V). A
cluster-local RBAC denial surfaces as `rbac_denied` and is **never** retried
against another cluster or identity (FR-S4-032).

### 3.5 Operation ↔ cluster correlation

Every submission stamps the resolved cluster as a label
(`luban.io/cluster`, configurable) alongside the existing tool/project/
environment/idempotency labels, so an `Operation` is reconstructible from the
workflow alone; `Operation.target.cluster` and `RenderPlan.cluster` are always
populated with the resolved cluster (FR-S4-040). Resolution is deterministic
(FR-S4-041).

### 3.6 Observability, audit & failure semantics

Spans carry `mcp.cluster`; audit events carry the resolved `target.cluster`
(already in the contract). Cluster resolution/authorization/unreachable denials
are audited once with cluster + reason; a registered-but-unreachable cluster
maps to `cluster_unreachable` and is **never** silently substituted
(FR-S4-050/051, AC-S4-011).

### 3.7 Governance inheritance

Cluster handling lives in the client/backend resolution and the one pipeline —
not in handlers. Audit/span correlation, idempotency, and plan/apply parity are
inherited from S2/S3.5, so FR-S4-070/AC-S4-009 follow from registration plus the
new cluster label/registry settings.

## 4. Testing strategy

- **Registry test** — a missing/unknown cluster denies (fail-closed); no
  first-entry fallback; the registry separates cluster id from environment.
- **Resolution/authorization tests** — strict intersection; empty intersection
  → deny; caller-supplied cluster that mismatches → `scope_violation`; a
  no-grant principal → deny.
- **Routing test** — with two fake per-cluster clients, a submission for cluster
  *B* lands on *B* only; poll/result/cancel read back from *B*.
- **Per-cluster auth test** — the request for an `oidc` cluster forwards the
  bearer token; for an `impersonate` cluster it sets `Impersonate-User/-Group`
  from the caller identity; a cluster-local 403 → `rbac_denied`, no retry.
- **Determinism test** — identical identity + registry ⇒ same resolved cluster.
- **Audit/observability test** — the span and the single audit event carry the
  resolved cluster; a cluster deny carries cluster + reason.
- **Contract test** — any registry/label shape added validates against its
  schema (Art. VII).
- **Live two-cluster acceptance** — provision a disposable `k3d`/`kind` cluster,
  register it, prove AC-S4-001/006 (submit + read back on the second cluster),
  prove AC-S4-002/003/011 (unregistered/grantless/unreachable deny), then tear the
  cluster down.

## 5. Rollout

1. Reshape `luban-config` from an env-name→URL `cluster_map` to a
   **name→descriptor registry** and migrate the existing keys (breaking config
   change; §11 Q5).
2. Add the registry settings (`LUBAN_CI_MCP_*`) and the per-cluster auth mode.
3. Change `resolve_cluster()` to strict, fail-closed resolution (remove the
   fallback); wire the cluster grant check in `Runtime.call()`.
4. Generalize `KubernetesPlatformClient` to a per-cluster factory; make
   `ArgoOperationBackend` route submit/poll/cancel through the resolved cluster.
5. Implement per-cluster auth (forward token / impersonate) from the descriptor.
6. Stamp the cluster label; populate `Operation.target.cluster` /
   `RenderPlan.cluster`; propagate the cluster into spans/audit.
7. Extend the schema/contract tests; add the `luban.io/cluster` label constant.
8. Provision the disposable second cluster, register it, run the two-cluster
   acceptance, then tear it down.
9. Flip S4 tasks and stage status (Proposed → In progress → Implemented →
   Verified) per the [status convention](../../../README.md#status-tracking).

## 6. Risks & mitigations

| Risk | Mitigation |
|---|---|
| Removing the fallback breaks single-cluster deployments | v1 registers its one cluster explicitly; resolution succeeds when the principal holds that cluster grant (FR-S4-012). |
| The registry reshape is a breaking config change | Migrate keys in the deploy overlay during rollout; document the shape (FR-S4-080, §11 Q5). |
| A cluster-local RBAC bug is masked by the coarse guard | The guard is fail-fast only; the cluster RBAC stays the truth and a 403 surfaces as `rbac_denied` (FR-S4-032, Art. II). |
| A token meant for cluster A leaks to cluster B | Identity is per-request, per-cluster; the client is resolved from the operation's cluster and no shared credential is used (FR-S4-031, Art. V). |
| Silent fallback hides a misconfigured registry | An empty intersection and an unknown cluster are explicit, audited denials (FR-S4-012/013, AC-S4-002/003). |
| Impersonation is over-broad (e.g. cluster-admin) | The server's SA on each cluster is scoped to impersonate only the caller's subject/groups; RBAC negative test (AC-S4-005, Art. V). |
| The acceptance cluster is not cleaned up | The acceptance step creates and **tears down** the disposable cluster in one script (§11 Q3). |
