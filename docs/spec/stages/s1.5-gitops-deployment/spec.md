# Spec — S1.5 GitOps Deployment

- **Version:** 0.1.0
- **Stage:** S1.5
- **Status:** Verified
- **Constitution:** [../constitution.md](../../constitution.md)
- **Product spec:** [../product-spec.md](../../product-spec.md)
- **Predecessor:** [S1 spec](../s1-read-only/spec.md) — Implemented
- **Superseded by:** [S1.6 spec](../s1.6-deploy-cli/spec.md) — replaces the in-repo committed `deploy/` with a **generated** tree emitted into a separate app-gitops repo (§8.2 below).

## 1. Stage goal

Move `luban-ci-mcp` onto the **same GitOps-first, `make`-driven delivery model as the rest of the Luban product suite**: Kubernetes resources expressed as a Kustomize base with per-environment overlays, reconciled by ArgoCD, and built/deployed through suite-standard Makefile targets.

This stage adds **no product capability** — it changes *how the product is delivered*, so `make build` / `make deploy` behave consistently across `luban-ci` and its sibling products, and so the deployment pattern can be applied uniformly to every Luban product.

## 2. In scope

- A Kustomize `deploy/` tree: `base/` + `overlays/{snd,prd}/`.
- ArgoCD `Application` manifests (`deploy/argocd/`), one per environment.
- Env-scoped naming (`<env>-luban-ci-mcp`) consistent with the suite.
- A suite-standard `Makefile` + `Makefile.env`.
- Gateway API `HTTPRoute` exposure with env-scoped hostnames.
- Preserving least-privilege RBAC across the move.
- Local-cluster (`orbstack`) deploy verification.

## 3. Out of scope

- Any new MCP tool, resource, or capability (delivery only; Art. III).
- Any change to the read behavior, contracts, or schemas of S0/S1.
- Live production rollout — this stage verifies the **local** (`orbstack`) deploy path and authors the prd overlay/Application **without promoting**.
- A CI pipeline that runs the deploy (CI wiring is a later concern).

## 4. Requirements

### 4.1 GitOps layout

- **FR-S1.5-010** Deployable Kubernetes resources MUST be authored as a Kustomize **base** (`deploy/base/`) with **per-environment overlays** (`deploy/overlays/<env>/`); the base MUST carry no environment-specific namespace, hostname, or image tag.
- **FR-S1.5-011** Each overlay MUST set the target namespace, the HTTPRoute hostname, the image tag, and (where applicable) replica count, and MUST NOT duplicate base resource bodies.
- **FR-S1.5-012** Common metadata/labels (`app.kubernetes.io/name`, `app.kubernetes.io/part-of`) MUST be applied uniformly via a Kustomize `labels` transformer with `includeSelectors` and `includeTemplates`, so selectors and pod-template labels stay consistent.

### 4.2 Naming & ArgoCD contract

- **FR-S1.5-020** **Env-scoped naming**: the application namespace MUST be `<env>-luban-ci-mcp`, the ArgoCD `Application` name `<env>-luban-ci-mcp`, and `spec.project` `<env>-luban-ci-mcp` — matching the suite's `<env>-<project>` convention.
- **FR-S1.5-021** Each ArgoCD `Application` MUST set `spec.source.repoURL` to this repo, `spec.source.path` = `deploy/overlays/<env>`, `spec.destination.namespace` = the env namespace, and `syncOptions: [CreateNamespace=true, ServerSideApply=true]`.
- **FR-S1.5-022** `snd` MUST auto-sync (`automated` with `prune: true`, `selfHeal: true`); `prd` MUST be **manual** (no `automated` block).
- **FR-S1.5-023** The `HTTPRoute` MUST use `gateway.networking.k8s.io/v1`, parent `luban-gateway` in the `gateway` namespace, with an env-scoped hostname (`snd` → `snd-luban-ci-mcp.apps.k8s.orb.local`; `prd` → `luban-ci-mcp.apps.metasync.cc`).

### 4.3 RBAC preservation

- **FR-S1.5-030** The move MUST preserve least privilege: the namespace `Role` (ConfigMap reads) and the S1 read-only `ClusterRole` MUST be carried into `deploy/base/`, unchanged in effect — no mutating verb on any resource and no `secrets` access.

### 4.4 Suite-consistent tooling

- **FR-S1.5-040** Provide `Makefile.env` with the suite variables (`REGISTRY_SERVER`, `REGISTRY_NAMESPACE`, `IMAGE_NAME`, `VERSION`, `IMAGE`, `PLATFORM`, `ENV`, `APP_NAME`, `NAMESPACE`, `OVERLAY`) and a root `Makefile` that `include`s it and `export`s.
- **FR-S1.5-041** Provide the suite-standard targets `build`, `build-image`, `push-image`, `render`, `deploy`, `undeploy`, `verify`, and `argocd-apply` (plus the existing dev targets `sync`/`lint`/`fmt`/`test`/`serve`).
- **FR-S1.5-042** Image naming MUST follow `$(REGISTRY_SERVER)/$(REGISTRY_NAMESPACE)/$(IMAGE_NAME):$(VERSION)` (Harbor, `luban-ci` namespace) — the same shape used by `luban-ci` / `dagster-gateway`.
- **FR-S1.5-043** The deploy path MUST default to the local cluster (`ENV ?= snd`), and `make deploy` MUST apply the rendered overlay (`kustomize build $(OVERLAY) | kubectl apply -f -`).

### 4.5 Local-cluster verification & regression

- **FR-S1.5-050** The deployed server MUST construct its in-cluster client correctly; a deploy-based smoke MUST exercise the real in-cluster `ServiceAccount` identity end to end.
- **FR-S1.5-051** Any defect found only by the deploy-based smoke MUST be fixed and covered by a regression test.

### 4.6 Documentation

- **FR-S1.5-060** Document the deployment model for operators (README), record the change in `CHANGELOG.md`, correct stale `manifests/` path references in prior stage artifacts, and register this stage in the product spec.

## 5. Acceptance criteria

- **AC-S1.5-001** `kustomize build deploy/overlays/{snd,prd}` renders without error and resolves the namespace, injected labels, RBAC subject namespaces, image tag, hostname, and replicas per environment.
- **AC-S1.5-002** `make deploy ENV=snd` against the `orbstack` cluster yields a `Running`/`Ready` pod with passing `/healthz` and `/readyz` probes.
- **AC-S1.5-003** The seven read surfaces return accepted envelopes over Streamable HTTP from the **deployed pod** (real in-cluster `ServiceAccount` path).
- **AC-S1.5-004** Least-privilege RBAC is preserved — the RBAC negative test (no mutating verb, no `secrets`) passes against `deploy/base/rbac.yaml`.
- **AC-S1.5-005** The ArgoCD `Application` manifests conform to the suite contract (name / project / path / destination / syncPolicy) and parse as valid ArgoCD `Application`s.
- **AC-S1.5-006** The suite-standard `make` targets are present and `make build-image` produces `$(IMAGE)`.
- **AC-S1.5-007** The stage adds no new tool, resource, or contract — the S0/S1 catalog and schemas are unchanged.

## 6. Constitution compliance

| Article | How S1.5 honors it | Requirements |
|---|---|---|
| I — One governed surface | No new surface is added; delivery only | AC-S1.5-007 |
| II — Platform is authz source of truth | RBAC carried over unchanged; nothing re-implemented | FR-S1.5-030 |
| III — Trigger and observe only | No provisioning logic enters the server; delivery stays external | (scope §3) |
| V — Least privilege | Namespace `Role` + read-only `ClusterRole` preserved | FR-S1.5-030 |
| VI — Multi-cluster ready | Env-scoped overlays/Applications lay the multi-env groundwork | FR-S1.5-020/021/022 |
| VII — Versioned contracts | No contract change | AC-S1.5-007 |
| VIII — Safe by default | Targets resolved from the overlay, never free-form callers | FR-S1.5-011/043 |
| IX — Auditable / X — Risk-tiered | Unchanged by this stage | AC-S1.5-007 |

## 7. Assumptions & dependencies

- The `orbstack` context with the S0/S1 resources and CRDs present.
- `kustomize` (v5.5.0) and `kubectl` available locally.
- Harbor (`harbor.luban.metasync.cc`) for image naming; the local image store (orbstack) for verification. **Superseded (0.4.1):** the deployed image now comes from Quay (`quay.io/luban-ci/luban-ci-mcp`) — see [§8](#8-resolved-decisions).
- The platform ArgoCD reconciles these `Application`s once the repo is registered. **Live ArgoCD sync is not part of local verification** — the overlay was applied directly via `make deploy`.

## 8. Resolved decisions

1. **Env-scoped self-naming.** Adopt the suite's `<env>-<project>` convention: namespace / Application / project = `<env>-luban-ci-mcp` (chosen over a fixed `luban-ci-mcp` namespace to match `luban-ci` and its siblings).
2. **In-repo deploy tree.** Manifests live in this repo under `deploy/` (base + overlays + ArgoCD `Application`s), with `spec.source.path = deploy/overlays/<env>`, rather than in a separate `<app>-gitops` repository.
3. **Superseded (S1.6).** Decisions 1–2 above are revised by [S1.6](../s1.6-deploy-cli/spec.md): `deploy/` becomes a **generated** artifact rendered by the `deployer` CLI from a committed `deploy.yaml` and written into a separate app-gitops working directory (`-o/--output`) that is committed to its own gitops repo — which is what ArgoCD then reconciles. S1.5 remains the historical record of the first GitOps model; the Kustomize skeleton it introduced is carried forward as the S1.6 template.
4. **Image registry → Quay (0.4.1).** Supersedes the Harbor choice in §2/§7: the deployed image now comes from the public `quay.io/luban-ci/luban-ci-mcp` (declared in `deploy.yaml`), so the cluster needs no `imagePullSecret` or in-cluster registry DNS. Published with `make push-quay`; Harbor remains available as an internal alternative.
