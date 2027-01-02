# Production hardening reference

S8 is a **hardening increment, not a capability**: it adds no tool, no prompt and
no bypass. It makes four properties the constitution already requires — but which
were only *approximately* true in a real deployment — **hold in production**, all
inside the one governed `Runtime.call()` pipeline (Art. I). This page documents
the four:

1. the **release gate** and what each check protects,
2. the **immutable-deploy / digest** model,
3. the **cross-replica state model** (rate limit, approvals, idempotency),
4. the **runbook** set.

## 1. The release gate

One **host-agnostic** command validates a change before release (FR-S8-010/011):

```sh
make check        # lint + tests + GitOps drift
```

It is a thin composition of the same targets a developer runs, so it cannot drift
from local, and it **exits non-zero as soon as any gate fails**. Each gate protects
a different failure:

| Gate | Runs | Protects against | Fails when |
|---|---|---|---|
| **Lint** | `make lint` (`ruff check src tests`) | dead code, unused imports, style breakage | a lint error is present (`F401`, etc.) |
| **Tests** | `make test` (`pytest`) | regressions, contract drift | any test fails |
| **GitOps drift** | `make gitops-diff` (`deployer diff`) | a **hand-edited** GitOps tree, or a `deploy.yaml` change without a re-render | the committed tree differs from a fresh render (exit `1`) or the render errors (exit `2`) |

The **drift gate** is the one that catches manual edits to the rendered tree — the
documented `deployer diff` contract is `0` identical · `1` differs · `2` error
(FR-S8-012). The gate is **enforceable in-repo** (FR-S8-013): `make hooks` points
git at the committed `pre-push` hook so a failing gate blocks a push, without
depending on a CI host. The suite's CI is **Argo-native** (webhook → Argo Events →
Argo Workflows → kpack) and runs no test gate; wiring `make check` into it is a
separate `luban-ci` change (spec §11 Q4).

See the [release guide](../guides/release.md) for the procedure.

## 2. Immutable deploys (the digest model)

A produced deployment references the image by **immutable digest**
(`repo@sha256:…`), never a mutable tag, so a running pod is pinned to the exact
artifact (FR-S8-020/021):

```
  make push-quay ──▶ registry reports the pushed artifact's digest
        │                    │
        │                    ▼
        │             deploy.yaml:  image.digest (+ per-env digest)
        │                    │
        │                    ▼
        └─────────▶ deployer render ──▶ repo@sha256:…   (base + overlays)
                                             │
                                             ▼
                                      GitOps tree ──▶ ArgoCD ──▶ pod imageID
```

- The **digest is captured from the pushed artifact** — `scripts/image-digest.sh`
  (crane / skopeo / docker buildx), invoked by `make push-quay` — not
  hand-written, so it provably corresponds to the image that was built and scanned
  (FR-S8-022).
- It is pinned in [`deploy.yaml`](../../deploy.yaml) (both the base `image.digest`
  and each `environments.<env>.digest`) and rendered by the Kustomize
  `images[].digest` transformer into both the base Deployments and the overlays
  (FR-S8-021). A tag repush cannot silently change what runs.
- The release is **of bits, not of a movable name**: the digest the gate verified
  is the digest the tree pins, the digest ArgoCD applies, and the digest the pod
  reports as `imageID`. Update `tag` and `digest` **together** on a release.

See the [deployer guide](../guides/deployer.md#image) for the `image`/`digest`
fields.

## 3. Cross-replica state

Production runs **more than one replica**, so three guards Art. VIII names must be
**shared**, not per-process (FR-S8-030/031/032). All three ride the unchanged
single `Runtime.call()` pipeline and stay **coarse, fail-closed** guards — never
authorization (Art. II).

| Guard | Singleton assumption | Shared in production via | Selection |
|---|---|---|---|
| **Rate limit** | an in-process counter (a caller's limit is multiplied by the replica count) | a **shared store** behind a `RateLimitStore` seam | `LUBAN_CI_MCP_RATE_LIMIT_STORE` |
| **Approval** | `InMemoryApprovalProvider` (a pending approval dies with the pod, invisible to the other replica) | the S5 **`policy-center`** provider | `LUBAN_CI_MCP_APPROVAL_PROVIDER` |
| **Idempotency** | a caller-supplied, *optional* key (dedup only when the caller cooperates) | a **required-or-server-derived** key | always on |

### 3.1 Rate limit

A caller's limit is per `(principal, tool)`, per fixed window. With a shared store,
a burst that crosses replicas still sees **one** counter, so the `n+1`-th write is
denied at the configured limit — not at replica-count × limit (AC-S8-003):

| Setting (env var) | Default | Meaning |
|---|---|---|
| `rate_limit_window_seconds` | `60` | Window length. |
| `rate_limit_max_writes` | `20` | Max writes per principal, per tool, per window. `0` disables the limiter. |
| `rate_limit_store` | `in-process` | `in-process` (single-replica/dev default) or `redis` (shared). |
| `rate_limit_redis_url` | — | Required when `rate_limit_store = redis`. |
| `rate_limit_redis_prefix` | `luban-ci-mcp:ratelimit:` | Key prefix for the shared window counters. |

The default store is **in-process**, so behaviour is unchanged when unset
(FR-S8-050); production **opts in** to `redis`. The store is **fail-closed**: if
the shared store is unreachable the call is denied (`RateLimitStoreError`), never
admitted. Only the mutating tiers are throttled; a `read_only` call and a
`dry_run` are not. See
[risk tiers & rate limits](risk-tiers-and-limits.md) for the enforcement order.

### 3.2 Approvals

Production selects the **`policy-center`** approval provider
(`LUBAN_CI_MCP_APPROVAL_PROVIDER=policy-center`, with
`LUBAN_CI_MCP_APPROVAL_ENDPOINT`). A `require_approval` decision therefore creates
a **durable, externalized** `Approval` that survives a pod restart and is visible
from **every** replica; a repeated pending call returns the **same** handle
(AC-S8-004). The provider is **fail-closed**: if `policy-center` is unreachable,
the runtime **denies and submits nothing** — no silent degradation. See the
[approval flow reference](approval-flow.md).

### 3.3 Idempotency

A mutating invocation must carry a stable idempotency key that is **required or
server-derived** (FR-S8-032). When the caller omits a key the server **derives**
one from the *resolved* invocation — principal, tool, target cluster, and the
**bound** arguments, hashed to a stable digest. A retry — including one that lands
on a different replica — therefore maps to the **same `Operation`** and cannot
double-submit (AC-S8-005). The key is a server value, never a free-form caller
string that reaches a submission: it becomes the
`luban.io/idempotency-key` workflow label, and the Argo backend dedups durably on
`idempotency-key` + tool label, so the dedup holds **without caller cooperation**.

## 4. Runbooks

The day-2 failure/recovery paths the taxonomy promised now ship under
[`docs/ops/runbooks/`](../ops/runbooks/README.md) — the same convention as
`luban-ci/docs/ops/runbooks/`. Each names a **symptom**, the **check** that
confirms it, and the **recovery**, with the exact commands (FR-S8-040/041):

| Runbook | Use when |
|---|---|
| [server-unavailable.md](../ops/runbooks/server-unavailable.md) | a client cannot reach the server; the pod is not `Ready` or is restarting |
| [argocd-drift.md](../ops/runbooks/argocd-drift.md) | ArgoCD reports `OutOfSync`/`Degraded`, or `deployer diff` reports drift |
| [stuck-operation.md](../ops/runbooks/stuck-operation.md) | a submitted `Operation` is not progressing, or a build is stuck/failed |
| [denied-call.md](../ops/runbooks/denied-call.md) | a call returns `accepted: false` (policy, tier, approval, or rate-limit denial) |
| [bad-rollout.md](../ops/runbooks/bad-rollout.md) | a deploy is unhealthy or regressed; roll back to the pinned digest |

## Related

- [Release guide](../guides/release.md) — the `make check` gate and procedure.
- [Deployer guide](../guides/deployer.md) — the GitOps tree, image/digest fields.
- [Publish-image guide](../guides/publish-image.md) — building, pushing, digest capture.
- [Risk tiers & limits](risk-tiers-and-limits.md) — enforcement order and denial reasons.
- [Approval flow](approval-flow.md) — `require_approval` handles.
- [Runbook index](../ops/runbooks/README.md) — the day-2 runbooks.
