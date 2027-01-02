# Runbook: bad rollout — roll back to the pinned digest

A deploy went out and is unhealthy or regressed. Because every deploy pins an
**immutable digest** (`repo@sha256:…`, S8 M2), rollback is "point the overlay at
the previously good digest and let ArgoCD reconcile" — never `kubectl edit`
(Art. VIII/X, FR-S8-040).

```sh
ENV=snd                 # or: ENV=prd
NS=snd-luban-ci-mcp     # or: NS=prd-luban-ci-mcp
```

## Symptom

- The pod is `CrashLoopBackOff` / not `Ready` **after** a rollout, having started
  when the new image went out.
- `/readyz` fails; the server errors or misbehaves on the new revision.
- ArgoCD shows the Application `Degraded`; the new `ReplicaSet` never becomes
  available.

## Check

1. Confirm the rollout is the change — the running image vs the pinned digest:

```sh
kubectl -n "$NS" get deploy luban-ci-mcp-server \
  -o jsonpath='{.spec.template.spec.containers[0].image}{"\n"}'
kubectl -n "$NS" rollout history deploy/luban-ci-mcp-server
kubectl -n "$NS" rollout status  deploy/luban-ci-mcp-server --timeout=60s
```

2. Find the good digest to return to — the overlay pins it in the GitOps repo:

```sh
grep -n digest ../luban-ci-mcp-gitops/deploy/overlays/"$ENV"/kustomization.yaml
git -C ../luban-ci-mcp-gitops log --oneline -10 -- deploy/overlays/"$ENV"/
```

3. Gather evidence the new revision is the culprit:

```sh
kubectl -n "$NS" describe deploy/luban-ci-mcp-server | tail -n 30
kubectl -n "$NS" logs deploy/luban-ci-mcp-server --tail=100
```

## Recovery — roll back

1. In the **app repo**, set the environment's `digest` back to the previous good
   one in `deploy.yaml`, re-render, and commit/push the GitOps repo:

```sh
# deploy.yaml → environments.<env>.digest: sha256:<previous-good>
make gitops-render
make gitops-diff                    # expect: no differences
cd ../luban-ci-mcp-gitops && \
  git add -A && git commit -m "revert($ENV): roll back to <sha>" && git push
```

2. Let ArgoCD converge from the source:

```sh
argocd app sync "$ENV-luban-ci-mcp"     # prd is manual; snd auto-syncs
argocd app wait "$ENV-luban-ci-mcp" --health
kubectl -n "$NS" rollout status deploy/luban-ci-mcp-server
```

3. Verify the server is healthy again:

```sh
kubectl -n "$NS" port-forward svc/luban-ci-mcp-server 18000:8000 &
curl -fsS localhost:18000/healthz ; curl -fsS localhost:18000/readyz
kill %1
```

> Roll back by moving the **digest** in GitOps — not by `kubectl rollout undo`.
> An in-cluster undo leaves the cluster out of sync with the source of truth and
> re-arms the drift alert (see [argocd-drift.md](argocd-drift.md)). The
> GitOps-revert is deterministic and auditable.
