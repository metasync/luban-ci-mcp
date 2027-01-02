# Runbook: ArgoCD drift / OutOfSync

ArgoCD reports the `Application` `OutOfSync` or `Degraded`, or the release gate
reports the committed GitOps tree drifted from `deploy.yaml` (S8, FR-S8-040).

```sh
ENV=snd                 # or: ENV=prd
NS=snd-luban-ci-mcp     # or: NS=prd-luban-ci-mcp
```

## Symptom

- `argocd app get "$ENV-luban-ci-mcp"` shows `Sync Status: OutOfSync` or
  `Health Status: Degraded` (same in the ArgoCD UI).
- `make check` fails the **drift gate**: `deployer diff` exits `1` ("differs") —
  the committed tree no longer matches `deploy.yaml`.
- The cluster differs from the rendered overlay: `kubectl diff` is non-empty.

## Check

1. The Application's sync/health and the differing resources:

```sh
kubectl -n argocd get application "$ENV-luban-ci-mcp" -o yaml
argocd app get  "$ENV-luban-ci-mcp"
argocd app diff "$ENV-luban-ci-mcp"
```

2. Whether the **source** drifted — the committed tree vs `deploy.yaml`:

```sh
make gitops-diff     # deployer diff → 0 identical · 1 differs · 2 error
```

3. Whether the **cluster** drifted from the rendered overlay:

```sh
kubectl -n "$NS" diff -f <(kustomize build ../luban-ci-mcp-gitops/deploy/overlays/"$ENV")
```

## Common causes

- A `deploy.yaml` change was committed **without** a re-render (the tree is stale).
- A hand-edit of the rendered `deploy/` tree — exactly what the drift gate catches.
- Someone `kubectl edit`-ed a resource in the cluster (manual drift).
- The digest/tag was bumped in one place but not in the overlay.

## Recovery

- **Source drift (tree out of date).** Re-render from `deploy.yaml`, review, then
  commit and push the GitOps repo:

```sh
make gitops-render                 # deployer render -o ../luban-ci-mcp-gitops
make gitops-diff                   # expect: no differences
cd ../luban-ci-mcp-gitops && \
  git add -A && git commit -m "chore: render $ENV" && git push
```

- **Cluster drift.** Let ArgoCD reconcile from the (correct) source — that is the
  point of GitOps; do **not** re-apply by hand:

```sh
argocd app sync "$ENV-luban-ci-mcp"
argocd app wait "$ENV-luban-ci-mcp" --health
```

  `snd` auto-syncs (tracks `develop`); `prd` is **manual** (tracks `main`) and
  needs an explicit `argocd app sync` (or a UI sync) to promote.

- **Never** hand-edit the cluster to silence a drift warning; fix the source and
  let the sync converge.
