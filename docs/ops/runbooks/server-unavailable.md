# Runbook: server unavailable / unhealthy

The `luban-ci-mcp` server is not serving: an MCP client (or the AIOps broker) is
refused, or the pod is not `Ready` / is restarting. The server is a single
`Deployment` behind one `Service`; `/healthz` is liveness and `/readyz` is
readiness (S8, FR-S8-040).

Set the environment you are operating on:

```sh
NS=snd-luban-ci-mcp     # or: NS=prd-luban-ci-mcp
```

## Symptom

- A client gets a connection error or a 5xx from the server (or via the broker).
- `kubectl -n "$NS" get pods` shows the pod `Pending`, `CrashLoopBackOff`,
  `Error`, or not `1/1` `Ready`, and `RESTARTS` is rising.
- `/healthz` does not return `{"status": "ok", …}`, or `/readyz` does not return
  `{"status": "ready"}`.

## Check

1. Deployment and pod state:

```sh
kubectl -n "$NS" get deploy luban-ci-mcp-server
kubectl -n "$NS" get pods -l app.kubernetes.io/name=luban-ci-mcp -o wide
```

2. Why the pod is unhealthy — its last state and the recent events:

```sh
kubectl -n "$NS" describe pod -l app.kubernetes.io/name=luban-ci-mcp | tail -n 40
kubectl -n "$NS" get events --sort-by=.lastTimestamp | tail -n 20
```

3. The process log — a config error is printed at startup (fail-fast):

```sh
kubectl -n "$NS" logs deploy/luban-ci-mcp-server --tail=100
```

4. Reach the server directly, bypassing the Gateway/broker:

```sh
kubectl -n "$NS" port-forward svc/luban-ci-mcp-server 18000:8000 &
curl -fsS localhost:18000/healthz ; curl -fsS localhost:18000/readyz
kill %1
```

## Recovery

- **Crash-looping at startup on config.** A missing required setting **fails
  fast** rather than falling back. A common one is `policy-center` selected
  without an endpoint — `approval_provider: policy-center` requires
  `approval_endpoint` (FR-S5-061). Inspect and fix the ConfigMap, then restart:

```sh
kubectl -n "$NS" get configmap luban-ci-mcp-config -o yaml
kubectl -n "$NS" rollout restart deploy/luban-ci-mcp-server
kubectl -n "$NS" rollout status  deploy/luban-ci-mcp-server
```

  Fix the **source**, not the cluster: edit
  `deploy/overlays/<env>/configmap.yaml` in the GitOps repo and re-render (see
  [argocd-drift.md](argocd-drift.md) and [deployer.md](../../guides/deployer.md)).

- **Bad image or bad revision.** Roll back to the previously pinned digest — see
  [bad-rollout.md](bad-rollout.md).

- **`Pending` (unschedulable).** Read the events from step 2 for the scheduling
  reason, resolve it, then re-check `kubectl -n "$NS" rollout status`.

- **Backend down is *not* server-down.** If the rate-limit store or the approval
  provider is unreachable, the server stays `Ready` and reads keep working;
  **writes fail closed** (denied) until the backend returns — that is a
  [denied call](denied-call.md), not an availability outage.
