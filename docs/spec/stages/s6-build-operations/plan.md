# Plan — S6 Build operations

- **Version:** 0.1.0
- **Stage:** S6
- **Spec:** [spec.md](spec.md)
- **Status:** Verified

## 1. Approach

S0–S5 built a governed MCP surface for humans and agents, but the last verb
family the product spec names — **build operations** (§7.2/§7.4) — was never
scheduled. S6 completes the v1 surface by exposing the **build intent and build
observability** that Luban CI already owns, without re-implementing any of it:

- the build path exists and is driven by a **webhook → sensor → dispatcher →
  kpack** flow; §7.2 fixes the mapping ("reuse the existing webhook / dispatcher
  path; never submit kpack directly");
- the product spec already commits v1 to this shape: build is "primarily
  observability (status, logs, failure reason) plus a bounded `rebuild`/`retry`
  intent" (§7.4).

S6 adds **no new orchestration**. It re-emits the entry point the platform
already exposes and reads back the stream the platform already produces, behind
the **same** `Runtime.call()` pipeline and the **same** tool catalog (Art. I).
The server stays a **trigger + observer** (Art. III).

The work splits into three concerns:

1. **Observe.** Expose an app's build **status**, machine-readable **failure
   reason**, and **bounded logs**, resolved server-side within tenant scope.
2. **Trigger.** Add a single bounded `rebuild`/`retry` intent (`rebuild_app`) that
   re-emits the **dispatcher** path and returns an `Operation` (Art. IV).
3. **Reuse faithfully.** Inherit the CI pipeline and its **supersede/dedup**
   unchanged; hold no kpack/CI credential (Art. III, Art. V).

## 2. Technology choices

| Concern | Choice | Rationale |
|---|---|---|
| Language / build | Python 3.12, `uv`, `hatchling` | Continuity with S0–S5. |
| Build backing | The existing **webhook/dispatcher** path | §7.2's fixed mapping; never submit kpack (FR-S6-010, Art. III). |
| Trigger entry point | The **dispatcher entry point** the GitHub sensor drives | Inherits the CI pipeline + supersede/dedup unchanged (FR-S6-011, §11 Q1). |
| Operation kind | `webhook` (reads: `k8s_read`) | The catalog's reserved value for "re-emits the CI webhook/dispatcher path" (FR-S6-050, §8 decision 2). |
| Build reads | The app's **CI build stream** via the per-cluster read client | No new kpack CRD access; least privilege (FR-S6-020/042, §8 decision 4). |
| Build logs | Bounded tail/window with a server cap | Diagnose failures without an unbounded payload (FR-S6-022). |
| Intent model | One verb — `rebuild(app, ref? / build?)` | rebuild and retry are the same bounded intent (FR-S6-031, §8 decision 3). |
| Risk tier | Reads `read_only`; trigger `mutating_snd` | Sandbox-tier build; prod stays `promote`'s concern (FR-S6-041, §8 decision 5). |
| Submissions | The S2 `render_submission` / `WorkflowSubmission` / `OperationBackend.submit` seam | The trigger is a submission like any other write (FR-S6-040). |
| Config | `LUBAN_CI_MCP_*` (stream/namespace resolution, entry point, log cap) | Environment-driven with safe defaults (FR-S6-051). |
| Testing | Unit tests against a fake CI stream + a live acceptance | Deterministic CI; one real `orbstack` `snd` proof. |

## 3. Design

### 3.1 The build path, reused (Art. III)

```text
  (today)  GitHub webhook ─▶ sensor ─▶ dispatcher ─▶ kpack build
                             │            │
  (S6)  rebuild_app ─────────┘            └── the server re-emits the dispatcher
        (re-emits the dispatcher entry point; never touches kpack)
                             ▼
                 Operation(handle)  ◀── observed like every other write
```

The server **re-emits the dispatcher entry point** the webhook drives, carrying
server-resolved parameters, so the CI pipeline, the **supersede/dedup** logic and
the kpack submission all run unchanged inside Luban CI under its own
ServiceAccount (FR-S6-010/011/012). It **never** creates/patch kpack objects and
holds **no** CI credential (Art. III, Art. V, AC-S6-004). The submission rides the
existing `render_submission`/`WorkflowSubmission`/`OperationBackend.submit` seam,
so a build returns an `Operation` like any other write (FR-S6-030/040, Art. IV).

### 3.2 Build observability (reads)

```text
  app ──(resolve server-side from the registry)──▶ repo coordinates + CI stream
                                                        │
   list_builds / get_build / get_build_logs  ◀──────────┘  (per-cluster read client)
```

The registry already maps an `app` to its repository coordinates and CI
namespace, so the caller supplies only an `app` (product spec §7.4). The reads
resolve the app's **CI build stream** — its workflows/builds and their logs —
through the existing per-cluster read client, presenting the caller's identity; a
build's phase/steps and machine-readable **failure reason** are surfaced, and
logs are returned **bounded** (FR-S6-020/021/022). Reads are tenant-scoped and
cluster-aware: a caller from project X cannot read project Y's builds
(FR-S6-023, AC-S6-006). No new kpack CRD access is introduced (§8 decision 4).

### 3.3 The bounded build intent

```text
rebuild_app(app, ref?)            ─▶ resolve app + ref→revision  ─▶ re-emit dispatcher
rebuild_app(app, build=<prior>)   ─▶ retry that build's revision ─▶ re-emit dispatcher
```

A single `rebuild_app` verb expresses both **rebuild** (an `app`, optionally a
`ref`) and **retry** (a prior `build`'s revision) — they differ only by whether a
revision is pinned (§8 decision 3, FR-S6-031). The caller supplies **intent**
(`app` + optional `ref`/`build`); the repository coordinates, namespace, provider
and `git_ref → revision` are resolved server-side, and any caller-supplied
namespace/URL/secret is rejected (FR-S6-043, Art. VIII). The trigger is
idempotent/deduplicated — a caller `idempotency_key` or the dispatcher's dedup
maps a repeat to the existing build (FR-S6-032). It is rate-limited on the write
and `mutating_snd` (FR-S6-041).

### 3.4 Governance inheritance

The build tools live in the **catalog entries** and a new handler module (e.g.
`builds.py` registered into the existing `READ_HANDLERS`/`WRITE_HANDLERS`), not in
new cross-cutting code. Policy → authorize → submit, audit, span, rate limiting,
idempotency, plan/apply parity and the cluster dimension are inherited from
S2–S5, so FR-S6-040/041/044/060 and AC-S6-005 follow from the catalog plus the
reuse constraint (Art. I).

## 4. Testing strategy

- **Reuse test** — the trigger re-emits the **dispatcher** entry point and never
  submits a kpack object; supersede/dedup is inherited (an in-flight build at a
  different revision is superseded; a same-revision repeat is deduplicated).
- **Observability tests** — `list_builds`/`get_build` resolve an app's stream and
  surface status + a machine-readable failure reason; `get_build_logs` returns a
  **bounded** payload (the server cap is enforced).
- **Intent tests** — `rebuild_app(app)` builds a ref; `rebuild_app(app, build)` retries
  that build's revision; a repeat maps to the same build (idempotency/dedup).
- **Scoping tests** — a build read is tenant-scoped and cluster-aware; a
  cross-tenant read is denied; a caller-supplied namespace/URL/secret is rejected.
- **Governance test** — a build invocation is dispatched through the one pipeline;
  it is audited + spanned; the write is rate-limited; a denial carries a reason.
- **Contract test** — the build status/log schema is versioned and validated
  (Art. VII); the trigger reuses `operation.schema.json`; the `webhook` operation
  kind is populated; the `Operation` lifecycle is unchanged.
- **Live acceptance** — against the `orbstack` `snd` environment: list/get a
  build, read bounded logs, and trigger a `rebuild_app` that re-emits the
  dispatcher path and returns an `Operation` (supersede/dedup honored).

## 5. Rollout

1. Define the **build status/log** contract under `shared/contracts/schemas/`;
   add contract tests (Art. VII).
2. Add the build catalog entries: three `read_only` reads and the `mutating_snd`
   `rebuild_app` trigger (`operation_kind: webhook` for the trigger).
3. Implement the build **observability** handlers (app → CI build stream via the
   per-cluster read client; status, failure reason, bounded logs), tenant- and
   cluster-scoped.
4. Implement the **build trigger**: resolve the app's coordinates server-side,
   render the dispatcher submission, and submit it through the existing
   `OperationBackend` — reusing supersede/dedup, never touching kpack.
5. Wire the new handlers into the single pipeline
   (`READ_HANDLERS`/`WRITE_HANDLERS`) with the declared risk tiers and rate limit.
6. Add `LUBAN_CI_MCP_*` settings (CI stream/namespace resolution, dispatcher entry
   point, log-bound cap) with safe defaults.
7. Run the live acceptance against `orbstack` `snd` (reads + a rebuild that re-emits
   the dispatcher path).
8. Write the docs; flip S6 tasks and stage status (Proposed → In progress →
   Implemented → Verified) per the [status convention](../../../README.md#status-tracking).

> **Progress (In progress).** The build contract, catalog, observability, trigger,
> configuration, governance and documentation milestones (M1–M5, M7) have landed
> and the suite is green; the **live acceptance** (M6) remains — it needs a
> redeployed image and a real CI build stream against `orbstack` `snd`.

## 6. Risks & mitigations

| Risk | Mitigation |
|---|---|
| The server drifts into submitting kpack directly | §7.2's mapping is a hard requirement: the trigger re-emits the **dispatcher** path only; the reuse test fails on any kpack submission (FR-S6-010, AC-S6-004). |
| Re-emitting the dispatcher diverges from the webhook path | The trigger re-emits the **same entry point** the sensor drives, inheriting supersede/dedup unchanged (FR-S6-011/012, §8 decision 1). |
| Builds expose arbitrary parameters | Build **intent**, not parameters: only `app`/`ref`/`build` are accepted; coordinates, namespace and secrets are server-resolved (FR-S6-031/043, Art. VIII). |
| Logs become an unbounded data channel | Logs are windowed with a server-side cap (FR-S6-022). |
| A build read crosses tenant boundaries | The stream is resolved server-side and tenant-scoped; a cross-tenant read is denied (FR-S6-023, AC-S6-006). |
| The trigger becomes a duplicate-stream source | The trigger is idempotent/deduplicated and inherits supersede/dedup (FR-S6-012/032). |
| A new kpack/CI credential creeps in | The server holds none; reads use the per-cluster client; the trigger only re-emits (FR-S6-042, AC-S6-004). |
| The CI namespace/scope is caller-controlled | It is resolved server-side from the registry/cluster config; a caller-supplied namespace is rejected (§11 Q5, FR-S6-043). |
