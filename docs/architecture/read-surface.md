# The read surface

S1 turns `luban-ci-mcp` from a walking skeleton into a **governed read/observation
surface** over a live Luban CI cluster (see
[../spec/stages/s1-read-only/spec.md](../spec/stages/s1-read-only/spec.md)). This
note covers where the data comes from, how the target cluster is chosen, and how
failures behave. The tenant model is described separately in
[../concepts/tenancy.md](../concepts/tenancy.md).

## One boundary: `PlatformClient`

Every read goes through a single interface — `PlatformClient` in
[`src/luban_ci_mcp/platform.py`](../../src/luban_ci_mcp/platform.py):

| Method | Reads |
|---|---|
| `list_workflows` / `get_workflow` | `argoproj.io/v1alpha1` `Workflow` |
| `list_applications` / `list_appprojects` | `argoproj.io/v1alpha1` `Application` / `AppProject` |
| `get_configmap` | Core `ConfigMap` |
| `list_namespaces` | Core `Namespace` |

Nothing above this interface knows about the Kubernetes API. `KubernetesPlatformClient`
implements it with the pod's **in-cluster ServiceAccount** identity; a future Luban CI
control-plane API can replace it without changing any tool schema (Art. III).

## Governance is inherited, not re-implemented

Each read is a catalog entry with `risk_tier: read_only` and is dispatched through the
same `Runtime.call()` pipeline as every other capability — identity → policy → coarse
authorization → **tenant narrowing** → audit → trace. There is no second path
(Art. I). Reads are **inline**: they return a result, not an `Operation` handle, since
[Art. IV](../spec/constitution.md) governs mutations only.

## Discovery via ArgoCD

The server never trusts a caller-supplied namespace to find its targets (Art. VIII).
It learns them from ArgoCD, mirroring how Luban CI provisions:

- **Projects/tenants** come from `AppProject`s named `<env>-<project>` (e.g. `snd-payments`).
- **Applications** come from `Application`s named `<env>-<project>-<app>` (e.g. `snd-payments-api`).
- Each `Application`'s `spec.destination.namespace` (`<env>-<project>`) resolves the
  **registry namespace**; the shared `gateway` namespace is an additional candidate.

This mapping already lives on the ArgoCD objects, so S1 needs no change to Luban CI.

## Cluster resolution

The `cluster` dimension is resolved **server-side** on every read, from the
`luban-config` `cluster_registry` intersected with the caller's granted clusters
(Art. VI; the cluster grant is a coarse, fail-closed guard — the target cluster's
own RBAC stays the source of truth). A caller-supplied `cluster` is accepted only
when it equals the resolved cluster; otherwise the read is rejected
(`scope_violation`) — the read never trusts a raw target (Art. VIII, AC-S1-008).

## Error semantics

Reads **fail closed** with a distinct, audited code — they never silently degrade to
an empty result when the caller/dependency was actually denied:

| Code | Raised when |
|---|---|
| `cluster_unreachable` | The API is unreachable, no granted cluster is registered, or `cluster_registry` is missing/invalid. |
| `rbac_denied` | The ServiceAccount is not permitted to read the resource (HTTP 403). |
| `not_found` | The target resource does not exist (HTTP 404). |
| `scope_violation` | The target is outside the caller's tenant scope, or a caller-supplied cluster does not match the resolved one. |

Every failure emits one audit event (`result_status: error`) and one span carrying
`mcp.error` (Art. IX).
