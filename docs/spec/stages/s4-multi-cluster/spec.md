# Spec — S4 Multi-cluster

- **Version:** 0.1.0
- **Stage:** S4
- **Status:** In progress
- **Constitution:** [../constitution.md](../../constitution.md)
- **Product spec:** [../product-spec.md](../../product-spec.md)
- **Predecessor:** [S3.5 spec](../s3.5-governed-prod/spec.md) — Verified

## 1. Stage goal

Make the **cluster dimension real end to end**. Article VI requires a
`target_cluster` dimension in the operation and identity models "from day one,
even when v1 registers only a single cluster," and §9 of the product spec states
that "adding a second cluster later is a registration step, not a refactor."
S4 delivers that step: a **fail-closed cluster registry**, **cluster-scoped
resolution and authorization**, **cluster-aware routing**, and **per-cluster
caller identity** — proven by a two-cluster live acceptance.

Today the cluster dimension is **carried but not honoured**:

- `Target.cluster` and `IdentityContext.clusters` exist and are authorized in
  `authorize()`, but [`resolve_cluster()`](../../../../src/luban_ci_mcp/platform.py)
  **silently falls back to the first registered cluster** (`sorted(cluster_map)[0]`)
  when the principal's grants do not intersect the map — an implicit,
  non-deterministic default rather than a governed decision.
- The live `luban-config` `cluster_map` **conflates environment names with cluster
  names** (`{"snd": "https://kubernetes.default.svc", "prd": "...svc"}`), so the
  only "cluster" the server can resolve is the one it already runs in.
- [`ArgoOperationBackend`](../../../../src/luban_ci_mcp/operations.py) and
  [`KubernetesPlatformClient`](../../../../src/luban_ci_mcp/platform.py) each hold
  **one** in-cluster client: the resolved cluster is stamped on the plan/labels
  but never used to *route* — every submit/poll hits the local cluster.
- There is no **cluster registry** and no **per-cluster authentication**: the
  server talks only to its own API server under its own ServiceAccount.

S4 closes these gaps with **four concerns**:

1. a **fail-closed cluster registry** that replaces the env-name→URL conflated
   map and the silent first-entry fallback,
2. **cluster-scoped resolution & authorization** — the target cluster is one the
   principal is granted *and* the registry knows, or the call is denied,
3. **cluster-aware routing** — the resolved cluster selects the API client used
   for submit/poll/status, and
4. **per-cluster caller identity** — each cluster request carries the caller's
   identity (forwarded bearer token when the cluster is OIDC-enabled; otherwise
   impersonation of the caller's subject/groups under the server's SA), so each
   cluster's RBAC stays the source of truth (Art. II, Art. V).

All of it flows through the **same** `Runtime.call()` pipeline (Art. I); no
handler branches on the cluster.

## 2. In scope

- A **fail-closed cluster registry**: a configuration-backed map from a
  **logical cluster name** to a connection descriptor (API server URL and/or
  kube-context/secret reference). An unregistered or unknown cluster is a
  **denial**; the server MUST NOT silently substitute another cluster.
- **Cluster-scoped resolution**: [`resolve_cluster()`](../../../../src/luban_ci_mcp/platform.py)
  resolves strictly from the principal's granted `clusters` ∩ the registry; an
  empty intersection denies (no "first registered" fallback) and a caller-supplied
  `target.cluster` is accepted only when it resolves to an authorized cluster
  (Art. VI, Art. VIII).
- **Cluster-aware routing**: the resolved cluster selects the API client used to
  submit a workflow and to poll/read it back, over **that cluster's** API server.
- **Per-cluster caller identity**: the server presents the caller's identity to
  each cluster — forward the bearer token where the cluster API is OIDC-enabled
  against Keycloak, otherwise **impersonate** the caller's subject/groups via the
  server's ServiceAccount on that cluster; no shared, broad credential (Art. V).
- **Operation ↔ cluster correlation**: every submission stamps the resolved
  cluster (as a label and on the `Operation`/`RenderPlan`), and
  `get_operation`/poll/result/cancel route back to the cluster the operation was
  submitted to.
- **Observability & audit**: spans and audit events carry the resolved cluster;
  a cluster resolution/authorization denial is audited exactly once with a
  machine-readable reason (Art. IX).
- **Gray-fail semantics**: a cluster that is registered and authorized but
  unreachable surfaces as a distinct, audited error (`cluster_unreachable`) —
  never a silent redirect to another cluster.
- **Documentation**: the cluster registry, the per-cluster authentication model,
  and the procedure to register a new cluster (Art. VI: "a registration step").
- **Two-cluster live acceptance**: a **disposable second cluster** (k3d/kind) is
  provisioned, registered, and used to prove that a write whose target cluster is
  the second cluster is submitted and observed **on that cluster**; the cluster is
  torn down afterwards.

## 3. Out of scope

- **Cross-cluster fan-out** (one call mutating several clusters) and
  **multi-cluster promotion** orchestration (owned by the promotion template).
- **Cluster lifecycle management** (creating/upgrading clusters) — S4 *registers*
  clusters, it does not provision them; the disposable acceptance cluster is a
  test fixture, not a product capability (Art. III).
- **A global control-plane / federation plane.** The server keeps a stateless
  cluster registry; it does not become a fleet controller.
- **Externalizing policy to `policy-center`** — S5.
- **A shared cluster-wide mutating verb or cross-cluster credential** (Art. V).
- **Region/failure-domain placement or scheduling semantics** beyond selecting a
  registered cluster.

## 4. Requirements

### 4.1 Fail-closed cluster registry

- **FR-S4-010** The server MUST resolve clusters from a **registry** that maps a
  logical cluster name to a connection descriptor. A cluster that is not in the
  registry MUST be treated as **unavailable** and the call **denied**; the server
  MUST NOT fall back to another (default/first) cluster (Art. VI, Art. VIII).
- **FR-S4-011** The registry MUST separate **cluster identity** from
  **environment** (the current `cluster_map` conflates the two); a cluster name is
  a stable identifier, not an environment alias. The registry is server-side
  configuration, never caller-supplied.

### 4.2 Cluster-scoped resolution & authorization

- **FR-S4-012** [`resolve_cluster()`](../../../../src/luban_ci_mcp/platform.py)
  MUST resolve the target cluster **strictly** as the intersection of the
  principal's granted `clusters` and the registered clusters. An **empty
  intersection is a denial** — no silent "first registered" fallback.
- **FR-S4-013** A caller-supplied `target.cluster` (or `cluster` argument) MUST be
  accepted only when it equals the resolved, authorized cluster; otherwise the
  call is denied (`scope_violation`) and audited, and no workflow is submitted
  (Art. VIII).
- **FR-S4-014** The cluster grant check remains a **coarse, fail-closed** guard in
  the single `Runtime.call()` pipeline; the target cluster's own RBAC stays the
  source of truth (Art. I, Art. II).

### 4.3 Cluster-aware routing

- **FR-S4-020** The resolved cluster MUST select the API client used to submit a
  workflow and to read it back; a submission for cluster *B* MUST reach cluster
  *B*'s API server and MUST NOT be created on the server's own cluster
  (AC-S4-001).
- **FR-S4-021** Poll/result/cancel MUST route to the cluster the operation was
  submitted to. `get_operation` for an operation created on cluster *B* MUST be
  read from cluster *B* (AC-S4-006).
- **FR-S4-022** The single-cluster `PlatformClient` is generalized to a
  **per-cluster client resolution**; the interface the capabilities depend on is
  unchanged (Art. I — no handler learns about clusters).

### 4.4 Per-cluster caller identity

- **FR-S4-030** Every cluster request MUST present the **caller's identity** to
  that cluster: forward the caller's bearer token where the cluster API is
  **OIDC-enabled** against Keycloak; otherwise **impersonate** the caller's
  subject (and groups) using the server's ServiceAccount on that cluster
  (product spec §8).
- **FR-S4-031** The server MUST NOT use a shared, broad credential to act on
  behalf of callers; the token/impersonation is per-request and per-cluster
  (Art. V). The server's own SA is used only to perform the impersonation call.
- **FR-S4-032** A cluster-local RBAC denial MUST surface as a distinct, audited
  error (`rbac_denied`), and MUST NOT be retried against another cluster or
  another identity (Art. II, Art. VIII).

### 4.5 Operation ↔ cluster correlation

- **FR-S4-040** Every mutating submission MUST stamp the **resolved cluster** as a
  workflow label so an `Operation` can be reconstructed from the workflow alone;
  `Operation.target.cluster` and `RenderPlan.cluster` MUST always be populated
  with the resolved cluster — never a caller-supplied value (Art. VI, Art. VIII).
- **FR-S4-041** Cluster resolution MUST be **deterministic**: identical identity +
  registry inputs yield the same resolved cluster.

### 4.6 Observability & audit

- **FR-S4-050** Every invocation's span and audit event MUST carry the resolved
  cluster; a cluster resolution/authorization/unreachable denial MUST be audited
  exactly once with a machine-readable `reason` and the attempted cluster
  (Art. IX).
- **FR-S4-051** A registered-but-unreachable cluster MUST surface as
  `cluster_unreachable` and MUST NOT be silently substituted with another cluster.

### 4.7 Contracts & configuration

- **FR-S4-060** Any contract additions required by the cluster dimension (for
  example the cluster label constant / registry shape) MUST be versioned and
  contract-tested; the existing `clusters` (identity), `target.cluster`
  (operation / render-plan) and `cluster` (audit) fields are reused (Art. VII).
- **FR-S4-061** New settings (registry source, per-cluster auth mode) are
  environment-driven under `LUBAN_CI_MCP_*` with safe defaults; no cluster value
  is hardcoded (FR-S0-020).

### 4.8 Transports

- **FR-S4-070** Cluster semantics are **identical** over the stdio bridge and
  streamable HTTP; the bridge holds **no** cluster credentials and resolves no
  cluster — it forwards the caller's token to the remote server (Art. I, Art. V).

### 4.9 Documentation

- **FR-S4-080** Document the cluster registry shape, the per-cluster
  authentication model (forwarded token vs. impersonation), and the procedure to
  register a new cluster, aligned with the Luban CI cluster topology.

## 5. Acceptance criteria

- **AC-S4-001** With **two** registered clusters, a write targeting cluster *B* is
  submitted to cluster *B* (never the local/default cluster); the returned
  `Operation.target.cluster` is *B*.
- **AC-S4-002** A cluster that is **not registered**, or is **not in the principal's
  grants**, is denied with a machine-readable reason and audited; **no** workflow
  is submitted.
- **AC-S4-003** When the principal's granted clusters do not intersect the
  registry, the call is denied — the server does **not** silently fall back to
  another cluster.
- **AC-S4-004** A caller with **no** cluster grants is denied (no default-cluster
  fallback).
- **AC-S4-005** Each cluster request presents the caller's identity (forwarded
  token or impersonation headers); a RBAC negative test shows no shared broad
  credential and a cluster-local denial surfaces as `rbac_denied`.
- **AC-S4-006** `get_operation` for an operation submitted to cluster *B* is read
  back from cluster *B* and reflects its phase.
- **AC-S4-007** Every operation/plan carries the resolved `target_cluster`; a
  caller-supplied cluster can never override the resolved one.
- **AC-S4-008** Every invocation emits a span and exactly one audit event carrying
  the resolved cluster; cluster denials carry cluster + reason.
- **AC-S4-009** Both transports return identical results for the same call and
  caller; the bridge holds no cluster credential.
- **AC-S4-010** Registering an additional cluster requires **no code change** —
  configuration plus a credential reference only (extension of Article VI).
- **AC-S4-011** A registered-but-unreachable cluster surfaces as
  `cluster_unreachable` and is **not** substituted by another cluster.

## 6. Constitution compliance

| Article | How S4 honors it | Requirements |
|---|---|---|
| I — One governed surface | Cluster resolution/authorization flows through the single `Runtime.call()` pipeline; no handler learns about clusters; both transports share semantics | FR-S4-014/022/070 |
| II — Platform is authz source of truth | The cluster grant check is a coarse fail-fast guard; each cluster's RBAC decides; a cluster-local denial is surfaced, never retried elsewhere | FR-S4-014/032 |
| III — Trigger and observe only | The server registers clusters and submits templates; it never provisions clusters (the acceptance cluster is a fixture) | §3 |
| IV — Async by nature | Cluster routing only changes *where* a `Workflow` is submitted/observed; the `Operation` handle is unchanged | FR-S4-020/021 |
| V — Least privilege | Per-request, per-cluster caller identity (token/impersonation); no shared broad credential; the bridge holds none | FR-S4-030/031/070, AC-S4-005 |
| VI — Multi-cluster ready | Realizes the mandate: a fail-closed registry, strict resolution, cluster-aware routing, and a registration-not-refactor extension | FR-S4-010/011/012/040, AC-S4-001/010 |
| VII — Versioned contracts | Reuses the existing `clusters`/`cluster` contract fields; any addition is versioned + contract-tested | FR-S4-060 |
| VIII — Safe by default | No silent cluster fallback; a caller-supplied cluster can never override; unattributable/unauthorized targets are denied | FR-S4-012/013/040 |
| IX — Auditable | Spans + exactly one audit event per invocation carrying the resolved cluster; denials carry cluster + reason | FR-S4-050/051 |
| X — Risk-tiered, policy-driven | Cluster resolution composes with the existing tier/policy pipeline; no tool hardcodes a cluster | FR-S4-014 |

## 7. Assumptions & dependencies

- A reachable Luban CI cluster (the `orbstack` context) holds the server's own
  namespace and the `luban-config` ConfigMap that backs the registry.
- At least **one** additional cluster is available **for acceptance** — a
  **disposable** `k3d`/`kind` cluster created and torn down during verification
  (§8 decision 2); steady-state v1 may still register a single cluster.
- An OIDC/identity provider (Keycloak) whose tokens carry the `luban_clusters`
  claim the server normalizes into `IdentityContext.clusters`; the target cluster
  API is either OIDC-enabled (token forwarded) or reachable via server-SA
  impersonation (product spec §8).
- A per-cluster credential reference is available to the server (a kubeconfig /
  service-account token or an impersonation-capable SA) as **server-side
  configuration** — never caller-supplied (Art. V, Art. VIII).

## 8. Resolved decisions

1. **The cluster registry is fail-closed and separates cluster identity from
   environment.** The conflated `cluster_map` (`snd`/`prd` → one URL) is replaced
   by a name→descriptor registry; an unknown cluster denies rather than falling
   back (FR-S4-010/011).
2. **Live acceptance uses a disposable second cluster.** A `k3d`/`kind` cluster is
   created, registered, exercised, and torn down to prove routing end to end —
   the product remains "registration, not refactor" (FR-S4-020, AC-S4-001/010).
3. **Per-cluster authentication forwards the caller identity.** Forward the
   bearer token where the cluster is OIDC-enabled; otherwise impersonate the
   caller's subject/groups via the server SA. Each cluster's RBAC stays the
   source of truth (FR-S4-030/031/032).
4. **No silent fallback, ever.** Resolution is strict and deterministic; an
   unauthorized/unknown/unreachable cluster is an explicit, audited denial
   (FR-S4-012/013/051).
5. **The capability interface is unchanged.** Cluster routing is a property of
   the client/backend resolution, not of any handler (FR-S4-022, Art. I).

## 9. Relationship to the product spec & stage numbering

This stage delivers product spec §10's **S4 — Multi-cluster ("Cluster dimension
end to end.")** and fulfils the §9 promise that "adding a second cluster later is
a registration step, not a refactor." It builds directly on S3.5 (which
established the governed write pipeline and the `prd` tier) and precedes S5
(AIOps integration / `policy-center`).

## 10. Constitution impact

**None.** Article VI already mandates the `target_cluster` dimension and names
multi-cluster a target deliverable; S4 is the stage that **realizes** it by
turning a carried-but-unused dimension into a fail-closed, routable one. Article
V already prohibits shared broad credentials, which the per-cluster
token/impersonation model honours. No amendment or version bump is required; the
product-spec §10 table already schedules S4.

## 11. Open questions (resolved at review)

1. **Registry storage — `luban-config`-backed (reshaped).** Keep the registry in
   the existing `luban-config` ConfigMap (`cluster_map` reshaped to
   name→descriptor); a CRD is deferred. Reuses S1's read path.
2. **Cluster authentication — forward when OIDC-enabled, else impersonate.**
   Decided (product spec §8); recorded per cluster in the registry descriptor.
3. **Acceptance cluster runtime — `k3d` (fallback `kind`).** Lightest option on
   the existing OrbStack/Docker host; disposable and scripted.
4. **Operation→cluster correlation — a workflow label.** Stateless and consistent
   with S2 reconstruction; a server-side mapping store is deferred.
5. **Migration of the live `cluster_map`.** The reshaped registry is a **breaking
   config change**; the deploy overlay and any existing `snd`/`prd` keys are
   migrated to real cluster names during rollout (plan §5).
