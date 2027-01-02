# Spec — S8 Production hardening

- **Version:** 0.1.0
- **Stage:** S8
- **Status:** In progress
- **Constitution:** [../constitution.md](../../constitution.md)
- **Product spec:** [../product-spec.md](../../product-spec.md)
- **Predecessor:** [S7 spec](../s7-guided-flows/spec.md) — Verified

## 1. Stage goal

Close the **day-2 gaps** that make the Verified v1 suite safe to run in
production. S0–S7 delivered the full governed surface — every stage is
`Verified` — but three properties the constitution already *requires* are, today,
only **approximately** true in a real deployment, and one promised artifact is
**absent**:

1. **No enforced release gate.** The suite's CI is **Argo-native** — a GitHub org
   webhook → Argo **Events** → Argo **Workflows** (kpack) — and it **builds the
   image and updates GitOps but runs no lint/test gate**; there is no GitHub
   Actions / GitLab CI / Jenkins anywhere in the suite. This repo is not wired
   into that pipeline at all: it builds via its own `Dockerfile`
   (`make push-quay`), so the gates (`ruff`, `pytest`, the `deployer diff` drift
   gate) exist only as `make` targets an operator must remember to run. Nothing
   *enforces* green before a change lands or a release ships.
2. **Mutable-tag deploys.** The rendered Deployment references
   `{{ image_repository }}:{{ image.tag }}` with `imagePullPolicy: IfNotPresent`
   ([deployment.yaml.j2](../../../../src/luban_ci_mcp_deploy/templates/deploy/base/deployment.yaml.j2#L20-L21)),
   and the GitOps overlay pins `newTag: 0.5.0` — a **mutable tag**, not a digest.
   A tag repush can silently change what a pod runs, and what prd runs is not
   provably the artifact that passed review.
3. **State that is in-process where production needs it shared.** The rate
   limiter is an in-process counter ([ratelimit.py](../../../../src/luban_ci_mcp/ratelimit.py#L9-L11)),
   so with prd's **2 replicas** a caller's limit is effectively **doubled**; the
   default approval provider is the process-local `InMemoryApprovalProvider`, so a
   pending approval does not survive a pod restart and is not visible across
   replicas; and the `idempotency_key` is a **client-supplied, optional** argument,
   so dedup only holds when the caller cooperates.
4. **No runbooks.** [docs/README.md](../../../README.md#L13) promises
   `ops/runbooks/` ("Day-2 operational runbooks (failures, recovery, incidents)")
   but the folder does not exist — even though the suite already ships one under
   `luban-ci/docs/ops/runbooks/`.

S8 is a **hardening increment, not new capability**. It adds **no** tool, no
prompt, and no bypass; it makes the guarantees Articles VIII–X already name
**hold in production**, gives the repo a **single enforced release gate**, makes
the shipped artifact **provable** (digest), and writes down **how to operate**
what we already ship.

## 2. In scope

- **Release gate**: a single, **host-agnostic** gate — `make check` — that runs
  the lint gate (`ruff check`), the test suite (`pytest`, including the contract
  tests), and the **GitOps drift gate** (`deployer diff`) and **fails** when any
  gate fails. It becomes the documented entrypoint for validating a change and for
  the release procedure, and is enforceable in-repo (a `pre-push` hook) so the gate
  is not left to memory.
- **Immutable deploys**: the deployed manifest and the GitOps tree reference the
  image by **immutable digest** (not a mutable tag), pinned to the artifact the
  gate verified, so promotion pins the exact bits and a tag repush cannot silently
  change what runs.
- **Shared / externalized state**:
  - rate limiting that **holds across replicas** via a shared store (the
    in-process store stays the single-replica/dev default);
  - the **`policy-center` approval provider selected in production**, so an
    approval is durable and visible across replicas (fail-closed on outage);
  - a mutating invocation's **idempotency key required or server-derived**, so a
    cross-replica retry maps to the same `Operation` and cannot double-submit.
- **Day-2 runbooks**: an initial `docs/ops/runbooks/` set covering the shipped
  failure/recovery paths (server unavailable, ArgoCD degraded / drift, a stuck or
  failed operation, a policy/rate-limit denial, a bad rollout / rollback),
  fulfilling the taxonomy promised in `docs/README.md`.
- **Contracts & configuration**: any new configuration (shared-store endpoint,
  provider selection, digest pinning) is `LUBAN_CI_MCP_*`-driven with **safe
  defaults** (the current, safe behaviour), and any cross-boundary change stays
  versioned (Art. VII).
- **Live acceptance**: prove the guards under **more than one replica** on the
  `orbstack` `snd` environment, and prove the release gate fails a deliberately
  broken change and passes a clean one.

## 3. Out of scope

- **New tools, prompts, or capabilities.** S8 changes no tool semantics; it hardens
  the existing surface (Art. I unchanged).
- **Wiring the gate into the org's CI pipeline.** The suite's CI is Argo-native
  (webhook → Argo Events → Argo Workflows → kpack); adding a gate step there is a
  cross-repo change to `luban-ci`, recorded as a follow-up (§7, §11 Q4) — S8
  delivers the **in-repo** gate, not the pipeline integration.
- **Replacing platform RBAC.** Rate limiting, idempotency and approvals remain
  **coarse, fail-closed** guards, not authorization; the platform stays the
  authorization source of truth (Art. II).
- **A generic side channel.** Nothing here adds a `kubectl`/`run_command` path or
  any ungoverned bypass (Art. I).
- **Multi-cluster work.** No new cluster dimension is introduced; S8 keeps the
  single-`target_cluster` model unchanged (Art. VI).
- **A new CI/CD platform.** S8 defines one host-agnostic gate from the **existing**
  `make` targets; it introduces no GitHub Actions / GitLab / Jenkins config.
- **A full secret-management overhaul, a mesh, or a HA control plane.** Not
  required by the identified gaps; explicitly deferred.
- **Autoscaling / capacity tuning.** prd stays at its configured replicas; S8 only
  makes the in-process guards correct *under* multiplicity.

## 4. Requirements

### 4.1 Release gate (Art. VII, VIII, IX)

- **FR-S8-010** The app repo MUST define a single, **host-agnostic** release gate
  — `make check` — that runs the **lint gate** (`ruff check src tests`), the **test
  suite** (`pytest`, including the contract tests), and the **GitOps drift gate**
  (`deployer diff`), and **exits non-zero** when any gate fails.
- **FR-S8-011** The release gate MUST be the **single, documented entrypoint** for
  validating a change and for the release procedure, so a developer, a reviewer and
  any future pipeline run **one** definition. It MUST be host-agnostic: the suite's
  CI is **Argo-native**, not GitHub Actions / GitLab CI / Jenkins.
- **FR-S8-012** The drift gate MUST be part of the release gate, such that a
  **hand-edit of the GitOps tree** (or a `deploy.yaml` change without a re-render)
  **fails the gate** — the documented `deployer diff` exit contract (`0` identical ·
  `1` differs · `2` error).
- **FR-S8-013** The gate MUST run **locally without a CI host**, and MUST be
  enforceable in-repo (a repository `pre-push` git hook, or a documented
  equivalent), so the gate is not left to memory.

### 4.2 Immutable deploys (Art. VII)

- **FR-S8-020** A produced deployment MUST reference the container image by
  **immutable digest** (`repo@sha256:…`), not a mutable tag, so the running pod is
  pinned to the exact artifact.
- **FR-S8-021** The GitOps promotion MUST pin the **digest that the gate
  verified**, so a tag repush cannot silently change what prd runs (the promotion
  is of *bits*, not of a name that can move).
- **FR-S8-022** The digest MUST be **captured from the pushed artifact** (the
  registry's reported digest), not hand-written, so it provably corresponds to the
  image that was built and scanned.

### 4.3 Shared / externalized state (Art. VIII, X)

- **FR-S8-030** Rate limiting MUST be **enforceable across replicas**: in
  production the limiter consults a **shared store**, so a caller's limit is not
  multiplied by the replica count. The in-process store remains the supported
  default for single-replica/dev, and the limiter stays a **coarse, fail-closed**
  guard — not a replacement for platform RBAC (Art. II).
- **FR-S8-031** The production deployment MUST select the **`policy-center`
  approval provider** (durable, externalized approval state) rather than the
  process-local `in-memory` one, so an approval survives a pod restart and is
  visible across replicas. Where the provider is unreachable the runtime MUST
  **fail closed** — deny, and submit nothing (Art. VIII).
- **FR-S8-032** A mutating invocation MUST carry a stable idempotency key that is
  **required or server-derived** — never silently optional — so a retry (including
  a cross-replica retry) maps to the **same `Operation`** and cannot double-submit
  (Art. VIII). A derived key MUST be computed server-side from the resolved
  invocation (principal, tool, target, bound arguments) and MUST NOT be a free-form
  caller value that reaches a submission (Art. VIII).

### 4.4 Day-2 runbooks

- **FR-S8-040** Operational runbooks MUST exist under `docs/ops/runbooks/`,
  fulfilling the taxonomy promised in `docs/README.md`, covering at minimum: the
  server unavailable/unhealthy, ArgoCD degraded / `OutOfSync` / drift, a stuck or
  failed `Operation`, a policy or rate-limit **denial**, and a bad rollout /
  **rollback**.
- **FR-S8-041** Each runbook MUST be actionable: it names a **symptom**, the
  **check** that confirms it, and the **recovery** — with the exact commands —
  and MUST be linked from the docs index.

### 4.5 Contracts, configuration & documentation (Art. VII)

- **FR-S8-050** New configuration (shared rate-limit store, approval-provider
  selection, digest pinning) MUST be environment-driven under `LUBAN_CI_MCP_*`
  (and the deployer model) with **safe defaults** that preserve today's behaviour
  when unset (FR-S0-020).
- **FR-S8-060** Document the hardening: the release gate and what each check
  protects, the immutable-deploy/digest model, the cross-replica state model (rate
  limit, approvals, idempotency), and the runbook set.
- **FR-S8-061** Add the **S8 row** to product spec §10 and reference the runbook
  set from `docs/README.md`, keeping the SDD artifacts traceable.

## 5. Acceptance criteria

- **AC-S8-001** The release gate (`make check`) **fails** a change that breaks
  lint, a test, or the drift gate, and **passes** a clean change — proven by a
  deliberately-failing change and a clean one.
- **AC-S8-002** The deployed manifest **and** the GitOps tree reference the image
  by **digest**, and that digest matches the artifact the gate verified.
- **AC-S8-003** With **more than one replica**, a caller's rate limit **holds** —
  a burst is denied at the configured limit, not at replica-count × limit.
- **AC-S8-004** Under the production approval provider, a pending approval is
  **durable** (survives a pod restart) and visible across replicas; a provider
  outage **denies** (fail-closed) and submits nothing.
- **AC-S8-005** A repeated mutating call — same key, or same derived intent — maps
  to the **same `Operation`** across replicas; **no double-submit** occurs.
- **AC-S8-006** The runbooks exist under `docs/ops/runbooks/`, each naming a
  symptom / check / recovery, and are linked from the docs index.

## 6. Constitution compliance

| Article | How S8 honors it | Requirements |
|---|---|---|
| I — One governed surface | Hardening stays **inside** the one pipeline; no tool, prompt, or bypass is added | FR-S8-030/031, AC-S8-003/004 |
| II — Platform is authz source of truth | Rate limit / idempotency / approval remain coarse **fail-closed** guards, explicitly not authorization | FR-S8-030/031, AC-S8-003/004 |
| III — Trigger and observe only | The gate checks and the render are unchanged in kind; the server still provisions nothing and mutates no Git | FR-S8-010/020 |
| IV — Asynchronous by nature | Operations are unchanged; a cross-replica retry returns the **same** `Operation` handle | FR-S8-032, AC-S8-005 |
| V — Least privilege | The shared store and the approval provider are reached with the server's existing identity; no broad credential is added | FR-S8-030/031 |
| VI — Multi-cluster ready | No new cluster path; the single `target_cluster` model is untouched | FR-S8-050 |
| VII — Versioned contracts | The release gate validates the rendered tree (`deployer diff`) and deploys pin an immutable **digest**; config/contract changes stay versioned | FR-S8-010/012/020/021/022/050 |
| VIII — Safe by default | Makes the required dedup + rate limit **actually hold** under replicas; mutating calls carry a required-or-derived idempotency key | FR-S8-030/031/032, AC-S8-003/004/005 |
| IX — Auditable | The gate validates every change and the digest is captured from the artifact, so what shipped is provable | FR-S8-010/022, AC-S8-001/002 |
| X — Risk-tiered, policy-driven | Production runs the pluggable `policy-center` approval provider; policy stays the authority; tiers are unchanged | FR-S8-031, AC-S8-004 |

## 7. Assumptions & dependencies

- The suite's CI/CD is **Argo-native**: a GitHub **org webhook** (`metasync`,
  `/github/push`) → Argo **Events** (`github-event-source` / `github-sensor`) →
  Argo **Workflows** (`luban-ci-kpack-template`), which **builds the image via
  kpack and updates GitOps** — but runs **no** lint/test gate. There is **no**
  GitHub Actions / GitLab CI / Jenkins in the suite.
- **`luban-ci-mcp` is not wired into that pipeline**: it builds via its own
  `Dockerfile` (`make push-quay`), so it currently has **no enforced gate**; S8
  closes that with an in-repo gate and records the pipeline wiring as a follow-up
  (§11 Q4).
- The gates already exist as `make` targets: `lint` (`uv run ruff check src
  tests`), `test` (`uv run pytest -q`), and `gitops-diff` (`deployer … diff`,
  exit `0`/`1`/`2`); S8 adds a single `make check` that composes them
  ([Makefile](../../../../Makefile#L18-L25), [deployer.md](../../../guides/deployer.md#L58-L60)).
- The image registry is **Quay** (`quay.io/luban-ci/luban-ci-mcp`); the push output
  reports the digest to pin (FR-S8-022).
- prd runs **more than one replica** ([prd overlay](../../../../../luban-ci-mcp-gitops/deploy/overlays/prd/kustomization.yaml)),
  which is exactly why the in-process rate limiter (FR-S8-030) and the in-memory
  approval provider (FR-S8-031) are insufficient in production today.
- The suite already carries a runbooks convention
  (`luban-ci/docs/ops/runbooks/`); S8 mirrors it in this product (FR-S8-040).
- The **`policy-center` approval provider** already exists
  ([approvals.py](../../../../src/luban_ci_mcp/approvals.py#L137-L147), `name =
  "policy-center"`, fail-closed) and is selectable via `approval_provider`
  ([config.py](../../../../src/luban_ci_mcp/config.py#L98)) — S8 selects it in
  production, it does not build it.
- The rate limiter is already **seam-shaped** enough to put a shared store behind
  it ([ratelimit.py](../../../../src/luban_ci_mcp/ratelimit.py#L30-L53)); Argo
  submissions already dedup **durably** by workflow label when a key is present
  ([operations.py](../../../../src/luban_ci_mcp/operations.py#L276-L289)).
- The deployer model and Kustomize overlays are the render path; Kustomize supports
  pinning `images[].digest`.

## 8. Resolved decisions

1. **S8 is hardening, not capability.** It makes the guarantees Articles VIII–X
   already state hold in production and makes the shipped artifact provable; it
   adds no tool, prompt, or bypass (FR-S8-030/031/032, Art. I).
2. **The release gate is a repo-local `make check`, not GitHub Actions.** The
   suite's CI is Argo-native (webhook → Argo Events → Workflows → kpack) with **no
   test gate**, and this repo builds via its own `Dockerfile`; so S8 defines a
   **host-agnostic** gate (`lint` + `test` + `gitops-diff`), makes it the
   documented release entrypoint, and records wiring it into the Argo pipeline as a
   `luban-ci` follow-up (FR-S8-010/011/012/013, §11 Q4).
3. **Deploys pin a digest, not a tag.** The render and the GitOps tree reference
   `repo@sha256:…`, captured from the pushed artifact; promotion is of bits, not of
   a movable name (FR-S8-020/021/022, AC-S8-002).
4. **The rate limiter consults a shared store in production.** A pluggable store
   keeps the in-process default for single-replica/dev; the guard stays **coarse
   and fail-closed**, never authorization (FR-S8-030, AC-S8-003).
5. **Production selects the `policy-center` approval provider.** Durable,
   cross-replica approval state, fail-closed on outage — the S5 provider, selected
   rather than rebuilt (FR-S8-031, AC-S8-004).
6. **The idempotency key is required or server-derived.** When the caller omits a
   key the server **derives** one from the resolved invocation, so dedup holds
   without caller cooperation and a cross-replica retry maps to the same
   `Operation` (FR-S8-032, AC-S8-005).
7. **Runbooks live under `docs/ops/runbooks/`** — the taxonomy `docs/README.md`
   already promises and the suite already follows — starting with the shipped
   failure/recovery paths (FR-S8-040/041, AC-S8-006).
8. **Safe defaults preserve today's behaviour.** With the new configuration unset
   the system behaves as it does now (single-replica in-process guards); production
   *opts in* to the shared store and the external approval provider (FR-S8-050).

## 9. Relationship to the product spec & stage numbering

S0–S7 delivered the governed surface and every stage is `Verified`. S8 is the
first stage that is **not** about the surface — it is the **production-readiness
increment** the product spec implies (safe-by-default, auditable, multi-replica)
but never scheduled. It delivers no new product-spec section; it makes existing
guarantees **true in production** and closes the release-gate / provenance /
runbook gaps. It adds the **S8 row** to product spec §10.

## 10. Constitution impact

**None required.** S8 is shaped to *satisfy* Articles VIII–X more completely, not
to alter them: it keeps one governed surface (Art. I), leaves authorization with
the platform (Art. II), adds no provisioning or Git mutation by the server
(Art. III), keeps `Operation` semantics (Art. IV), adds no broad credential
(Art. V), touches no cluster dimension (Art. VI), versions any config/contract
change and pins an immutable digest (Art. VII), makes dedup + rate limiting
actually hold (Art. VIII), strengthens provenance (Art. IX), and selects the
pluggable policy/approval provider without hardcoding (Art. X). No article text
changes.

## 11. Open questions

1. **Where does the shared rate-limit state live?** Recommended: put a shared
   store behind a small `RateLimitStore` interface and back it with a component the
   platform already runs (e.g. a Redis instance in the shared namespace), keeping
   the in-process store as the default when unset. *Alternative:* a
   Kubernetes-object-backed counter. To be finalized in
   [plan.md](plan.md) §2 (FR-S8-030).
2. **Is digest pinning required in `snd` too, or only `prd`?** Recommended: pin in
   **both** (uniform model, no mutable-tag path); `snd` keeps auto-sync but still
   deploys a digest.
3. **Which runbooks ship first?** Recommended: the five named in FR-S8-040
   (server unavailable, ArgoCD drift/`OutOfSync`, stuck/failed operation,
   policy/rate-limit denial, bad rollout/rollback). *Open:* whether to add a
   "promotion failed" runbook now or later.
4. **Should the release gate be wired into the suite's Argo CI pipeline?**
   Recommended: **yes, as a follow-up** — a `luban-ci` cross-repo change adding a
   gate step before the kpack build / GitOps update. S8 delivers the **in-repo**
   gate (FR-S8-011) and records the pipeline wiring as out of this repo's scope.
5. **Does the gate publish the digest into the GitOps tree automatically, or is
   the promotion a reviewed commit that pins it?** Recommended: the gate **emits**
   the digest (its output); the promotion remains a reviewed commit that pins it,
   preserving the current GitOps review flow (FR-S8-021).
