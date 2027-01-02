# Plan — S8 Production hardening

- **Version:** 0.1.0
- **Stage:** S8
- **Spec:** [spec.md](spec.md)
- **Status:** In progress

## 1. Approach

S0–S7 delivered the governed surface; every stage is `Verified`. S8 closes the
**day-2 gaps** that make that surface safe to *operate* — nothing about the
surface changes. Four workstreams, each addressing a property the constitution
already requires but that is only approximately true (or absent) today:

1. **Release gate** — the gates exist as `make` targets but nothing enforces them,
   and the suite's CI (Argo-native: webhook → Events → Workflows → kpack) runs no
   test gate. Define a single, **host-agnostic** `make check` (lint + tests +
   `deployer diff`) as the documented release entrypoint, enforceable in-repo (Art.
   VII, IX).
2. **Immutable deploys** — the render pins a **mutable tag**; pin the image
   **digest** captured from the pushed artifact, in both the render and the GitOps
   tree (Art. VII).
3. **Shared / externalized state** — make the Art. VIII guards hold under prd's
   **2 replicas**: a shared rate-limit store, the `policy-center` approval
   provider selected in production, and an idempotency key that is
   **required-or-derived** (Art. VIII, X).
4. **Runbooks** — author the `docs/ops/runbooks/` set the taxonomy promises.

Each workstream is **additive and reversible**: a safe default preserves today's
behaviour, and production opts in.

## 2. Technology choices

| Concern | Choice | Rationale |
|---|---|---|
| Release gate | **`make check`** = `lint` + `test` + `gitops-diff` | One host-agnostic definition; the suite's CI is **Argo-native**, not GitHub Actions/GitLab/Jenkins (FR-S8-010/011). |
| Local enforcement | A repository **`pre-push` git hook** → `make check` | Enforces the gate without a CI host (FR-S8-013). |
| Drift gate | `deployer diff` (exit `0`/`1`/`2`) | The documented gate ([deployer.md](../../../guides/deployer.md#L58-L60)); already fails on drift. |
| Image reference | Kustomize `images[].digest` (`repo@sha256:…`) | Native immutable pin; no bespoke tooling (FR-S8-020). |
| Digest source | Captured from the pushed artifact (registry-reported) | Provable correspondence to the built bits (FR-S8-022). |
| Rate-limit store | A `RateLimitStore` seam behind a **shared** backend (e.g. Redis), in-process default | Make the limit hold across replicas; keep the dev default (FR-S8-030). |
| Approval provider | The existing **`policy-center`** provider, selected in prod | Durable, cross-replica, fail-closed — already built in S5 (FR-S8-031). |
| Idempotency key | **Required or server-derived**; derived from the resolved invocation | Dedup holds without caller cooperation (FR-S8-032). |
| Config | `LUBAN_CI_MCP_*` + deployer model, safe defaults | Environment-driven; unset = today's behaviour (FR-S8-050). |
| Runbooks | `docs/ops/runbooks/` (Markdown) | The taxonomy `docs/README.md` promises and the suite already follows (FR-S8-040). |
| Testing | Unit + a multi-replica live acceptance on `orbstack` `snd` | One real proof under >1 replica (AC-S8-003/004/005). |

## 3. Design

### 3.1 One host-agnostic release gate (Art. VII, IX)

```text
  make check ──┬─▶ lint        (ruff check src tests)
               ├─▶ test        (pytest, incl. contract tests)
               └─▶ gitops-diff (deployer … diff: 0 identical · 1 drift · 2 error)
                       │
                       ▼
        any non-zero ⇒ the gate FAILS the change
        (also enforced locally via a pre-push hook)

  NB: the suite's CI is Argo-native — GitHub org webhook → Argo Events →
      Argo Workflows (kpack) — and runs NO test gate; wiring `make check`
      into it is a cross-repo `luban-ci` change (follow-up; spec §11 Q4).
```

`make check` is a thin composition of the **same** targets a developer runs
(FR-S8-011): it cannot drift from local. The drift gate is the one that catches a
hand-edit of the GitOps tree or a `deploy.yaml` change without a re-render
(FR-S8-012). A `pre-push` hook (FR-S8-013) runs `make check` so the gate is not
left to memory even without a pipeline.

### 3.2 Deploys pin a digest, not a tag (Art. VII)

Today the base template renders a mutable tag:

```text
  image: {{ image_repository }}:{{ image.tag }}        # → repo:0.5.0  (mutable)
  imagePullPolicy: IfNotPresent
```

S8 renders the **immutable** reference and pins it through the overlay:

```yaml
# deploy.yaml / deployer model:
#   image.digest: sha256:…          # captured from the pushed artifact
# base/deployment.yaml.j2
image: {{ image_repository }}@{{ image.digest }}
# overlay kustomization.yaml
images:
  - name: {{ image_repository }}
    newName: {{ image_repository }}
    digest: {{ image.digest }}      # promotion pins the bits the gate verified
```

Promotion then pins the **digest the gate verified** (FR-S8-021), so a tag repush
cannot silently change what prd runs. `snd` keeps auto-sync but also deploys a
digest (§11 Q2).

### 3.3 Make the Art. VIII guards hold under replicas (Art. VIII, X)

```text
   ┌─ prod: N replicas ──────────────────────────────────────────────┐
   │                                                                 │
   │  Runtime.call() ─┬─ rate limit ──▶ RateLimitStore               │
   │                  │                 (shared backend, e.g. Redis) │
   │                  │                 └─ limit holds ACROSS pods   │
   │                  ├─ approval ─────▶ policy-center provider      │
   │                  │                 └─ durable, cross-replica,   │
   │                  │                    fail-closed on outage     │
   │                  └─ submit ───────▶ idempotency key             │
   │                                    required or SERVER-DERIVED   │
   │                                    └─ retry ⇒ same Operation    │
   └─────────────────────────────────────────────────────────────────┘
```

- **Rate limit** — the limiter keeps its `check(principal, tool)` shape; a
  **`RateLimitStore`** seam holds the counters. The in-process store is the
  default; production selects a **shared** backend so the limit is not multiplied
  by the replica count (FR-S8-030). It stays **coarse and fail-closed**, never
  authorization (Art. II).
- **Approval** — production sets `approval_provider = policy-center`; the S5
  provider externalizes state and fails closed on outage (FR-S8-031).
- **Idempotency** — a mutating call requires a key; if absent, the server
  **derives** one from the resolved invocation (principal, tool, target, bound
  arguments, normalized) so a retry — including one hitting another replica — maps
  to the **same** `Operation` (FR-S8-032). Argo already dedups durably by the
  workflow's idempotency label + tool label; the derived key makes that hold
  without caller cooperation.

### 3.4 Runbooks (Art. VIII, IX)

`docs/ops/runbooks/` gains an initial set, each **symptom → check → recovery**,
linked from the docs index (mirroring the suite's
`luban-ci/docs/ops/runbooks/`):

```text
  docs/ops/runbooks/
  ├─ README.md                  # index of runbooks
  ├─ server-unavailable.md      # /healthz,/readyz, pod not Ready, restart
  ├─ argocd-drift.md            # OutOfSync / drift → refresh, re-render, sync
  ├─ stuck-operation.md         # an Operation not progressing → inspect, cancel
  ├─ denied-call.md             # policy / rate-limit denial → read the reason
  └─ bad-rollout.md             # bad deploy → rollback to the pinned digest
```

## 4. Testing strategy

- **Gate tests** — `make check` **fails** a change that breaks lint, a test, or the
  drift gate, and **passes** a clean change (AC-S8-001). Prove the drift gate by
  editing the rendered tree without re-rendering.
- **Digest tests** — the rendered manifest and the overlay reference
  `repo@sha256:…`; the digest equals the captured artifact digest (AC-S8-002). A
  render test asserts no mutable-tag path remains.
- **Rate-limit tests** — with a shared store, two limiter instances over one store
  enforce a **single** limit (simulating two pods); the in-process default is
  unchanged (AC-S8-003).
- **Approval tests** — the `policy-center` provider is selected in prod config; a
  provider outage **denies** and submits nothing; a pending approval is readable
  from a second instance (AC-S8-004).
- **Idempotency tests** — a repeated call with a derived key returns the **same**
  `Operation`; a cross-instance retry does not double-submit (AC-S8-005).
- **Runbook checks** — the runbooks exist, each names symptom/check/recovery, and
  the docs index links them (AC-S8-006).
- **Live acceptance** — on `orbstack` `snd` **scaled to >1 replica**: show the
  limit holds, an approval survives a pod restart, and a retry maps to one
  `Operation`.

## 5. Rollout

1. Add `make check` composing `lint` + `test` + `gitops-diff`; document it as the
   release gate and add the `pre-push` hook (FR-S8-010/011/012/013).
2. Add the **`RateLimitStore`** seam with the in-process default; keep behaviour
   identical when unset (FR-S8-030/050).
3. Implement the **shared** rate-limit backend and select it in the prod config
   (and the `snd` config for the acceptance).
4. Make the **idempotency key required-or-derived** in the write path; add the
   derivation (FR-S8-032).
5. Select the **`policy-center` approval provider** in the prod config; confirm
   fail-closed on outage (FR-S8-031).
6. Add the **digest** to the deployer model + templates; pin it in the overlay and
   in the GitOps tree (FR-S8-020/021/022).
7. Author the **runbooks** and link them from the docs index (FR-S8-040/041).
8. Run the **live acceptance** on `orbstack` `snd` at >1 replica; write the docs;
   flip S8 tasks and stage status (Proposed → In progress → Implemented →
   Verified) per the [status convention](../../../README.md#status-tracking).

## 6. Risks & mitigations

| Risk | Mitigation |
|---|---|
| The shared rate-limit store becomes a new point of failure / bypass | It stays a **coarse, fail-closed** guard behind the existing seam; a store outage denies rather than admits, and the platform remains the authorization authority (FR-S8-030, Art. II). |
| Idempotency derivation collides two distinct intentions | The derived key folds in principal, tool, target and the **bound** arguments; collisions map to the same operation, which is the intended dedup behaviour (FR-S8-032, AC-S8-005). |
| Digest pinning complicates promotion / blocks a hotfix | The digest is captured from the pushed artifact and pinned in a reviewed commit; a hotfix pins its own digest the same way (FR-S8-021/022). |
| The gate is bypassed because nothing runs it automatically | It is a single documented entrypoint and is enforced in-repo via the `pre-push` hook; wiring it into the Argo pipeline is a tracked `luban-ci` follow-up (FR-S8-011/013, spec §11 Q4). |
| Production config drifts from what was accepted | Selection is config-driven with safe defaults; the acceptance asserts the prod selections and the rendered digest (FR-S8-050, AC-S8-002/004). |
| Runbooks rot as the system changes | They are linked from the docs index and each names the exact check/recovery; a docs review travels with the stage that changes behaviour (FR-S8-041). |
