# Tasks — S1.5 GitOps Deployment

- **Stage:** S1.5
- **Spec:** [S1.5 spec](spec.md)
- **Plan:** [S1.5 plan](plan.md)
- **Status:** Verified

Every task references the requirement(s) it satisfies. A task is done only when its "Done when" condition holds.

Status markers: ⬜ todo · 🚧 doing · ✅ done (see [Status tracking](../../../README.md#status-tracking)).

## Progress

| Milestone | Done | Total |
|---|---|---|
| M1 — GitOps layout | 4 | 4 |
| M2 — Suite-consistent tooling | 3 | 3 |
| M3 — RBAC & relocation | 2 | 2 |
| M4 — Local-cluster verification | 3 | 3 |
| M5 — Documentation & status | 3 | 3 |
| **Overall** | **15** | **15** |

Outstanding: none — all 15 tasks are ✅. Local verification (T-S1.5-031/032)
passed on the `orbstack` context on 2026-12-19: `make deploy ENV=snd` produced a
Ready pod and the deploy-based smoke returned 7/7 accepted read envelopes over
Streamable HTTP from the deployed pod.

## M1 — GitOps layout

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S1.5-001 | ✅ | Author `deploy/base/` (serviceaccount, rbac, configmap, deployment, service, httproute) with a `kustomization.yaml` carrying the shared labels transformer. | FR-S1.5-010, FR-S1.5-012 | Base owns all bodies; selectors and pod-template labels are injected by the transformer. |
| T-S1.5-002 | ✅ | Author `deploy/overlays/snd/` (namespace, kustomization, configmap patch) — ns `snd-luban-ci-mcp`, orb.local host. | FR-S1.5-011 | Overlay sets namespace/host/tag; no base body duplicated. |
| T-S1.5-003 | ✅ | Author `deploy/overlays/prd/` (namespace, kustomization, configmap patch, replicas) — ns `prd-luban-ci-mcp`, public host. | FR-S1.5-011 | Same, plus `replicas: 2`. |
| T-S1.5-004 | ✅ | Author `deploy/argocd/{snd,prd}-luban-ci-mcp.yaml` with project/path/destination and syncPolicy; env-scoped names. | FR-S1.5-020, FR-S1.5-021, FR-S1.5-022 | snd auto-syncs (prune + selfHeal); prd is manual; paths point at `deploy/overlays/<env>`. |

## M2 — Suite-consistent tooling

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S1.5-010 | ✅ | Add `Makefile.env` with the suite registry/image/env/overlay variables. | FR-S1.5-040, FR-S1.5-042 | Image resolves to `$(REGISTRY_SERVER)/$(REGISTRY_NAMESPACE)/$(IMAGE_NAME):$(VERSION)`. |
| T-S1.5-011 | ✅ | Rewrite the root `Makefile` to `include Makefile.env` + `export` with the suite targets. | FR-S1.5-041 | `render`/`deploy`/`verify`/`argocd-apply` (and dev targets) present. |
| T-S1.5-012 | ✅ | Wire `build-image`/`push-image`/`login` to Harbor; verify `make build-image` produces `$(IMAGE)`. | FR-S1.5-042, AC-S1.5-006 | Image builds and is tagged per the suite convention. |

## M3 — RBAC & relocation

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S1.5-020 | ✅ | Move `manifests/` → `deploy/base/`; delete the old tree. | FR-S1.5-010 | No `manifests/` remains; base is the single source. |
| T-S1.5-021 | ✅ | Carry the namespace `Role` (ConfigMap reads) and the read-only `ClusterRole` into the base unchanged; update the tests (`conftest`, `test_rbac`) to read `deploy/base/`. | FR-S1.5-030, AC-S1.5-004 | RBAC negative test passes against `deploy/base/rbac.yaml`. |

## M4 — Local-cluster verification

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S1.5-030 | ✅ | Render both overlays; assert namespace, injected labels, RBAC subject namespaces, image tag, hostname, replicas. | AC-S1.5-001 | `kustomize build deploy/overlays/{snd,prd}` renders cleanly with the expected deltas. |
| T-S1.5-031 | ✅ | `make deploy ENV=snd` against `orbstack`; pod reaches Ready with passing probes. | FR-S1.5-043, AC-S1.5-002 | Pod `1/1 Running`; `/healthz` and `/readyz` OK. |
| T-S1.5-032 | ✅ | Deploy-based smoke over Streamable HTTP; fix + regression-test any defect it surfaces. | FR-S1.5-050, FR-S1.5-051, AC-S1.5-003 | 7/7 reads accepted from the deployed pod; deploy-found defect fixed with a test. |

## M5 — Documentation & status

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S1.5-040 | ✅ | README: add the `deploy/` layout and a deployment section; update the status line. | FR-S1.5-060 | README reflects the GitOps-first model and env/host table. |
| T-S1.5-041 | ✅ | `CHANGELOG.md`: record the deploy redesign (`Changed`) and the in-cluster fix (`Fixed`). | FR-S1.5-060 | Both entries present under `[Unreleased]`. |
| T-S1.5-042 | ✅ | Correct stale `manifests/` references in the S0 plan; register this stage in the product spec. | FR-S1.5-060 | No stale `manifests/` path remains; S1.5 listed in the product spec. |
