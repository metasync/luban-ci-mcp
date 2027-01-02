# Day-2 runbooks

Operational runbooks for `luban-ci-mcp` — the day-2 failure and recovery paths
that ride the one governed `Runtime.call()` pipeline (Art. I). Each runbook names
a **symptom**, the **check** that confirms it, and the **recovery** — with the
exact commands. They mirror the suite convention in `luban-ci/docs/ops/runbooks/`
(S8, FR-S8-040/041).

## The set

| Runbook | Use when |
|---|---|
| [server-unavailable.md](server-unavailable.md) | a client cannot reach the server; the pod is not `Ready` or is restarting |
| [argocd-drift.md](argocd-drift.md) | ArgoCD reports `OutOfSync`/`Degraded`, or `deployer diff` reports drift |
| [stuck-operation.md](stuck-operation.md) | a submitted `Operation` is not progressing, or a build is stuck/failed |
| [denied-call.md](denied-call.md) | a call returns `accepted: false` (policy, tier, approval, or rate-limit denial) |
| [bad-rollout.md](bad-rollout.md) | a deploy is unhealthy or regressed; roll back to the pinned digest |

## Shared context

| Item | Value |
|---|---|
| Namespaces | `snd-luban-ci-mcp` (snd) · `prd-luban-ci-mcp` (prd) |
| Deployment / Service / ServiceAccount | `luban-ci-mcp-server` · `luban-ci-mcp-server:8000` · `luban-ci-mcp-sa` |
| ConfigMap | `luban-ci-mcp-config` |
| ArgoCD `Application` | `<env>-luban-ci-mcp`, in the `argocd` namespace |
| GitOps repo / path | `luban-ci-mcp-gitops` · `deploy/overlays/<env>` |
| Workflow submit namespace | `luban-ci` (server-resolved; never caller-supplied) |
| Health paths | `/healthz` (liveness) · `/readyz` (readiness) |
| Release gate | `make check` (lint + tests + `deployer diff`) |

The namespaces are `$(ENV)-$(APP_NAME)`; both environments deploy the **same**
overlay shape, differing only in namespace, host, replica count and image digest
(see the [deployer guide](../../guides/deployer.md)). Deploys pin an **immutable
digest** (`repo@sha256:…`), so the running image is exactly the bits the gate
verified (S8 M2).

Throughout, set `NS` to the environment you are operating on:

```sh
NS=snd-luban-ci-mcp     # or: NS=prd-luban-ci-mcp
ENV=snd                 # or: ENV=prd
```

## Related

- [Release guide](../../guides/release.md) — the `make check` release gate.
- [Deployer guide](../../guides/deployer.md) — the GitOps tree ArgoCD reconciles.
- [Risk tiers & limits](../../reference/risk-tiers-and-limits.md) — denial reasons.
- [Approval flow](../../reference/approval-flow.md) — `require_approval` handles.
- [Build operations](../../reference/build-operations.md) — build reads + trigger.
