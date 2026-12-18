# Plan — S1 Read-only

- **Version:** 0.1.0
- **Stage:** S1
- **Spec:** [s1-read-only.spec.md](s1-read-only.spec.md)
- **Status:** Implemented

## 1. Approach

Extend the S0 governed runtime with a **read-only platform client** and register the read capabilities into the existing pipeline. Because S0 already routes every capability through `Runtime.call()` (identity → policy → coarse authorization → audit → trace), S1 inherits governance for free: the work is *where the data comes from*, *who may see it*, and *how it is contracted* — not a new governance path (Art. I).

The read client sits behind a small interface so a future Luban CI control-plane API can replace the Kubernetes/Argo calls without changing any tool schema — the same "backend swap, not a rewrite" property S0 established for writes (product spec §7.1).

Tenant isolation is the one genuinely new governance concern: S1's ServiceAccount reads *broadly* (all `ci-*` namespaces, `argocd`, `luban-ci`), so the server — not Kubernetes RBAC — narrows every result to the caller's tenant grants. This is deliberately documented as **coarse filtering over a read-only identity**, consistent with Art. II (the platform stays the source of truth for authorization; the server only narrows).

## 2. Technology choices

| Concern | Choice | Rationale |
|---|---|---|
| Language / build | Python 3.12, `uv`, `hatchling` | Continuity with S0. |
| Kubernetes client | Official `kubernetes` Python client | In-cluster auth; typed list/get; CRDs (Argo `Workflow`/`Application`/`AppProject`) via the custom-objects API. |
| Config reconstruction | Port the provisioner's layering rules | Parity with `config.py` / `io.py` so the reconstructed view matches provisioning. |
| Testing | Vendored fixtures + a live-cluster acceptance test | Deterministic CI; one real-cluster proof for AC-S1-001. |

## 3. Design

### 3.1 Read boundary

A single interface — `PlatformClient` — exposes the reads the capabilities need:

- `list_workflows(namespace, filters)`, `get_workflow(namespace, name)`
- `list_applications(namespace)`, `list_appprojects(namespace)`
- `get_configmap(namespace, name)`
- `list_namespaces(label_selector)`

Implemented by `KubernetesPlatformClient`. Nothing above the interface knows about the Kubernetes API, keeping Art. III's boundary explicit.

### 3.2 Governance inheritance

Each read is registered as a catalog capability (`kind` resource or tool, `risk_tier: read_only`) and dispatched through `Runtime.call()`. There is no second path (Art. I). Reads are **inline** — they return a result, not an `Operation` handle, since Art. IV applies to mutations.

### 3.3 Tenant scope

A `TenantScope` is applied inside the runtime, after a read returns:

- The caller's identity context yields the tenant grants (projects).
- `TenantScope.project_to_namespaces(project, environment)` derives `ci-<slug>` / `<env>-<slug>` using the dispatcher's slug rule (ported).
- Results are filtered to the granted namespaces; a read that *names* a non-granted project/environment is denied (fail closed).

### 3.4 Cluster resolution

The `cluster` dimension is resolved from `luban-config.cluster_map` and the identity context (Art. VI). A caller-supplied cluster value is validated against the resolved set and rejected if it does not match (Art. VIII) — the read never trusts a raw target.

### 3.5 Capabilities & contracts

| Capability | Source | Shape |
|---|---|---|
| Workflow runs & history | `Workflow` CR in `ci-*` / `luban-ci` | resource (+ read tool for filtered listing); best-effort window |
| Application inventory | `Application` / `AppProject` CR in `argocd` | resource |
| Platform registry | `<app>-registry` ConfigMap | resource |
| Code-location registry | `dagster-workspace` ConfigMap | resource |
| Tenant namespaces | `AppProject`s (`<env>-<project>`) + `Namespace`s | resource |
| Cluster configuration | `luban-config` + app-type ConfigMaps (reconstructed, `scope: cluster`) | resource |

New JSON Schemas are added under `shared/contracts/schemas/` with Pydantic models mirroring them and contract tests (Art. VII).

### 3.6 Discovery

The read client learns its targets from ArgoCD rather than a caller-supplied namespace (Art. VIII):

- Projects/tenants come from `AppProject`s named `<env>-<project>`.
- The application inventory comes from `Application`s named `<env>-<project>-<app>`.
- Each Application's `spec.destination.namespace` (`<env>-<project>`) resolves the registry namespace; the shared `gateway` namespace is treated as an additional candidate.

This mirrors how Luban CI itself provisions (`apply_appproject.sh` / `apply_application.sh`), so no change to Luban CI is needed.

### 3.7 Error semantics

Distinct, audited, fail-closed errors for: cluster unreachable, RBAC denied, not found, and scope violation. No read silently degrades to empty when it was actually denied.

## 4. Testing strategy

- **Contract tests** — every new payload validates against its schema.
- **Unit tests** — each read against vendored fixtures (recorded CR / ConfigMap JSON); no live cluster needed.
- **Tenant isolation tests** — cross-project reads are denied; own-project reads pass.
- **RBAC negative test** — the ClusterRole has no mutating verb and no `secrets` access.
- **Live-cluster acceptance** — one end-to-end run on the `orbstack` context proves AC-S1-001.

## 5. Rollout

1. Add the ClusterRole + ClusterRoleBinding manifests.
2. Extend the read client and register capabilities; `make deploy`.
3. Verify reads against the live cluster; flip S1 tasks and stage status (Proposed → Implemented → Verified) per the [status convention](../../README.md#status-tracking).

## 6. Risks & mitigations

| Risk | Mitigation |
|---|---|
| Broad read SA weakens tenant isolation | Server-side `TenantScope`; explicit deny on cross-tenant targets; negative tests. |
| Registry discovery is undefined | **Resolved:** discover from ArgoCD `AppProject`s / `Application`s (`spec.destination.namespace`); no Luban CI change (see §3.6, FR-S1-037). |
| Workflow history is TTL-bounded | Document "history" as best-effort; echo the retention window; surface only the available window. |
| Cluster config is a reconstruction | Label the payload `scope: cluster` + "reconstruction"; never present it as authoritative. |
