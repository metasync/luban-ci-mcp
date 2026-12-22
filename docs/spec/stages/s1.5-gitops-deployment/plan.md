# Plan — S1.5 GitOps Deployment

- **Version:** 0.1.0
- **Stage:** S1.5
- **Spec:** [S1.5 spec](spec.md)
- **Status:** Verified

## 1. Approach

Keep the S0/S1 server unchanged and replace only its **delivery**: the flat `manifests/` directory becomes a Kustomize `deploy/` tree — a shared `base/` plus `overlays/{snd,prd}/` — and per-environment ArgoCD `Application`s reconcile each overlay. Build and deploy move behind a suite-standard `Makefile` + `Makefile.env`, so the same `make build` / `make deploy` verbs work across every Luban product.

The design is deliberately **backend-agnostic to the server**: nothing in `src/` changes (Art. III). The stage is verified against the **local** (`orbstack`) cluster by deploying the `snd` overlay and running a deploy-based smoke that drives the real in-cluster `ServiceAccount` path — the same path ArgoCD would use in a real environment.

## 2. Technology choices

| Concern | Choice | Rationale |
|---|---|---|
| Manifest templating | Kustomize (v5.5.0) | The suite convention; no Helm for app deployments. |
| GitOps controller | ArgoCD | The suite's reconciler; `Application` per env. |
| Image registry | Harbor (`harbor.luban.metasync.cc/luban-ci`) | Matches `luban-ci` / `dagster-gateway`. **Superseded (0.2.0):** moved to Quay (`quay.io/luban-ci`) for public pulls. |
| Build/deploy driver | `Makefile` + `Makefile.env` | The suite's `include Makefile.env` + `export` pattern. |
| Exposure | Gateway API `HTTPRoute` (`gateway.networking.k8s.io/v1`) | The cluster's ingress model (Envoy Gateway via `luban-gateway`); no `Ingress`. |
| Local cluster | orbstack (local k8s) | The user-mandated local verification target. |

## 3. Design

### 3.1 Tree

```
deploy/
├── base/                     # env-agnostic: no namespace, host, or image tag
│   ├── kustomization.yaml    # resources + labels transformer
│   ├── serviceaccount.yaml
│   ├── rbac.yaml             # namespace Role + read-only ClusterRole (+ bindings)
│   ├── configmap.yaml
│   ├── deployment.yaml
│   ├── service.yaml
│   └── httproute.yaml
├── overlays/
│   ├── snd/                  # namespace snd-luban-ci-mcp; orb.local host; Auto-sync
│   │   ├── kustomization.yaml
│   │   ├── namespace.yaml
│   │   └── configmap.yaml    # OTEL service name patch
│   └── prd/                  # namespace prd-luban-ci-mcp; public host; manual
│       ├── kustomization.yaml
│       ├── namespace.yaml
│       └── configmap.yaml
└── argocd/
    ├── snd-luban-ci-mcp.yaml # automated (prune + selfHeal)
    └── prd-luban-ci-mcp.yaml # manual
```

### 3.2 Base and overlays

- The base owns the resource **bodies** and applies the shared labels via a `labels:` transformer (`app.kubernetes.io/name: luban-ci-mcp`, `app.kubernetes.io/part-of: luban`, `includeSelectors: true`, `includeTemplates: true`) — so `spec.selector`, pod-template labels, and the `Service` selector are injected, never hand-maintained.
- Because the namespace is env-scoped, the `Role`/`RoleBinding` `metadata.namespace` (and the binding `subjects[].namespace`) are **removed from the base** and set by each overlay via patches; the overlay `namespace:` also stamps the remaining namespaced resources.
- Each overlay sets: the `HTTPRoute` hostname (`op: replace`), the ConfigMap patch, the image tag (`images:` → `newName`/`newTag`), and (prd) `replicas`.

### 3.3 ArgoCD contract

| Field | snd | prd |
|---|---|---|
| `metadata.name` | `snd-luban-ci-mcp` | `prd-luban-ci-mcp` |
| `spec.project` | `snd-luban-ci-mcp` | `prd-luban-ci-mcp` |
| `spec.source.path` | `deploy/overlays/snd` | `deploy/overlays/prd` |
| `spec.destination.namespace` | `snd-luban-ci-mcp` | `prd-luban-ci-mcp` |
| `spec.syncPolicy` | `automated` (prune + selfHeal) | manual |
| `spec.syncPolicy.syncOptions` | `[CreateNamespace=true, ServerSideApply=true]` | same |

### 3.4 Makefile targets

`include Makefile.env` + `export`, then: `build` (uv build), `build-image`/`push-image`/`login` (Harbor), `render` (`kustomize build $(OVERLAY)`), `deploy` (`render | kubectl apply`), `undeploy`, `verify` (assert the env has deploy/svc/sa/configmap/httproute + the ClusterRole), `argocd-apply` (`kubectl apply -f deploy/argocd/$(ENV)-$(APP_NAME).yaml`), plus `sync`/`lint`/`fmt`/`test`/`serve`.

### 3.5 Cross-check with the suite

| Concern | `luban-ci` / `dagster-gateway` | `luban-ci-mcp` (this stage) |
|---|---|---|
| Makefile pattern | `include Makefile.env` + `export` | same |
| Registry / image | `harbor.luban.metasync.cc/luban-ci/<image>:<ver>` | same |
| GitOps layout | Kustomize base + `overlays/{snd,prd}` | `deploy/base` + `deploy/overlays/{snd,prd}` |
| ArgoCD Application | `<env>-<project>-<app>`, path `app/overlays/<env>` | `<env>-luban-ci-mcp`, path `deploy/overlays/<env>` |
| Namespace | `<env>-<project>` | `<env>-luban-ci-mcp` |
| Exposure | Gateway API `HTTPRoute` (Envoy Gateway) | `HTTPRoute` via `luban-gateway` |
| snd / prd sync | snd auto, prd manual | snd auto, prd manual |

**Sanctioned deviations:** `luban-ci` templates an app *inside* a project (`<env>-<project>-<app>`, path `app/overlays/<env>`), whereas `luban-ci-mcp` is a single first-class service, so it names itself env-scoped (`<env>-luban-ci-mcp`) and keeps its overlays under `deploy/overlays/<env>`. The naming/sync/policy conventions are otherwise identical (see §8 of the spec).

## 4. Testing strategy

- **Render tests** — `kustomize build` both overlays; assert namespace, injected labels, RBAC subject namespaces, image tag, hostname, and replicas (AC-S1.5-001).
- **RBAC negative test** — the existing test now reads `deploy/base/rbac.yaml`; still asserts no mutating verb and no `secrets` (AC-S1.5-004).
- **Local-cluster acceptance** — `make deploy ENV=snd` on `orbstack`, then the deploy-based smoke over Streamable HTTP from the pod (AC-S1.5-002/003).
- **Regression test** — a unit test pins the in-cluster loader call so the deploy-found defect cannot recur (AC-S1.5 via FR-S1.5-051).

## 5. Rollout

1. Author `deploy/` (base + overlays + ArgoCD Applications).
2. Add `Makefile.env`; rewrite the `Makefile` to the suite pattern.
3. Move `manifests/` → `deploy/base/`; update tests; delete the old tree.
4. `make deploy ENV=snd` to orbstack; run the deploy-based smoke; fix + regression-test anything it surfaces.
5. Update docs (`README`, `CHANGELOG`, prior stage artifacts) and flip the stage status per the [status convention](../../../README.md#status-tracking).

## 6. Risks & mitigations

| Risk | Mitigation |
|---|---|
| Cross-env drift between overlays | Shared `base/` owns all bodies; overlays only override namespace/host/tag/replicas; render tests assert the deltas. |
| RBAC broadened by the move | RBAC moved verbatim; the negative test (`deploy/base/rbac.yaml`) still guards verbs and `secrets`. |
| Wrong `HTTPRoute` API group | Pin `gateway.networking.k8s.io/v1` (the version `luban-bootstrapper` installs and the cluster serves). |
| In-cluster path only exercised in prod | The deploy-based smoke runs the real in-cluster `ServiceAccount` path locally on orbstack. |
| Divergence from suite conventions | The §3.5 cross-check records the exact conventions and any sanctioned deviation. |
