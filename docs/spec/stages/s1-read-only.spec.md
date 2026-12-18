# Spec — S1 Read-only

- **Version:** 0.1.0
- **Stage:** S1
- **Status:** Implemented
- **Constitution:** [../constitution.md](../constitution.md)
- **Product spec:** [../product-spec.md](../product-spec.md)
- **Predecessor:** [s0-foundations.spec.md](s0-foundations.spec.md) — Verified

## 1. Stage goal

Turn the S0 walking skeleton into a real, governed **read/observation surface** over a live Luban CI cluster.

By the end of S1 the server reads — under the caller's identity — workflow runs and history, the ArgoCD application inventory, the Dagster platform and code-location registries, the tenant namespace inventory, and a reconstructed cluster-scope configuration. Every read is scoped to the caller's tenants and flows through the same audit/trace pipeline as S0.

**S1 exposes no mutating capability.** It submits nothing, mutates nothing, and holds no workflow-write privilege (Art. III, Art. V).

## 2. In scope

- Read-only RBAC for the server ServiceAccount: an allowlisted read ClusterRole.
- A server-side Kubernetes/Argo **read client** using the in-cluster identity.
- Read capabilities for: workflow runs & history; ArgoCD applications/appprojects; Dagster platform registry; Dagster code-location registry; tenant namespaces; cluster configuration (reconstruction).
- **Server-side tenant isolation** on every read.
- New machine-readable contracts and Pydantic models for the read payloads.
- A `cluster` dimension on every read, resolved from configuration.

## 3. Out of scope

- Any mutating capability — workflow submission, promotion, `register-*` (S2).
- In-process template `render-plan` — deferred to S2 alongside apply (product spec §7.2).
- Multi-cluster reads beyond carrying/echoing the `cluster` dimension (S4).
- Real risk-tier enforcement, approval, and rate limiting (S3).
- AIOps tool-gateway / mcp-broker registration (S5).
- Displaying the *requesting principal* on workflow runs — Luban CI records no such attribution labels today (see §7).

## 4. Requirements

### 4.1 Authorization & RBAC

- **FR-S1-010** Grant the server ServiceAccount a dedicated **read-only ClusterRole** allowlisting exactly: `argoproj.io/{workflows,workflowtemplates,clusterworkflowtemplates,applications,appprojects}` and `""/{configmaps,namespaces}` with verbs `get`/`list`/`watch` only — **no mutating verb on any resource, and no access to `secrets`** (Art. V).
- **FR-S1-011** Retain the S0 namespace Role (read its own ConfigMaps); the ClusterRole is additive and must not broaden write access.

### 4.2 Platform read client

- **FR-S1-020** Implement a server-side Kubernetes/Argo read client authenticated by the pod's in-cluster ServiceAccount identity. The stdio bridge MUST NOT hold cluster credentials (Art. V).
- **FR-S1-021** Resolve the target `cluster` from `luban-config` `cluster_map` and the identity context — **never from a raw, caller-supplied argument** (Art. VIII).
- **FR-S1-022** Fail **closed** with a clear, distinct error for each failure class — cluster unreachable, RBAC denied, and target not found — and record every failure in the audit trail.

### 4.3 Read capabilities & discovery

- **FR-S1-030** **Workflow runs & history** — list workflow runs in a namespace with filters (project / environment / phase / time window) and fetch a single run, over `argoproj.io/v1alpha1` `Workflow` in `ci-*` and `luban-ci` namespaces. History is **best-effort**: the response echoes the retention window and no durability is promised.
- **FR-S1-031** **Application inventory** — list ArgoCD `Application`s and `AppProject`s with sync and health status.
- **FR-S1-032** **Platform registry** — read the gateway `<app>-registry` ConfigMap (`registry.json`) and expose its `platforms`.
- **FR-S1-033** **Code-location registry** — read the platform `dagster-workspace` ConfigMap (`workspace.yaml`) and expose its `load_from` entries.
- **FR-S1-034** **Tenant namespaces** — list tenants derived from ArgoCD `AppProject`s (`<env>-<project>`), cross-referenced with the `ci-*` / `snd-*` / `prd-*` namespaces.
- **FR-S1-035** **Cluster configuration** — reconstruct the merged configuration from `luban-config` (system) plus the app-type ConfigMaps using the provisioner's layering rules, exposed as `luban://config/cluster` and **labeled `scope: cluster` and "reconstruction"** (not a source of truth). Per-project/per-app overlays are out of scope — they live in GitOps (deferred to S2 with `render-plan`).
- **FR-S1-036** Every read capability is a catalog entry (`kind` resource or tool) with `risk_tier: read_only` and an `operation_kind`; the catalog validates against `tool-catalog.schema.json` (Art. X).
- **FR-S1-037** **Discovery via ArgoCD** — derive projects/tenants from `AppProject`s (`<env>-<project>`) and the application/registry inventory from `Application`s (`<env>-<project>-<app>`), resolving registry namespaces from each Application's `spec.destination.namespace` and treating the shared `gateway` namespace as an additional candidate. Discovery MUST NOT rely on a caller-supplied namespace (Art. VIII).

### 4.4 Tenant isolation

- **FR-S1-040** Enforce tenant scoping **server-side** on every read using the identity-context tenant grants: a caller scoped to project X cannot read project Y's data — uniformly across all read capabilities (Art. I, Art. VIII).
- **FR-S1-041** Derive the project→namespace mapping deterministically (`ci-<slug(project)>`, `<env>-<slug(project)>`), ported from the dispatcher's scope derivation so reads and CI agree.
- **FR-S1-042** Keep this coarse: the platform remains the source of truth for authorization beyond tenant narrowing (Art. II).

### 4.5 Contracts & models

- **FR-S1-050** Define JSON Schemas (draft 2020-12) for the new payloads — workflow summary, application summary, platform registry, code-location registry, tenant, cluster configuration — with Pydantic models mirroring them and contract tests guarding drift (Art. VII).

### 4.6 Observability & audit

- **FR-S1-060** Every read emits exactly one audit event and one OpenTelemetry span, correlated by `trace_id`, reusing the S0 pipeline (Art. IX). Reads are inline (not `Operation`s — Art. IV governs mutations only).

### 4.7 Transports

- **FR-S1-070** The read surface is exposed identically over the stdio bridge and streamable HTTP, sharing one catalog and semantics (Art. I).

### 4.8 Documentation

- **FR-S1-080** Document the read surface for both consumer classes: architecture/concepts notes covering the read boundary and tenant model, a reference of the read capabilities and their configuration keys, and the stage's changelog/README status.

## 5. Acceptance criteria

- **AC-S1-001** Reads succeed against a live Luban CI cluster for all six surfaces (workflows, applications, platform registry, code-location registry, tenants, cluster config).
- **AC-S1-002** The ClusterRole grants no mutating verb on any resource and no access to `secrets` (RBAC negative test).
- **AC-S1-003** A caller scoped to project X receives only project X data; a read naming project Y is denied.
- **AC-S1-004** Every read produces exactly one audit event and one span, correlated by `trace_id`.
- **AC-S1-005** All new payloads validate against the shared contracts.
- **AC-S1-006** Both transports return identical results for the same read and caller.
- **AC-S1-007** The stdio bridge serves reads with only a caller token and holds no cluster credentials.
- **AC-S1-008** A caller-supplied cluster target that is not the resolved cluster is rejected (cluster is resolved server-side).

## 6. Constitution compliance

| Article | How S1 honors it | Requirements |
|---|---|---|
| I — One governed surface | Reads flow through the same `Runtime` pipeline; both transports share one catalog | FR-S1-036/040/070 |
| II — Platform is authz source of truth | Coarse tenant narrowing only; no RBAC re-implementation | FR-S1-042 |
| III — Trigger and observe only | Read client is observational; nothing is submitted or mutated | (scope §3) |
| IV — Async by nature | Reads are inline, not operations; no blocking writes introduced | FR-S1-060 |
| V — Least privilege | Allowlisted read ClusterRole; no secrets; bridge holds no creds | FR-S1-010/011/020 |
| VI — Multi-cluster ready | `cluster` carried on every read, resolved from config | FR-S1-021 |
| VII — Versioned contracts | New payloads defined as schemas with contract tests | FR-S1-050 |
| VIII — Safe by default | No free-form targets; cluster resolved server-side; tenant-scoped | FR-S1-021/040/041 |
| IX — Auditable | Audit event + span per read | FR-S1-060 |
| X — Risk-tiered, policy-driven | Every read declares `risk_tier: read_only` | FR-S1-036 |

## 7. Assumptions & dependencies

- A reachable Luban CI cluster (the `orbstack` context for local verification) with the S0 core resources present.
- `luban-config` and the app-type ConfigMaps are readable by the server ServiceAccount.
- ArgoCD `Application`/`AppProject` CRDs are installed and reading the `argocd` namespace is acceptable.
- **No attribution labels exist** (`luban.io/requested-by` etc.), so runs cannot be attributed to a requester in S1; this is recorded for S2/S3 when the server itself submits work.

## 8. Resolved decisions

1. **Discovery via ArgoCD.** The server learns projects/tenants and the application/registry inventory from ArgoCD — `AppProject`s (`<env>-<project>`) and `Application`s (`<env>-<project>-<app>`), resolving registry namespaces from each Application's `spec.destination.namespace` (the shared `gateway` namespace being an additional candidate). No change to Luban CI is required: the mapping already lives on the `Application`/`AppProject` objects (see FR-S1-037).
2. **Cluster-scope config only.** S1 exposes only the global/system merge (`luban-config` + app-type ConfigMaps) as `luban://config/cluster`, labeled `scope: cluster` and "reconstruction". Per-project/per-app overlays live in GitOps and are deferred to S2 with `render-plan` (see FR-S1-035).
3. **Best-effort workflow history.** Given TTLs (30 min–24 h), S1 treats workflow history as best-effort: the response echoes the retention window and promises no durability. Durable/archived history is recorded as a separate observability work item for a later stage.
