# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## \[0.6.0] - 2027-01-03

Stage S8 (Production hardening) is **verified**: it closes the **day-2 gaps**
that make the verified v1 suite safe to *operate* in production. It adds **no**
tool, no prompt and no bypass — it makes properties the constitution already
requires (Art. VII–X) actually **hold** in a real, multi-replica deployment, all
inside the unchanged single `Runtime.call()` pipeline (Art. I).

### Added

- **Single release gate** (S8 M1): `make check` composes `lint` (`ruff check src
  tests`) + `test` (`pytest`, incl. the contract tests) + `gitops-diff` (`deployer
  diff`) and **exits non-zero** when any gate fails (FR-S8-010/012). It is the one
  **host-agnostic** release entrypoint — the suite's CI is **Argo-native** (no
  GitHub Actions / GitLab CI / Jenkins) — and is enforceable in-repo via a
  `pre-push` hook (`make hooks`), so the gate is not left to memory (FR-S8-011/013).
- **Shared rate-limit store** (S8 M3): a `RateLimitStore` seam behind the limiter;
  the **in-process** store stays the single-replica/dev default, and production
  selects a **shared** backend (`LUBAN_CI_MCP_RATE_LIMIT_STORE=redis`) so a
  caller's limit holds **across replicas** instead of being multiplied by the
  replica count (FR-S8-030). The guard stays coarse and **fail-closed** on store
  outage.
- **Server-derived idempotency key** (S8 M3): a mutating invocation's key is now
  **required or server-derived** — when the caller omits one the server derives it
  from the resolved invocation (principal, tool, target, bound arguments), so a
  retry, including a cross-replica retry, maps to the **same `Operation`** and
  cannot double-submit (FR-S8-032).
- **Day-2 runbooks** (S8 M4): the `docs/ops/runbooks/` set the taxonomy promised —
  server unavailable, ArgoCD drift, stuck operation, denied call, bad rollout —
  with an index, each naming symptom / check / recovery (FR-S8-040/041).
- **Production-hardening reference** (S8 M6):
  [production-hardening.md](docs/reference/production-hardening.md) documents the
  release gate, the digest model, the cross-replica state model and the runbooks
  (FR-S8-060).

### Changed

- **Deploys pin an immutable digest, not a mutable tag** (S8 M2): the deployer
  model, the render and the GitOps tree reference `repo@sha256:…` captured from the
  pushed artifact (`scripts/image-digest.sh`, invoked by `make push-quay`), so a tag
  repush cannot silently change what a pod runs and promotion is of **bits**, not of
  a movable name (FR-S8-020/021/022). `snd` and `prd` both deploy a digest.
- **`policy-center` approval provider selected in production** (S8 M3):
  `LUBAN_CI_MCP_APPROVAL_PROVIDER=policy-center` externalizes approval state so a
  pending approval is **durable** across a pod restart and visible across replicas;
  a provider outage **fails closed** (deny, submit nothing) (FR-S8-031).
- New configuration is environment-driven under `LUBAN_CI_MCP_*` (and the deployer
  model) with **safe defaults** that preserve today's behaviour when unset
  (FR-S8-050). The tool catalog is **unchanged** — S8 adds no capability.

> Live acceptance (S8 M5) passed on `orbstack` `snd` at **>1 replica**: `make check`
> failed a deliberately-broken lint / drift change and passed a clean one; the
> deployed manifest and GitOps tree pinned a digest equal to the pushed artifact and
> to both pods' `imageID`; a burst across two replicas was denied at the configured
> limit (20), not replica-count × limit; a `require_approval` call created one
> durable `Approval` visible from the other replica and after both pods were
> recreated, and a `policy-center` outage denied and submitted nothing; a repeated
> mutating call (with and without a caller key) mapped to a single `Operation` with
> no double-submit; and the runbooks exist and are linked from the docs index. See
> the [S8 stage spec](docs/spec/stages/s8-production-hardening/spec.md) and the
> [production-hardening reference](docs/reference/production-hardening.md).

## \[0.5.0] - 2027-01-02

Stage S7 (Guided flows) is **verified**: it delivers the last of the three
tool-surface primitives the product spec names (product spec §7.3) — **prompts
(guided flows)** — completing the v1 surface begun in S0 and closed for verbs in
S6. A prompt is **guidance, not an operation**: it returns authored, deterministic
instructions that point a client/agent at the **existing governed tools** in the
canonical safe order (plan → apply; precondition read → write). It submits
nothing, holds no credential, and adds no capability, no bypass and no privilege
— the referenced tools remain the only path to effect, each under its own risk
tier and policy through the unchanged single `Runtime.call()` pipeline (Art. I,
III, X).

### Added

- **The MCP prompt surface** (S7 M1): the server advertises MCP **prompts**
  (`list_prompts`/`get_prompt`) from the **same** tool catalog the tools come from
  — no bespoke protocol, no second list. A prompt request rides a **thin governed
  path**: bounded-argument validation, **one audit event + one span**
  (`mcp/prompt/<name>`, principal, prompt name, arguments digest) and no
  operation to gate (Art. I, IX). Content is authored and **deterministic** for
  its inputs, carries **no** secret/credential/token, and any substituted
  argument is treated as **data only** (FR-S7-010/022/031/032).
- **Five shipped guided flows** (S7 M2): `promote_app_to_prod`,
  `onboard_dbt_code_location` (the two product-spec §7.3 examples),
  `bootstrap_platform`, `setup_python_app`, and `rebuild_app` — each a
  `kind: prompt` **catalog entry** whose messages reference only existing catalog
  tools, in order. Adding or removing a flow is a **catalog change, not a code
  change** (FR-S7-020/021/023, AC-S7-005).
- **Versioned prompt contract** (S7 M4): the reserved `kind: prompt` is now
  **populated**; the catalog schema gains a prompt entry's `guides` (the tools the
  flow guides) and `messages`, contract-tested against the served catalog
  (FR-S7-040, AC-S7-004).
- **Prompt surface in the registration descriptor** (S7 M5): the S5 descriptor
  (`GET /descriptor`) is extended with `prompts.count` (derived from the catalog,
  `descriptor_version` `1`→`2`) so the AIOps broker registers prompts as part of
  the **same** standard MCP upstream (FR-S7-050).
- **Prompt setting** (S7 M4): `prompts_enabled` (default `true`) — the surface is
  environment-driven with a safe default; no flow is hardcoded outside the catalog
  (FR-S7-041).
- **Reference** (S7 M7): [guided-flows.md](docs/reference/guided-flows.md)
  documents what a prompt is and is not, the governed-tools relationship, the
  shipped flows and the configuration key (FR-S7-060).

### Changed

- The tool catalog grows from 24 to **29 capabilities** (24 tools + 1 resource +
  **5 prompts**); `catalog_version` `0.6.0`→`0.7.0`. The prompts are `read_only`
  guidance — they add no verb and no mutating path (Art. I, X).

> Live acceptance (S7 M6) passed on `orbstack` `snd` against the deployed `0.5.0`
> server: a client listed the five flows and fetched one by name with deterministic,
> secret-free guidance referencing only existing governed tools; an undeclared
> argument and an unknown flow were both refused; the descriptor reported
> `prompts.count = 5` (`descriptor_version` `2`); and every prompt request emitted
> exactly one audit event (an `allow`/`prompt guidance; no operation` decision, or
> a machine-readable rejection reason) with its own trace id. See the
> [S7 stage spec](docs/spec/stages/s7-guided-flows/spec.md) and the
> [guided-flows reference](docs/reference/guided-flows.md).

## \[0.4.2] - 2027-01-02

### Fixed

- **`get_build_logs` reads a multi-container workflow pod.** An Argo build pod
  runs more than one container (the step's `main` plus the executor's
  `init`/`wait`), so reading the pod's logs without naming a container was
  rejected by the API (`a container name must be specified …`). The read now
  selects the `main` step container explicitly (FR-S6-022).

### Security

- **Read RBAC grants workflow pod logs.** The read `ClusterRole` now carries the
  minimum needed to read a build's logs — `pods` (`get`/`list`/`watch`) and
  `pods/log` (`get`) — so `get_build_logs` resolves within the caller's tenant
  scope instead of failing on `pods is forbidden` (FR-S6-030, AC-S6-002). No
  `secrets` access is added and no new mutating verb is introduced (Art. V).

## \[0.4.1] - 2027-01-02

### Fixed

- **`rebuild_app` no longer submits an empty revision.** A plain rebuild now
  resolves the `git_ref → revision` mapping **server-side from the app's CI build
  stream** — the `luban-revision` label of the app's latest `app+ref` build,
  read through the existing per-cluster read client — instead of sending
  `revision: ""`, which the CI dispatcher rejected (`Error: revision arg is
  required`). The server holds no git credential and queries no external host
  (Art. III/V). A stream with no build yet has nothing to rebuild and is refused
  with a machine-readable reason rather than submitting a doomed workflow
  (FR-S6-043; S6 spec §8 decision 8).

## \[0.4.0] - 2027-01-02

Stage S6 (Build operations) is **in progress** — the contract, catalog,
observability and trigger milestones (M1–M5) and the documentation milestone
(M7) have landed; the live acceptance milestone (M6) remains pending a redeployed
image and a real CI build stream. S6 completes the v1 surface by exposing the last
verb family the product spec names — **build operations** (product spec §7.2,
§7.4) — without re-implementing any of it: the server **re-emits the existing CI
webhook/dispatcher entry point** and **observes the build stream the platform
already produces**, behind the **same** `Runtime.call()` pipeline and the **same**
tool catalog.

### Added

- **Build observability** (S6 M2): three `read_only` reads — `list_builds`,
  `get_build`, `get_build_logs` — resolve an app's **CI build stream** server-side
  and return its builds, a single build's status/phase, and a **machine-readable
  failure reason** (`build_failed`, `superseded`) on a failed build. Logs are
  returned **bounded** (a caller tail clamped to a server cap). The app, its
  repository coordinates and its CI namespace are resolved server-side from the
  registry; a caller supplies only an `app` and reads are tenant- and
  cluster-scoped (FR-S6-020…023, Art. I, VIII).
- **Bounded build trigger** (S6 M3): a single `rebuild_app` verb (`mutating_snd`,
  `operation_kind: webhook`) expressing both **rebuild** (`app`, optional `ref`)
  and **retry** (`app`, a prior `build` to re-pin its revision). It re-emits the
  **dispatcher entry point** the GitHub webhook drives — so the CI pipeline, its
  **supersede/dedup** semantics and the kpack submission all run unchanged inside
  Luban CI under its own ServiceAccount — and returns an asynchronous
  **`Operation`** through the existing `render_submission`/`OperationBackend.submit`
  seam. The server **never** submits a kpack object and holds **no** kpack/CI
  credential (FR-S6-010…012, FR-S6-030…032, Art. III, IV, V).
- **Versioned build contract** (S6 M1/M5): `shared/contracts/schemas/build.schema.json`
  (`BuildSummary` / `BuildHistory` / `BuildLogs`), contract-tested; the trigger
  reuses the Article IV `operation.schema.json`; the catalog's reserved
  `operation_kind: webhook` is now **populated** and the `Operation` lifecycle is
  unchanged (FR-S6-050, Art. VII).
- **Build settings** (S6 M5): environment-driven `LUBAN_CI_MCP_BUILD_*` keys —
  stream/label resolution (`build_app_label`, `build_revision_label`,
  `build_supersede_key_label`), the dispatcher entry point
  (`build_dispatch_template`), the credential secret (`build_git_creds_secret`),
  the default ref (`build_default_git_ref`) and the log bound
  (`build_log_default_lines` / `build_log_max_lines`) — all with safe defaults;
  nothing is hardcoded (FR-S6-051).
- **Reference** (S6 M7): [build-operations.md](docs/reference/build-operations.md)
  documents the read surface, the trigger, **intent-vs-parameters**, the
  reuse-the-dispatcher constraint, supersede/dedup and the configuration keys
  (FR-S6-070).

### Changed

- The tool catalog grows from 20 to 24 tools (three `k8s_read` reads and one
  `webhook` write), all governed through the single `Runtime.call()` pipeline;
  the trigger is rate-limited on the write, and every build invocation still
  emits exactly one audit event and one span (FR-S6-040/041/060, Art. I, IX, X).

## \[0.3.0] - 2027-01-01

Stage S5 (AIOps integration) is **verified**: the broker-registration,
policy-delegation, approval-path, agent-identity, governance-invariant,
configuration, acceptance and documentation milestones (M1–M8) have landed — M2/M3
**contract-first**, ahead of the AIOps `policy-center` service — and the deployed
service and `luban-ci-mcp` have passed both a **joint live acceptance** and a
**fresh, independent live acceptance** against the deployed `policy-center`
(v0.71.0) and identity-broker (all legs green).

### Added

- **Registration descriptor** (S5 M1): the server publishes a machine-readable
  registration descriptor at `/descriptor` — transport URL, auth scheme, catalog
  version/digest and health paths — **derived from the tool catalog +
  configuration**, so the AIOps tool-gateway / mcp-broker registers the server as
  a **standard MCP upstream** declaratively, with no bespoke protocol and no
  embedded broker client. `catalog.digest` pins the exact served catalog (the
  single source of truth); no second tool list is introduced (FR-S5-010…012).
- **`policy-center` policy provider** (S5 M2): a `policy-center`-backed
  `PolicyDecisionProvider`, selectable server-side by configuration
  (`policy_provider: policy-center`), delegates the run-time decision to the AIOps
  `policy-center` over a single synchronous `POST /policy/evaluate`. It is
  **fail-closed** — an error/timeout/unreachable service denies and submits
  nothing, never `allow` — with an opt-in, bounded, audited degrade to
  `local-config`; the provider name and matched rule ride the audit trail. The
  decision contract, the provider seam and the single `Runtime.call()` pipeline
  are unchanged (FR-S5-020…024).
- **Real approval path** (S5 M3): `require_approval` now returns a distinct,
  versioned **`Approval`** handle (`pending | approved | denied | expired`) and
  submits **nothing** until it is granted, managed by a selectable
  `ApprovalProvider` — the self-contained `in-memory` provider by default, or the
  AIOps `policy-center` approval API. On grant the (idempotent) `Operation` is
  submitted; on denial/expiry the call is denied and audited; a repeated pending
  call returns the same handle. Modeling approval as its own handle keeps the
  Article IV `Operation` lifecycle unchanged (FR-S5-030…034).
- **Agent identity & attribution** (S5 M4): identity resolution now reads the
  AIOps identity-broker's **delegated** token (RFC 8693): the acting
  agent/service is the `act.sub` — normalised to a distinct `agent:<name>`
  principal (`kind: agent`) — and the human it acts for is the token `sub`,
  carried as `on_behalf_of` and stamped on the workflow labels
  (`luban.io/requested-by`, `luban.io/on-behalf-of`) and the audit event. A
  delegated token would otherwise mis-resolve as the human (it carries the
  human's `groups`/`roles`); reading `act` keeps the agent a distinct, audited
  principal with no shared agent credential. An explicit `luban_on_behalf_of`
  claim still wins. Per-principal rate limiting and independent revocation are
  inherited unchanged from S3.5 (FR-S5-040…042).
- **Governance invariants verified** (S5 M5): the AIOps integration adds no new
  capability or credential. One governed surface holds — the MCP tool list is the
  catalog's (no second, hand-maintained list) and a policy denial is enforced
  identically whether the server is reached directly or proxied, so direct access
  confers nothing extra. The stdio bridge gains no policy seam and holds no
  policy-center credential (it forwards the caller's token and resolves no
  policy). Every invocation still emits exactly one audit event and one span, and
  a delegated `policy-center` decision — including a fail-closed degradation —
  carries its provider, matched rule and machine-readable reason
  (FR-S5-013/050/051/070/080).
- **S5 configuration seam closed** (S5 M6): every S5 setting (policy provider,
  policy-center endpoint/auth/timeout, opt-in degrade, approval
  provider/endpoint/timeout) is environment-driven under `LUBAN_CI_MCP_*` with
  safe, offline defaults — selecting `policy-center` without an endpoint fails
  fast rather than falling back to a built-in URL, so nothing is hardcoded; the
  descriptor stays derived from configuration + catalog. Also documents the S4
  registry-key seam the S5 live acceptance surfaced: a deployment reading a
  `luban-config` that still carries the legacy `cluster_map` key sets
  `LUBAN_CI_MCP_CLUSTER_REGISTRY_KEY=cluster_map` (FR-S5-061).
- **S5 contracts**: versioned JSON Schemas for the `Approval` handle, the
  policy-center evaluate request, the vendored `policy-decision` v2, and the
  MCP-upstream **registration descriptor**, with contract tests guarding drift
  (FR-S5-060).
- **New settings**: `policy_center_endpoint` / `policy_center_token` /
  `policy_center_timeout_seconds` / `policy_center_degrade_to_local_config`,
  `approval_provider` / `approval_endpoint` / `approval_timeout_seconds`, and
  `oidc_issuer_url` (the authorization-server URL advertised in the OAuth
  metadata when the issuer is not itself a URL — e.g. the AIOps identity-broker's
  `luban-identity-broker` string) — all environment-driven under `LUBAN_CI_MCP_*`
  with safe defaults; no endpoint or credential is hardcoded (FR-S5-040/061).
- **Fail-closed `policy-center` approval provider**: the provider normalizes
  transport, malformed-JSON and schema-mismatch failures to `ApprovalError` on
  **both** the create and the lookup paths, so an unreachable `policy-center`
  yields a clean, audited denial — nothing submitted — rather than an unhandled
  error (FR-S5-030/031).
- **Roles-claim fallback**: identity resolution now accepts the AIOps
  identity-broker's standard `roles` claim when the `luban_roles` claim is absent,
  so `policy-center`'s canonical roles (`platform-admin | approver | operator |
  developer`) reach the decision request (SPEC-089 R-4/R-5).
- **S5 documentation** (S5 M8): a [broker-registration guide](docs/guides/register-with-aiops-broker.md)
  (register the server behind the AIOps tool-gateway / mcp-broker from its
  descriptor) and an [approval-flow reference](docs/reference/approval-flow.md);
  the [policy provider reference](docs/reference/policy-provider.md) now spells
  out the `policy-center` decision mapping (FR-S5-090).

> The AIOps-side `policy-center` service (decision + approval APIs) is specified
> by **`luban-aiops` SPEC-089** and is now built and deployed; the two have passed
> **joint live acceptance** and a **fresh, independent live acceptance** (S5 M7 —
> all legs green). See the [S5 stage spec](docs/spec/stages/s5-aiops-integration/spec.md),
> the [policy provider reference](docs/reference/policy-provider.md) and the
> [approval flow reference](docs/reference/approval-flow.md).

## \[0.2.0] - 2026-12-22

Stage S1 (Read-only) — a governed read/observation surface over a live Luban CI
cluster. S1 exposes no mutating capability (Art. III, Art. V).

Stage S2 (Sandbox writes) — a governed **write** surface that plans and submits
the sandbox (`snd`) setup workflows Luban CI already encapsulates, behind an
Argo-backed operation backend. It **triggers + observes** only and never
provisions resources, mutates Git, or shells out (Art. III).

Stage S3 (Platform bootstrap & readiness) — makes the one-time, per-organization
platform bring-up observable and triggerable through the same governed surface,
and makes project-scoped writes **self-ordering** so they fail with an actionable
precondition instead of a downstream Git clone error. It adds a read-only
readiness capability, a governed bootstrap write, and a fail-fast precondition
(Art. I, Art. III).

Stage S3.5 (Governed prod) — adds one production verb (`promote`) and
*activates* the governance seams S2/S3 left declarative: a config-driven policy
provider, enforced risk tiers, per-principal write rate limiting, mandatory
per-agent attribution, and a hardened audit trail. It adds no new governance
path — the seams already exist in the single `Runtime.call()` pipeline (Art. I,
Art. X).

Stage S4 (Multi-cluster) — makes the `target_cluster` dimension real end to end,
honouring the constitution's "from day one" mandate and the product-spec §9
promise that *adding a second cluster is a registration step, not a refactor*. It
replaces the conflated `cluster_map` and the silent first-entry fallback with a
**fail-closed cluster registry**, **cluster-scoped resolution and
authorization**, **cluster-aware routing**, and **per-cluster caller identity** —
all through the **unchanged** single `Runtime.call()` pipeline (Art. I, Art. VI).

### Changed

- **Single-sourced server version**: the distribution version is now read from
  `luban_ci_mcp.__version__` via `pyproject.toml` `[tool.hatch.version]` — there is
  no second literal to drift. The `deployer` CLI keeps its own, independent
  version (FR-S1.6-011).
- **Image registry → Quay**: the GitOps deploy tree now pulls the image
  from the public `quay.io/luban-ci/luban-ci-mcp` (declared in `deploy.yaml`)
  instead of Harbor, so the cluster needs no `imagePullSecret` or in-cluster
  registry DNS. Publish a tag with `make push-quay IMAGE_TAG=<tag>`. This
  supersedes the S1.5 "Harbor" registry decision.

### Added

- **Fail-closed cluster registry** (S4): the `luban-config` `cluster_map`
  (env-name→URL) is reshaped to a **`cluster_registry`** mapping a logical cluster
  name to a connection descriptor (`{ "server": …, "auth": "oidc"|"impersonate" }`,
  or a bare URL). A cluster absent from the registry is **unavailable** — the
  server never substitutes a default (FR-S4-010/011). A malformed registry fails
  closed as `cluster_unreachable`.
- **Strict cluster resolution** (S4): `resolve_cluster()` resolves the target as
  the intersection of the principal's granted `clusters` and the registry; an
  **empty intersection denies** (no silent "first registered" fallback) and a
  caller-supplied cluster is honoured only when it is a granted, registered
  cluster (FR-S4-012/013, AC-S4-003/007). Resolution is deterministic (FR-S4-041).
- **Cluster-aware routing** (S4): a per-cluster `KubernetesPlatformFactory`
  resolves the API client by cluster name; `ArgoOperationBackend` submits on the
  resolved cluster's API server and routes `poll`/`result`/`cancel` back to the
  cluster the operation was submitted to (FR-S4-020/021, AC-S4-001/006). The
  `PlatformClient`/`OperationBackend` interfaces are unchanged — no handler learns
  about clusters (FR-S4-022, Art. I).
- **Per-cluster caller identity** (S4): each cluster request presents the caller —
  forward the bearer token for an `oidc` cluster, else the server SA **impersonates**
  the caller's subject/groups via `Impersonate-User`/`Impersonate-Group`
  (FR-S4-030/031, Art. V). No shared broad credential; a cluster-local denial
  surfaces as `rbac_denied` and is never retried elsewhere (FR-S4-032).
- **Operation ↔ cluster correlation** (S4): every submission stamps the resolved
  cluster as the `luban.io/cluster` workflow label; `Operation.target.cluster` and
  `RenderPlan.cluster` always carry the resolved cluster — never a caller-supplied
  value (FR-S4-040, AC-S4-007).
- **Cluster observability & audit** (S4): spans carry `mcp.cluster`; the single
  audit event carries the resolved `target.cluster`, so every invocation is
  correlated to its cluster (FR-S4-050, AC-S4-008).
- **New settings** (S4): `cluster_registry_key` (default `cluster_registry`) and
  `cluster_default_auth` (default `impersonate`), environment-driven under
  `LUBAN_CI_MCP_*`; no cluster value is hardcoded (FR-S4-061).
- **S4 docs**: the [cluster registry & per-cluster auth reference](docs/reference/cluster-registry.md)
  and the [register-a-cluster guide](docs/guides/register-cluster.md).
- **Readiness capability** (S3): `platform_status` — a read-only, in-process
  capability (also the resource `luban://platform/status`) that reports whether
  the platform infra has been bootstrapped, resolving readiness from a
  platform-maintained marker ConfigMap (authoritative) or, failing that, a
  workflow-history heuristic (FR-S3-010/011). It never silently reports "true":
  an inconclusive state resolves to `false` and exposes its basis via
  `source`/`confidence`.
- **Status marker writer** (S3, cross-repo — `luban-ci`): the
  `luban-infra-setup-template` now writes the `luban-platform-status` ConfigMap
  on success, upgrading `platform_status` from the workflow-history heuristic to
  `source: marker`, `confidence: authoritative` (FR-S3-011, §7 cross-repo
  dependency).
- **Bootstrap capability** (S3): `bootstrap_platform` — a governed write
  (`risk_tier: mutating_infra`, `required_scope: platform:admin`) that submits
  the existing `luban-infra-setup-template` through the **unchanged** S2
  submission path, inheriting idempotency, attribution, plan/apply parity, and
  audit; it returns an async `Operation` and the server never creates the Git
  project or holds a provider credential (FR-S3-020/021/022/024, Art. III).
- **Self-ordering precondition** (S3): project-scoped setup tools consult
  readiness before submitting and fail fast with a structured
  `PLATFORM_NOT_BOOTSTRAPPED` error naming `bootstrap_platform` as the remedy,
  instead of dying inside a downstream Git clone step; an unreadable or
  heuristic signal never over-blocks — the call proceeds with an audit advisory
  (FR-S3-030/031/032).
- **`platform-status` contract** (S3): a JSON Schema (draft 2020-12) with a
  Pydantic mirror and contract tests guarding drift, plus the `preconditions`
  block on `render_plan`/`dry_run` output (FR-S3-032/050, Art. VII).
- **New `mutating_infra` risk tier** (S3): for org-scoped, environment-independent
  bring-up operations — neither ephemeral sandbox work nor production-environment
  mutation (constitution 0.2.0, Art. X).
- **S3 docs**: [docs/reference/platform-bootstrap.md](docs/reference/platform-bootstrap.md)
  (capabilities, configuration, and the `PLATFORM_NOT_BOOTSTRAPPED` error
  taxonomy) and the [setup-order guide](docs/guides/setup-order.md)
  (platform → infra bootstrap → project → application).
- **Production promotion capability** (S3.5): `promote` — a governed write
  (`risk_tier: mutating_prod`, `environment_scope: prd`, `idempotent: true`) that
  submits the `luban-promotion-template` through the **unchanged** S2 submission
  path, inheriting idempotency, attribution, plan/apply parity and audit. Its
  effective environment is pinned to `prd`, so the caller's `prd` grant is
  required (FR-S3.5-010/011/012/013).
- **Run-time policy provider** (S3.5): a `local-config`
  `PolicyDecisionProvider` evaluates a committed, config-referenced declarative
  document (rules → `allow`/`deny`/`require_approval`) and replaces the
  allow-all stub; the matched rule is recorded as provenance on the audit event,
  and `require_approval` is surfaced as a denial-with-reason until an approval
  path exists (S5). Selected by configuration in `build_runtime()` — no handler
  branches on it (FR-S3.5-030/031/032/033).
- **Risk-tier enforcement** (S3.5): a central guard in `Runtime.call()` pins a
  `mutating_prod`/`destructive` capability's effective environment to `prd`
  (requiring the `prd` grant) and treats `destructive` as **fail-closed** — it is
  denied unless policy explicitly allows it (a decision naming a matched rule).
  A catalog validator rejects a prod/destructive entry not scoped to `prd`
  (FR-S3.5-020/021, Art. X).
- **Per-principal rate limiting** (S3.5): a per-`(principal, tool)`
  sliding-window limiter guards writes *before* submit; on exceed it denies with
  a structured reason, records `result_status: rate_limited`, and submits no
  workflow. Limits are configuration-driven (`rate_limit_window_seconds`,
  `rate_limit_max_writes`); reads and `dry_run` are not throttled (FR-S3.5-040/041/042).
- **Per-principal identity & mandatory attribution** (S3.5): each agent is keyed
  by its distinct `agent:<name>` principal (independently rate-limited and
  attributed) and a submission that would lack a `luban.io/requested-by` label is
  **refused** rather than submitted anonymously (FR-S3.5-050/051).
- **Audit hardening** (S3.5): `audit-event.schema.json` + its Pydantic mirror
  carry policy provenance (`matched_rule`) and a rate-limit `reason`; exactly one
  event is emitted per invocation across allow/deny/require_approval/rate_limited,
  with only an arguments digest (never a secret); an `operation_id` correlates
  operational events while policy/rate-limit denials carry none (FR-S3.5-060/061/062/070).
- **S3.5 docs**: the [promote-to-prod guide](docs/guides/promote-to-prod.md),
  the [policy-provider reference](docs/reference/policy-provider.md), and the
  [risk-tiers & limits reference](docs/reference/risk-tiers-and-limits.md).
- **Write capabilities** (S2): `setup_project`, `setup_python_app`,
  `setup_dagster_platform`, `setup_dagster_gateway`, `setup_dagster_code_location`,
  `setup_dagster_dbt_code_location`, `register_location`, and `register_platform`
  — each a catalog entry with `risk_tier: mutating_snd` and
  `operation_kind: argo_workflow`, dispatched through the same `Runtime.call()`
  pipeline and returning an asynchronous `Operation` handle immediately
  (Art. I, Art. IV).
- **`render_plan`** (S2): computes the exact workflow submission — template,
  server-resolved namespace, bounded parameters, and attribution/idempotency
  labels — in-process and read-only: no mutation and no workflow submission (the
  target cluster is resolved via a read-only cluster-map lookup); a mutating tool
  invoked with `dry_run: true` returns the identical object, so plan and apply
  can never diverge (FR-S2-030/031/032).
- **Argo-backed operation backend** (S2): `ArgoOperationBackend` implements the
  unchanged `submit`/`poll`/`result`/`cancel` protocol over Argo `Workflow`s and
  is selected by configuration (`operation_backend`); there is no
  handler-level branching on the backend (FR-S2-010/015).
- **Attribution & idempotency** (S2): every submitted workflow is stamped with
  `requested-by` / `on-behalf-of` / `idempotency-key` labels; a re-submit with a
  matching idempotency key returns the existing operation instead of creating a
  second workflow (FR-S2-012, AC-S2-003).
- **Thin `register-*` `WorkflowTemplate`s** (S2, in `luban-ci`):
  `register-location-template` and `register-platform-template` mutate the GitOps
  registry **inside the workflow**, so the MCP server never shells out
  (AC-S2-007).
- **Read capabilities**: `list_workflow_runs`, `get_workflow_run`,
  `list_applications`, `list_tenants`, `get_platform_registry`,
  `get_code_location_registry`, and `get_cluster_config` — each a catalog entry
  with `risk_tier: read_only`, dispatched through the same `Runtime.call()`
  pipeline as S0 (Art. I, Art. X).
- **Read-only platform client**: a `PlatformClient` interface backed by an
  in-cluster `KubernetesPlatformClient` that reads Argo `Workflow` /
  `Application` / `AppProject` and core `ConfigMap` / `Namespace`, with no
  caller-supplied cluster or credentials (Art. III, Art. V).
- **ArgoCD-based discovery**: tenants from `AppProject`s (`<env>-<project>`) and
  the application/registry inventory from `Application`s (`<env>-<project>-<app>`),
  resolving registry namespaces from `spec.destination.namespace` plus the shared
  `gateway` namespace — no caller-supplied namespace and no Luban CI change
  (Art. VIII).
- **Server-side tenant isolation**: a `TenantScope` narrows every read to the
  caller's granted projects, deriving `ci-<slug>` / `<env>-<slug>` namespaces with
  the dispatcher's slug rule; cross-tenant reads fail closed (Art. I, Art. VIII).
- **Cluster resolution**: the target cluster is resolved from `luban-config`
  `cluster_map` and the identity context; a mismatched caller-supplied cluster is
  rejected as a `scope_violation` (Art. VI, Art. VIII).
- **Fail-closed error semantics**: distinct, audited codes for
  `cluster_unreachable`, `rbac_denied`, `not_found`, and `scope_violation`
  (Art. IX).
- **Contracts**: JSON Schemas (draft 2020-12) for the workflow summary,
  application summary, platform registry, code-location registry, tenant, and
  cluster configuration payloads, with Pydantic models mirroring them and
  contract tests guarding drift (Art. VII).
- **Docs**: [docs/architecture/read-surface.md](docs/architecture/read-surface.md),
  [docs/concepts/tenancy.md](docs/concepts/tenancy.md), and
  [docs/reference/read-capabilities.md](docs/reference/read-capabilities.md).
- **Write docs** (S2): [docs/architecture/write-surface.md](docs/architecture/write-surface.md),
  [docs/reference/write-capabilities.md](docs/reference/write-capabilities.md), and
  the [plan/apply guide](docs/guides/plan-apply.md).
- **Deployment generator (`deployer`)** (S1.6): a self-contained CLI
  (`luban_ci_mcp_deploy`, with no dependency on the server runtime and its own
  version) renders the GitOps tree from a committed `deploy.yaml` — `init` /
  `render` / `diff`, deterministic, with `-c/--config`, `-o/--output`, and
  `-f/--force`. The deploy template (the S1.5 Kustomize skeleton) ships as
  package data (Art. VII, Art. VIII). See the
  [Deployer guide](docs/guides/deployer.md) for usage and the `deploy.yaml`
  reference.

### Changed

- **Cluster registry key** (S4): the registry is read from the new
  `cluster_registry` key rather than the conflated `cluster_map` — a **breaking
  config change** (spec §11 Q5). The new key lets a deployment migrate its
  `luban-config` data without a code change; a malformed or absent entry denies
  rather than falling back. Cluster resolution no longer falls back to the first
  registered cluster.
- **Default policy provider is now `local-config`** (S3.5): the allow-all stub is
  no longer the default — the server evaluates the shipped, fail-closed policy
  document unless a deployment selects `policy_provider: allow-all`. New settings
  `policy_provider`/`policy_path` and `rate_limit_window_seconds`/
  `rate_limit_max_writes` were added with safe defaults; a `local-config`
  deployment whose document is missing fails at startup.
- **GitOps-first deployment**: the raw manifests were replaced by a Kustomize
  `deploy/` tree — a `deploy/base/` (ServiceAccount, RBAC, ConfigMap, Deployment,
  Service, HTTPRoute) with `deploy/overlays/{snd,prd}/` per-env overlays and
  `deploy/argocd/` `Application`s (`snd-luban-ci-mcp` auto-syncs with prune +
  self-heal; `prd-luban-ci-mcp` is manual). Env scoping is now
  `<env>-luban-ci-mcp`, aligning the product with the rest of the Luban suite.
- **Suite-consistent Makefile**: added `Makefile.env` and standardized targets to
  the product-suite pattern — `build`, `build-image`, `push-image`, `render`,
  `deploy`, `undeploy`, `verify`, and `argocd-apply` — so `make build`/`make deploy`
  work uniformly across Luban products.
- **Generated GitOps tree** (S1.6): the committed in-repo `deploy/` tree is
  replaced by one **generated** from `deploy.yaml` and written into a separate
  app-gitops working directory (`../luban-ci-mcp-gitops`, overridable with
  `-o/--output`). The app repo no longer commits or pushes the tree — ArgoCD
  reconciles the gitops repo, and the CLI performs **no git operations**.
  `make gitops-init`/`gitops-render`/`gitops-diff` wrap the CLI.

### Fixed

- **In-cluster client bootstrap**: `KubernetesPlatformClient.from_in_cluster()`
  called a non-existent `kubernetes.config.load_in_cluster_config`; corrected to
  `load_incluster_config()`. The defect was caught by the deploy-based smoke test
  against the `orbstack` cluster — the first time the real in-cluster
  ServiceAccount path was exercised — and is now guarded by a regression test.

### Security

- **Read-only ClusterRole**: `luban-ci-mcp-read` allowlists
  `argoproj.io/{workflows,workflowtemplates,clusterworkflowtemplates,applications,appprojects}`
  and `""/{configmaps,namespaces}` with `get`/`list`/`watch` only — no mutating
  verb on any resource and no access to `secrets` (Art. V, AC-S1-002). The S0
  namespace Role is retained and unchanged.
- **Minimum submit verbs** (S2): the same ClusterRole gains exactly
  `create` on `argoproj.io/workflows` (plus the S1 `get`/`list`/`watch`) — the
  only mutating verb granted, with no `secrets` access (FR-S2-020, Art. V,
  AC-S2-005). Submitted workflows execute under Luban CI's own `luban-ci-sa`,
  whose credentials the server never holds (FR-S2-021, AC-S2-011).
- **No added privilege** (S3): the bootstrap is a workflow *submission* (the S2
  verb already granted) and the readiness read only needs `get` on the status
  ConfigMap (an S1 read verb). S3 adds **no** mutating verb and no `secrets`
  access (FR-S3-041, Art. V); the Git token is used inside the workflow under
  `luban-ci-sa`, never by the server (FR-S3-042). `bootstrap_platform` is gated
  behind a coarse `platform:admin` scope, with platform RBAC remaining the source
  of truth (FR-S3-040, Art. II).
- **No added privilege** (S3.5): `promote` is a workflow *submission* (the S2 verb
  already granted), so S3.5 adds **no** mutating RBAC verb and no `secrets`
  access (Art. V). The promotion runs inside `luban-promotion-template` under
  Luban CI's own ServiceAccount — the server holds no provider credential. The
  policy provider is a coarse guard; platform RBAC stays the source of truth
  (Art. II). Audit records only an arguments digest — never a secret value
  (FR-S3.5-061).

## \[0.1.0] - 2026-12-17

Stage S0 (Foundations) — the first implementation of `luban-ci-mcp`, a governed
MCP server that exposes Luban CI operations as a single capability surface for
both human operators and autonomous AIOps agents.

### Added

- **Governed capability surface**: a single runtime that wraps every capability
  with the same pipeline — identity resolution, policy decision, coarse
  authorization, audit emission, and tracing — so humans and agents share one
  surface and the same guardrails (Art. I).
- **Capabilities (S0)**: the `luban://whoami` resource and the `get_operation`
  tool, both backed by the operation abstraction.
- **Identity & authorization**: Keycloak OIDC bearer-token validation against a
  JWKS document (RS256; issuer, audience, and expiry checks), agent/service
  principal resolution into `agent:<name>` identities, `on_behalf_of`
  preservation, and a fail-closed coarse authorization gate for
  tenant/environment/cluster scope.
- **Operations abstraction**: an `OperationBackend` protocol with
  `submit`/`poll`/`result`/`cancel` and the
  `submitted`/`running`/`succeeded`/`failed`/`partial`/`cancelled` lifecycle;
  S0 ships a mock backend.
- **Transports**: stdio and streamable HTTP served from the same server object,
  plus `/healthz` and `/readyz` probe routes.
- **Local stdio bridge**: `luban-ci-mcp-server bridge` forwards stdio MCP
  clients to a remote server using only the caller's bearer token and holds no
  cluster credentials (AC-007).
- **Policy seam**: a `PolicyDecisionProvider` interface with an allow-all stub,
  so a real policy provider can be dropped in without touching any capability.
- **Observability**: OpenTelemetry tracing and structured JSON-lines audit
  events emitted once per invocation, recording an argument digest rather than
  raw arguments.
- **Machine-readable contracts**: JSON Schema (draft 2020-12) for the tool
  catalog, tool invocation, identity context, operation, and audit event, with
  Pydantic models mirroring them and contract tests guarding against drift.
- **Deployment manifests**: a dedicated `luban-ci-mcp` namespace,
  ServiceAccount, least-privilege Role, Deployment, Service, and ConfigMap.
- **Packaging & tooling**: a `uv` + `hatchling` package exposing the
  `luban-ci-mcp-server` entry point (`serve` and `bridge` subcommands), a
  Makefile (`sync`/`lint`/`fmt`/`test`/`build`/`image`/`deploy`), and a minimal
  Dockerfile.
- **Spec-Driven Development set**: constitution, product spec, and the S0 stage
  spec/plan/tasks under `docs/spec/`.
- **Tests**: contract, unit, integration (over both transports), and deployment
  (RBAC negative) suites.

### Security

- The deployed ServiceAccount is least-privilege: its Role grants only
  `get`/`list`/`watch` on ConfigMaps, never any Argo Workflows mutation, and no
  cluster-wide Role is created. Kubernetes and Argo RBAC remain the source of
  truth for authorization (Art. II).

### Docs

- Added `docs/spec/constitution.md`, `docs/spec/product-spec.md`, and the S0
  stage artifacts (`s0-foundations/spec.md`, `s0-foundations/plan.md`,
  `s0-foundations/tasks.md`).
