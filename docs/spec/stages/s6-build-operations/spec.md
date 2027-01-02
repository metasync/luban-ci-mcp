# Spec — S6 Build operations

- **Version:** 0.1.0
- **Stage:** S6
- **Status:** Verified
- **Constitution:** [../constitution.md](../../constitution.md)
- **Product spec:** [../product-spec.md](../../product-spec.md)
- **Predecessor:** [S5 spec](../s5-aiops-integration/spec.md) — Verified

## 1. Stage goal

Complete the v1 surface by delivering the last verb family the product spec
names but never schedules: **build operations** (product spec §7.2, §7.4).
Product spec §7.4 already commits v1 to this shape — "build is primarily
**observability** (status, logs, failure reason) plus a bounded `rebuild`/`retry`
intent" — and §13 open question 4 ("Whether build triggering is exposed in v1 at
all, given it overlaps the webhook path") is the one question deliberately left
open for a later stage. S6 is that stage.

Today the build surface is **absent** and deliberately deferred:

- There is **no build tool** in the catalog (20 tools; the closest reads,
  `list_workflow_runs`/`get_workflow_run`, are raw workflow queries, not
  app-resolved build intent).
- The [tool catalog schema](../../../../shared/contracts/schemas/tool-catalog.schema.json)
  already **reserves** `operation_kind: webhook` — "re-emits the CI
  webhook/dispatcher path" — but no tool uses it.
- The [S2 spec](../s2-sandbox-writes/spec.md) records the deferral explicitly:
  "**Build operations.** The webhook/dispatcher build path (product spec §7.4) is
  not part of S2."

S6 closes this with **three concerns**:

1. **Build observability** — app-resolved build **status**, **failure reason**,
   and bounded **logs**, resolved server-side within the caller's tenant scope.
2. **A bounded build intent** — a single `rebuild`/`retry` verb (`rebuild_app`)
   that re-emits the existing CI path and returns an `Operation` (Art. IV).
3. **Faithful reuse of the CI path** — the trigger reuses the existing
   **webhook/dispatcher** entry point and its supersede/dedup logic; the server
   **never** submits kpack objects and holds **no** CI credential (Art. III,
   Art. V).

All of it flows through the **same** `Runtime.call()` pipeline and the same tool
catalog (Art. I); the server stays a **trigger + observer** that front-runs the
build path the platform already owns (Art. III).

## 2. In scope

- **Build observability (reads)**: an app's build stream is listable and a single
  build's status, phase/steps, and **failure reason** are returned — resolved
  server-side from the app's CI build stream, within the caller's tenant scope
  (product spec §7.4).
- **Build logs (read)**: a build's logs are retrievable, **bounded** (a tail/
  window), so a caller can diagnose a failure without an unbounded payload.
- **A bounded build intent (write)**: a single `rebuild_app` verb that takes an
  `app` (and optional `ref`, or a prior `build` to **retry**) and re-emits the
  existing CI build path, returning an asynchronous `Operation` (Art. IV).
- **Faithful reuse of the CI path**: the trigger re-emits the existing
  **webhook/dispatcher** entry point — the exact path the GitHub webhook drives —
  so the CI pipeline, the **supersede/dedup** semantics, and the kpack submission
  all run unchanged inside Luban CI under its own ServiceAccount. The server
  **never** submits kpack and **never** bypasses the dispatcher (Art. III).
- **Build intent, not build parameters** (product spec §7.4): the caller supplies
  an `app` and an optional `ref`/`build`; the repository coordinates, namespace,
  environment, `git_ref → revision`, and provider are resolved **server-side from
  the registry** — no raw URL, namespace, secret, or shell string is accepted
  (Art. VIII).
- **Governance**: build tools are first-class catalog entries dispatched through
  the single `Runtime.call()` pipeline, with declared risk tiers
  (`read_only` reads; a `mutating_snd` trigger), tenant/cluster scoping, rate
  limiting on the write, idempotency, and policy authority — one governed surface
  (Art. I, II, V, VIII, X).
- **Contracts & configuration**: the build status/log payload is a versioned JSON
  Schema under `shared/contracts/schemas/`; the trigger reuses the Article IV
  `operation.schema.json`; CI-stream/namespace resolution and the log bound are
  `LUBAN_CI_MCP_*`-driven with safe defaults.
- **Observability & audit**: every build invocation still emits exactly one audit
  event and one span, carrying a machine-readable reason on a denial/failure
  (Art. IX).
- **Documentation**: the build surface (intent, observability, and the reuse
  constraint).
- **Live acceptance**: a build trigger that re-emits the dispatcher path (with
  supersede/dedup honored) plus build status/log reads proven against the
  `orbstack` `snd` environment.

## 3. Out of scope

- **Submitting kpack directly.** The server MUST NOT create/patch kpack `Image`/
  `Build` objects or invoke a kpack workflow; it reuses the webhook/dispatcher
  path only (Art. III, product spec §7.2).
- **Owning the CI pipeline.** The dispatcher, the kpack template, the build
  image/registry, and the supersede/dedup policy are owned by `luban-ci`; S6
  *reuses* them, it does not reimplement or extend them.
- **Build *parameters*.** Environment variables, build args, sub-paths, registry
  namespaces, and secrets are never caller-supplied; they remain resolved by the
  CI pipeline (product spec §7.4, Art. VIII).
- **Promotion / deployment.** Building is distinct from promoting; `promote`
  remains S3.5's prod-tier verb. S6 adds no prod deployment path.
- **A build scheduler or fan-out.** S6 exposes a single app-scoped intent; it
  does not schedule, chain, or fan out builds.
- **Changing the supersede/dedup policy.** The dispatcher's supersede/dedup
  semantics are inherited unchanged; S6 must not alter them.
- **New credentials.** S6 introduces no kpack credential, no CI webhook secret,
  and no broad ServiceAccount (Art. V).

## 4. Requirements

### 4.1 Faithful reuse of the CI path (Art. III)

- **FR-S6-010** Build operations MUST reuse the existing CI **webhook/dispatcher**
  path (product spec §7.2). The server MUST NOT submit kpack objects (`Image`/
  `Build`) and MUST NOT invoke the kpack pipeline directly (Art. III).
- **FR-S6-011** The build trigger MUST re-emit the **dispatcher entry point** the
  GitHub webhook drives, carrying server-resolved parameters, so the CI pipeline
  and its orchestration run unchanged inside Luban CI under its own
  ServiceAccount (Art. III).
- **FR-S6-012** The trigger MUST inherit the existing **supersede/dedup**
  semantics: an in-flight build for the same stream at a different revision is
  superseded, and a repeat for the same revision is deduplicated — the server
  MUST NOT bypass or re-implement them.

### 4.2 Build observability (reads)

- **FR-S6-020** The server MUST expose an app's **build status** within the
  caller's tenant scope — a list of an app's builds and a single build's status,
  resolved from the app's CI build stream (product spec §7.4).
- **FR-S6-021** When a build has failed, the server MUST surface a
  **machine-readable failure reason** on the build's status.
- **FR-S6-022** The server MUST expose a build's **logs**, **bounded** (a
  caller-selectable tail/window with a server-side cap) — never an unbounded
  payload.
- **FR-S6-023** Build reads MUST be **tenant-scoped** and cluster-aware: the app
  and its CI build stream are resolved server-side, and a caller from project X
  MUST NOT read project Y's builds (Art. I, Art. VIII).

### 4.3 The bounded build intent (the write)

- **FR-S6-030** A build trigger MUST return an asynchronous **`Operation`**
  (Art. IV); the build itself runs inside Luban CI under its own ServiceAccount,
  never synchronously in the server (Art. III).
- **FR-S6-031** The trigger MUST expose a single bounded **rebuild/retry**
  intent: rebuild an `app` (optionally a `ref`) or **retry** a specific prior
  `build` (the same revision). It MUST NOT accept free-form build parameters
  (product spec §7.4, Art. VIII).
- **FR-S6-032** The trigger MUST be **idempotent/deduplicated**: a repeat of the
  same intent maps to the existing build (a caller `idempotency_key` or the
  dispatcher's dedup), never a duplicate build stream (Art. VIII).

### 4.4 Governance, scoping & safety

- **FR-S6-040** Build tools MUST be catalog entries dispatched through the single
  `Runtime.call()` pipeline — inheriting policy → authorize → submit, audit and
  tracing — with no separate path (Art. I, Art. IX, Art. X).
- **FR-S6-041** Build tools MUST declare a risk tier: reads are `read_only`; the
  build trigger is `mutating_snd` (v1) — rate-limited on the write and
  policy-driven; whether it ever requires approval stays a `policy` decision, not
  a per-tool hardcode (Art. VIII, Art. X).
- **FR-S6-042** Least privilege MUST hold (Art. V): the server holds **no** kpack
  credential and **no** CI webhook secret; build reads use the existing
  per-cluster read client presenting the caller's identity; the trigger re-emits
  the dispatcher path rather than holding build credentials.
- **FR-S6-043** No free-form value may reach a submission (Art. VIII): the repo
  URL, `app_name`, namespace, `git_ref → revision`, provider and any secret are
  resolved server-side from the registry/CI configuration; a caller-supplied
  namespace, URL, or secret is rejected.
- **FR-S6-044** Build operations MUST carry the multi-cluster dimension unchanged
  (Art. VI): the build stream is resolved on the operation's `target_cluster`,
  with no cross-cluster credential (FR-S4).

### 4.5 Contracts & configuration

- **FR-S6-050** The build **status/log** payload MUST be a versioned JSON Schema
  under [`shared/contracts/schemas/`](../../../../shared/contracts/schemas/) and
  contract-tested; the trigger reuses the Article IV `operation.schema.json`; the
  tool catalog remains the single source of truth (the `webhook` operation kind
  is now populated) (Art. VII).
- **FR-S6-051** New settings (CI build-stream/namespace resolution, the
  dispatcher entry point, the log-bound cap) MUST be environment-driven under
  `LUBAN_CI_MCP_*` with safe defaults; no endpoint, secret or template name is
  hardcoded (FR-S0-020).

### 4.6 Observability & audit

- **FR-S6-060** Every build invocation MUST still emit exactly one audit event
  and one OpenTelemetry span; a denial, a rate-limit, or a trigger/supersede
  outcome MUST carry a machine-readable reason (Art. IX).

### 4.7 Documentation

- **FR-S6-070** Document the build surface — build intent vs. parameters, the
  observability reads, the reuse-the-dispatcher constraint, and the supersede/
  dedup behavior.

## 5. Acceptance criteria

- **AC-S6-001** An app's builds are **listable** and a single build's status and
  machine-readable **failure reason** are returned, resolved server-side within
  the caller's tenant scope.
- **AC-S6-002** A failed build's **logs** are retrievable and **bounded** (a
  tail/window, server-capped).
- **AC-S6-003** A `rebuild_app` call returns an `Operation`; the build runs via
  the **dispatcher path**, and supersede/dedup is honored (no duplicate stream; an
  in-flight build at a different revision is superseded).
- **AC-S6-004** The server **never** submits kpack and holds **no** kpack
  credential and **no** CI webhook secret.
- **AC-S6-005** Build tools are equally governed: dispatched through the one
  pipeline, audited + spanned, rate-limited on the write, and policy-driven.
- **AC-S6-006** Build reads are **tenant-scoped** and cluster-aware; a
  cross-tenant read is denied, and no free-form URL/namespace/secret is accepted.
- **AC-S6-007** The build status/log contract is versioned and contract-tested;
  the `operation_kind: webhook` kind is populated; the Article IV `Operation`
  lifecycle is unchanged.

## 6. Constitution compliance

| Article | How S6 honors it | Requirements |
|---|---|---|
| I — One governed surface | Build tools are catalog entries on the single `Runtime.call()` pipeline; reads are tenant-scoped; no side channel | FR-S6-040/023, AC-S6-005/006 |
| II — Platform is authz source of truth | The build stream and coordinates are resolved from the platform registry; the pipeline keeps the coarse policy + platform RBAC order | FR-S6-023/043, AC-S6-006 |
| III — Trigger and observe only | The trigger re-emits the **dispatcher** path; the server never submits kpack and never re-implements the pipeline; the build runs under Luban CI's SA | FR-S6-010/011/030, AC-S6-003/004 |
| IV — Asynchronous by nature | A build intent returns an `Operation` handle; nothing runs synchronously | FR-S6-030, AC-S6-003/007 |
| V — Least privilege | No kpack credential, no CI webhook secret, no broad SA; reads use the per-cluster client; the stdio bridge gains nothing | FR-S6-042, AC-S6-004 |
| VI — Multi-cluster ready | The build stream is resolved on the operation's `target_cluster`; no cross-cluster credential | FR-S6-044 |
| VII — Versioned contracts | The build status/log schema is versioned + contract-tested; the trigger reuses `operation.schema.json`; the `webhook` operation kind is populated | FR-S6-050, AC-S6-007 |
| VIII — Safe by default | Build **intent**, not parameters; server-resolved coordinates; idempotent/deduplicated; bounded logs; rate-limited | FR-S6-031/032/041/043/022, AC-S6-002/003/006 |
| IX — Auditable | One audit event + span per invocation; a machine-readable reason on denial/rate-limit/outcome | FR-S6-060, AC-S6-005 |
| X — Risk-tiered, policy-driven | Declared risk tiers (`read_only`/`mutating_snd`); policy-driven; approval stays a policy decision | FR-S6-041, AC-S6-005 |

## 7. Assumptions & dependencies

- **Luban CI build path (external, `luban-ci`).** S6 depends on the existing,
  unchanged CI build path:
  - the **webhook/dispatcher** entry point (the GitHub sensor → the dispatcher
    template), which the server re-emits;
  - the **supersede/dedup** semantics implemented by the dispatcher (stop
    in-flight workflows for the same `app+ref` stream at a different revision;
    skip a duplicate for the same revision);
  - the CI build labels (`app`, `luban-revision`, `luban-supersede-key`) that let
    the server resolve an app's build stream.
- A reachable Luban CI cluster (the `orbstack` context) holds the server's
  namespace and the tenant CI namespaces; the build stream and logs are reachable
  through the server's per-cluster read client.
- The **registry** (ArgoCD applications / cluster config) maps an app to its
  repository coordinates and CI namespace, so the caller supplies only an `app`
  (product spec §7.4).
- The S2–S5 submission seam (`render_submission`, `WorkflowSubmission`,
  `OperationBackend.submit`), the single `Runtime.call()` pipeline, the policy
  provider, the rate limiter, and the audit/span pipeline exist and are unchanged
  in shape.
- **`luban-ci` counterpart.** The trigger re-emits the dispatcher entry point
  **as it exists**; if a dedicated build-dispatch template is preferred over
  reusing the sensor's dispatcher template, that is a `luban-ci`-side change
  tracked as a dependency (see §8 decision 1 and §11).

## 8. Resolved decisions

1. **Reuse the dispatcher entry point, not kpack.** The trigger re-emits the
   dispatcher path — the same entry point the GitHub webhook drives — so the CI
   pipeline, supersede/dedup and kpack submission run unchanged; the server never
   submits kpack (FR-S6-010/011, §11 Q1). *Considered and rejected:* a new
   thin build `WorkflowTemplate` wrapping the dispatcher script — it duplicates
   orchestration the dispatcher already owns (Art. III).
2. **The trigger is `operation_kind: webhook`.** The catalog value reserved (but
   unused) for "re-emits the CI webhook/dispatcher path" is exactly this verb, so
   S6 populates it rather than overloading `argo_workflow` (FR-S6-050, §11 Q2).
3. **rebuild and retry are one bounded intent.** `rebuild` (build an `app`/`ref`)
   and `retry` (re-run a prior build's revision) differ only by whether a
   revision is pinned, so a single `rebuild_app` verb with an optional prior
   `build` expresses both — one intent, not two near-duplicate tools
   (FR-S6-031, product spec §7.4).
4. **Build reads back on the CI build stream, not kpack CRDs.** Status/reason/logs
   are resolved from the app's **CI build stream** (its workflows/builds and their
   logs) through the existing per-cluster read client — no new kpack CRD access,
   preserving least privilege (FR-S6-020/042, §11 Q3).
5. **The build trigger is `mutating_snd` (v1).** A build produces a new image and
   a GitOps update inside sandbox scope; prod deployment remains `promote`'s
   prod-tier concern, so the trigger is sandbox-tier and rate-limited
   (FR-S6-041, §11 Q4).
6. **Logs are bounded and server-capped.** A caller may ask for a tail/window,
   but the server caps it; there is no unbounded log read (FR-S6-022).
7. **Q4 of the product spec is resolved by inclusion, bounded.** Build triggering
   *is* exposed, but only as the bounded `rebuild`/`retry` intent over the
   existing webhook/dispatcher path — not as a general build-parameter surface
   (§9; product spec §13 Q4).
8. **`git_ref → revision` is resolved from the CI build stream.** The dispatcher
   requires a concrete hex revision, and the server holds no git credential
   (Art. V), so a plain `rebuild` re-emits the app's **latest build revision** for
   its `app+ref` stream (read from the `luban-revision` label via the existing
   per-cluster read client) — never by querying git. A stream with no build yet
   has nothing to rebuild and is refused with a machine-readable reason
   (FR-S6-043, Art. III/V). *Considered and rejected:* resolving the ref via a
   live `git ls-remote`/provider API — it would add a git/egress dependency the
   trigger-and-observe server must not hold (Art. III/V).

## 9. Relationship to the product spec & stage numbering

This stage delivers product spec §7.4 (**Build operations (reframed)**) and the
§7.2 backend mapping for "build operations | reuse the existing webhook /
dispatcher path; never submit kpack directly". It resolves product-spec §13 open
question 4 ("Whether build triggering is exposed in v1 at all, given it overlaps
the webhook path") — **yes, as a bounded `rebuild`/`retry` intent** — and closes
the earlier deferral recorded in the [S2 spec](../s2-sandbox-writes/spec.md)
("Build operations … is not part of S2"). It adds the S6 row to product spec §10.

## 10. Constitution impact

**None required.** The stage is deliberately shaped to avoid any amendment: build
operations are catalog entries on the existing surface (Art. I), reuse the
existing CI path under Luban CI's own ServiceAccount (Art. III), return an
`Operation` (Art. IV), hold no new credential (Art. V), carry the cluster
dimension (Art. VI), add one versioned contract (Art. VII), accept intent not
parameters (Art. VIII), audit every call (Art. IX), and declare risk tiers (Art.
X). The `webhook` `operation_kind` was already reserved by the catalog schema, so
populating it is not a contract change.

## 11. Open questions (resolved at review)

1. **Which CI entry point is re-emitted — the sensor's dispatcher template, or a
   dedicated build-dispatch template?** Resolved: reuse the **existing dispatcher
   entry point** the webhook drives, so supersede/dedup and the kpack submission
   are inherited unchanged (FR-S6-010/011, §8 decision 1). A dedicated
   build-dispatch template in `luban-ci` is a possible future refinement, not a
   v1 requirement.
2. **What `operation_kind` do the build tools carry?** Resolved: reads are
   `k8s_read`; the trigger is `webhook` — the reserved value for "re-emits the CI
   webhook/dispatcher path" (FR-S6-050, §8 decision 2).
3. **How are builds read — kpack CRDs or the CI build stream?** Resolved: the
   **CI build stream** (workflows/builds + their logs) through the existing
   per-cluster read client; no new kpack CRD access (FR-S6-020/042, §8
   decision 4).
4. **What risk tier and environment scope does the trigger carry?** Resolved:
   `mutating_snd` in v1; prod deployment stays `promote`'s concern (FR-S6-041, §8
   decision 5).
5. **How is the CI namespace/scope resolved?** Resolved: **server-side** from the
   registry/cluster configuration that already maps an app to its coordinates;
   never caller-supplied (FR-S6-043).
6. **Are logs streamed or windowed?** Resolved: **windowed** — a bounded tail
   with a server-side cap (FR-S6-022, §8 decision 6).
