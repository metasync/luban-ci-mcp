# luban-ci-mcp

A governed [Model Context Protocol](https://modelcontextprotocol.io) server that exposes **Luban CI operations** as a single capability surface for both human operators and autonomous AIOps agents.

- **Repository / product name:** `luban-ci-mcp`
- **Deployed service name:** `luban-ci-mcp-server`
- **Latest release:** `0.6.0` — image `quay.io/luban-ci/luban-ci-mcp:0.6.0` (pinned by digest); see the [CHANGELOG](CHANGELOG.md) for what shipped.
- **Status:** S0 (Foundations) **verified** — all 31 tasks done; the server deploys and reports ready in a cluster ([S0 tasks](docs/spec/stages/s0-foundations/tasks.md)). S1 (Read-only) is **verified** — all 30 tasks done; live acceptance passed all seven read surfaces against the `orbstack` dev cluster ([S1 tasks](docs/spec/stages/s1-read-only/tasks.md)). Deployment is **GitOps-first** (Kustomize overlays reconciled by ArgoCD) and verified in-cluster on `orbstack` — see the S1.5 (GitOps Deployment) stage ([S1.5 tasks](docs/spec/stages/s1.5-gitops-deployment/tasks.md)). S1.6 (Deployment Generator) is **verified**: the `deployer` CLI renders the GitOps tree from a committed `deploy.yaml` into a separate app-gitops repo, and the generated tree deploys cleanly to `orbstack` ([S1.6 tasks](docs/spec/stages/s1.6-deploy-cli/tasks.md)). S2 (Sandbox writes) is **verified** — all 39 tasks done; it plans and submits the sandbox (`snd`) setup workflows behind an Argo-backed operation backend, with in-process `render_plan` + `dry_run` parity and asynchronous `Operation` handles. Live acceptance passed on `orbstack`: `setup_project` and `register_location` were submitted and observed to a terminal phase, with attribution labels, idempotency, plan/apply parity and contract validation all confirmed ([S2 tasks](docs/spec/stages/s2-sandbox-writes/tasks.md), [plan/apply guide](docs/guides/plan-apply.md)). S3 (Platform bootstrap & readiness) is **verified** — all 40 tasks done; it adds a read-only `platform_status` readiness capability (resource `luban://platform/status` + tool), a governed `bootstrap_platform` write (risk tier `mutating_infra`, scope `platform:admin`) that submits the existing `luban-infra-setup-template`, and a fail-fast `PLATFORM_NOT_BOOTSTRAPPED` precondition that turns the downstream Git clone failure into a self-ordering error. Live acceptance passed on `orbstack`: readiness resolved `false`/heuristic, `bootstrap_platform` ran the real infra-setup workflow to `Succeeded`, the workflow-written `luban-platform-status` marker upgraded readiness to `true`/marker/authoritative, `setup_project` was blocked before and proceeded after the bootstrap, and the scope denial, idempotency and contract validation were all confirmed ([S3 tasks](docs/spec/stages/s3-platform-bootstrap/tasks.md), [reference](docs/reference/platform-bootstrap.md), [setup-order guide](docs/guides/setup-order.md)). S3.5 (Governed prod) is **verified** — it adds the production verb `promote` and *activates* the governance seams S2/S3 left declarative: a config-driven `local-config` policy provider (replacing the allow-all stub), enforced risk tiers (`mutating_prod`/`destructive` pin the environment to `prd` and require the `prd` grant; `destructive` is fail-closed), per-principal write rate limiting, mandatory per-agent attribution, and a hardened audit trail. Live acceptance passed on `orbstack`: `promote` was submitted and observed to a terminal phase with attribution and idempotency labels, a caller without the `prd` grant was denied and audited with no workflow created, the rate limit denied with a structured reason and submitted nothing, plan/`dry_run` parity held, a repeat key returned the same `operation_id` with no second workflow, and the live ClusterRole granted no `secrets` access or mutating verb beyond `workflows: create` ([S3.5 tasks](docs/spec/stages/s3.5-governed-prod/tasks.md), [promote guide](docs/guides/promote-to-prod.md), [policy reference](docs/reference/policy-provider.md), [risk-tiers & limits](docs/reference/risk-tiers-and-limits.md)). S4 (Multi-cluster) is **verified** — all 32 tasks done; it makes the `target_cluster` dimension real end to end: a **fail-closed cluster registry** (the `luban-config` `cluster_registry` name→descriptor map, replacing the conflated `cluster_map` and the silent first-entry fallback), **cluster-scoped resolution & authorization** (strict grants ∩ registry; an empty intersection denies; a caller-supplied cluster is honoured only when granted + registered), **cluster-aware routing** (a per-cluster client; submit/poll/cancel hit the resolved cluster's API server), and **per-cluster caller identity** (forward the bearer token for an OIDC-enabled cluster, else impersonate the caller via the server SA — no shared broad credential). Every submission stamps the `luban.io/cluster` label and carries `mcp.cluster` on its span/audit, all through the unchanged single `Runtime.call()` pipeline. Live acceptance passed against the `snd` server plus a disposable `k3d` second cluster registered by configuration only: a write targeting the second cluster landed there (returned `Operation.target.cluster` and the `luban.io/cluster` workflow label); `get_operation` read it back; a cluster that was unregistered/ungranted, a granted set that did not intersect the registry, and an empty grant set were all denied with no fallback; a registered-but-unreachable cluster surfaced as `cluster_unreachable` and was not substituted; the RBAC negative surfaced as `rbac_denied` (the cluster saw the caller, not a shared broad credential); every call emitted exactly one audit event carrying the resolved cluster (denials carried cluster + reason); and both transports returned identical results with a credential-free bridge ([S4 tasks](docs/spec/stages/s4-multi-cluster/tasks.md), [cluster registry reference](docs/reference/cluster-registry.md), [register-a-cluster guide](docs/guides/register-cluster.md)). S5 (AIOps integration) is **verified** — all 34 tasks done; the server publishes a machine-readable **registration descriptor** (`GET /descriptor`) so the AIOps tool-gateway / mcp-broker registers it as a **standard MCP upstream** — no bespoke protocol, no bypass. A `policy-center`-backed `PolicyDecisionProvider` delegates the run-time decision (fail-closed, with an opt-in, audited degrade) and a distinct, asynchronous **`Approval`** handle/provider **holds** a `require_approval` call and submits nothing before a grant — both selected server-side by configuration. Delegated-token (RFC 8693) agent identity keeps each agent a distinct, audited principal, and the configuration seam is closed (every S5 setting is environment-driven with safe defaults; nothing hardcoded) — all behind the unchanged single `Runtime.call()` pipeline. Live acceptance passed as a fresh, independent run against the deployed AIOps `policy-center` (v0.71.0) and identity-broker: the server registered behind the broker with the catalog intact (20 tools; `whoami` served as the `luban://whoami` resource); every decision carried `decision.provider=policy-center`; a `policy-center` outage **failed closed** (audited `deny`, nothing submitted); a `require_approval` call **held** (an `Approval`, no `Operation`), a repeated pending call returned the same handle, a verified-`oidc` **human** grant submitted the `Operation`, and a denial/expiry **denied with a reason and audited** it; the delegated agent was a distinct `agent:platform-gateway` principal with `on_behalf_of` preserved; direct (broker-less) access was equally governed (a token-less call is `401`, no extra capability) with platform RBAC the source of truth (`rbac_denied`); and both transports returned identical results with a credential-free bridge ([S5 tasks](docs/spec/stages/s5-aiops-integration/tasks.md), [broker-registration guide](docs/guides/register-with-aiops-broker.md), [policy provider reference](docs/reference/policy-provider.md), [approval flow reference](docs/reference/approval-flow.md)). S6 (Build operations) is **verified** — it closes the v1 surface with the last verb family the product spec names: **build observability** (three `read_only` reads — `list_builds`/`get_build`/`get_build_logs` — that resolve an app's CI build stream server-side within tenant scope and surface status, a machine-readable failure reason and **bounded** logs) and a single **bounded build intent** (`rebuild_app`, `mutating_snd`, `operation_kind: webhook`) that re-emits the existing CI **webhook/dispatcher** entry point — so the CI pipeline and its **supersede/dedup** run unchanged inside Luban CI — and returns an asynchronous `Operation`; the server **never** submits kpack and holds **no** kpack/CI credential. The build status/log payload is a versioned JSON Schema and every `LUBAN_CI_MCP_BUILD_*` setting is environment-driven with safe defaults — all behind the unchanged single `Runtime.call()` pipeline. The contract, catalog, observability, trigger and documentation milestones (M1–M5, M7) landed earlier and the suite is green; **live acceptance** (M6) passed on `orbstack` `snd` against the deployed `0.4.2` server — a platform-shaped build stream was listed and narrowed to tenant scope, a failed build's status, machine-readable reason and **bounded** logs were returned, and `rebuild_app` returned an `Operation` and re-emitted the real CI dispatcher (which accepted the server-resolved revision; supersede/dedup and idempotency held, a cross-tenant call was denied with a reason and audited, and no kpack object or credential was involved) ([S6 tasks](docs/spec/stages/s6-build-operations/tasks.md), [build-operations reference](docs/reference/build-operations.md)). S7 (Guided flows) is **verified** — all 19 tasks done; it completes the MCP surface model the product spec names (§7.3) with the last primitive, **prompts (guided flows)**. A prompt is **guidance, not an operation**: it returns authored, deterministic instructions that compose the **existing governed tools** in the canonical safe order (plan → apply; precondition read → write) — it submits nothing, holds no credential, and adds no capability, no bypass and no privilege. The five shipped flows (`promote_app_to_prod`, `onboard_dbt_code_location`, `bootstrap_platform`, `setup_python_app`, `rebuild_app`) are `kind: prompt` **catalog entries** (adding one is a catalog change, not a code change); the reserved `kind: prompt` is now populated and contract-tested; the S5 registration descriptor reflects the prompt surface (`prompts.count`, `descriptor_version` `2`); and a prompt request rides a thin governed path (bounded arguments, one audit event + one span) behind the unchanged single `Runtime.call()` pipeline. Live acceptance passed on `orbstack` `snd` against the deployed `0.5.0` server — a client listed the five flows and fetched one by name with deterministic, secret-free guidance referencing only existing governed tools, an undeclared argument and an unknown flow were both refused, the descriptor reported `prompts.count = 5`, and every prompt request was audited ([S7 tasks](docs/spec/stages/s7-guided-flows/tasks.md), [guided-flows reference](docs/reference/guided-flows.md)). S8 (Production hardening) is **verified** — all 20 tasks done; it is a **hardening increment, not a capability**: it adds no tool, no prompt and no bypass, and instead makes properties the constitution already requires (Art. VII–X) **hold in production**. It delivers a single **host-agnostic release gate** — `make check` composing `lint` + `test` + `deployer diff` drift, enforceable in-repo via a `pre-push` hook (`make hooks`) — making the shipped change provable; **immutable deploys** that pin the pushed artifact's **digest** (`repo@sha256:…`, captured by `scripts/image-digest.sh`) in the render and the GitOps tree so promotion is of *bits*, not a movable tag; **cross-replica state** — a **shared** rate-limit store so a caller's limit is not multiplied by the replica count, the **`policy-center`** approval provider selected in production so a pending approval is durable and visible across replicas (fail-closed on outage), and a **required-or-server-derived idempotency key** so a retry maps to the same `Operation` with no double-submit; and the promised **day-2 runbooks** under `docs/ops/runbooks/`. All inside the unchanged single `Runtime.call()` pipeline. Live acceptance passed on `orbstack` `snd` at **>1 replica**: `make check` failed a broken lint/drift change and passed a clean one; the manifest and tree pinned a digest equal to the pushed artifact and both pods' `imageID`; a burst across two replicas was denied at the configured limit (not replica-count × limit); an approval created on one replica was durable across a pod restart and read back from the other, and a provider outage denied and submitted nothing; a repeated call mapped to a single `Operation`; and the runbooks exist and are linked from the docs index ([S8 tasks](docs/spec/stages/s8-production-hardening/tasks.md), [production-hardening reference](docs/reference/production-hardening.md)).

## What it is

`luban-ci-mcp` is a **trigger + observer** for Luban CI. It translates MCP tool calls into the operations that Luban CI already supports — submitting Argo `WorkflowTemplate`s, reading their status, and reusing the CI webhook/dispatcher path — while enforcing identity, tenancy, and audit at the edge.

It does **not** provision resources, mutate Git repositories, or re-implement orchestration. That responsibility stays with Luban CI (`luban-ci`), whose workflows remain the actual operator.

## What it is not

- Not a general-purpose `kubectl` / shell gateway.
- Not a replacement for Argo Workflows, ArgoCD, or the `luban-provisioner` CLI.
- Not coupled to the Luban AIOps platform — AIOps connects to it as one MCP client among others.

## Repository layout

```
luban-ci-mcp/
├── deploy.yaml               # source of truth for the generated GitOps tree (deployer CLI)
├── docs/                     # design docs + SDD specifications
│   ├── architecture/         # system design, operation lifecycle, backend boundary
│   ├── concepts/             # governed surface, risk tiers, identity & tenancy
│   ├── guides/               # operation / usage guides (human + agent)
│   ├── ops/runbooks/         # day-2 operational runbooks
│   ├── reference/            # tool catalog reference, configuration keys
│   └── spec/                 # Spec-Driven Development artifacts
├── shared/contracts/schemas/ # machine-readable contracts (tool catalog, operation, identity, audit)
├── src/                      # server (luban_ci_mcp) + deployer CLI (luban_ci_mcp_deploy)
└── tests/                    # tests
```

## Where to start

1. [docs/spec/constitution.md](docs/spec/constitution.md) — the non-negotiable principles every stage must honor.
2. [docs/spec/product-spec.md](docs/spec/product-spec.md) — scope, consumers, boundaries, architecture, and delivery stages.
3. [shared/contracts/schemas/](shared/contracts/schemas/) — the machine-readable contracts that back the spec.

## Deployment (GitOps-first)

Deployment follows the same model as the rest of the Luban product suite: a
Kustomize tree reconciled by ArgoCD. The tree is **generated**, not hand-written:
[`deploy.yaml`](deploy.yaml) is the committed source of truth, and the `deployer`
CLI renders it into a **separate app-gitops working directory**
(`../luban-ci-mcp-gitops`, overridable with `-o/--output`). That directory is
tracked in its own gitops repo — ArgoCD reconciles *it*, and the app repo never
commits or pushes the generated tree. For the full command/flag reference, the
generated tree layout, and every `deploy.yaml` field, see the
[Deployer guide](docs/guides/deployer.md).

```sh
make gitops-init                       # render the tree into $(GITOPS_DIR)
make gitops-render                     # re-render in place
make gitops-diff                       # diff the existing tree vs a fresh render
```

The tree is a Kustomize `base/` with `overlays/{snd,prd}/` and one ArgoCD
`Application` per env (`argocd/<env>-luban-ci-mcp.yaml`) pointing at
`deploy/overlays/<env>`. `snd` auto-syncs (prune + self-heal) while `prd` is
manual. Each overlay sets the namespace (`<env>-luban-ci-mcp`), the HTTPRoute
hostname, the image tag, and replicas. The CLI performs **no git operations** —
committing/pushing the gitops repo is the operator's or CI's job.

`make` targets are consistent across the suite (`build`/`build-image`/`push-image`/`push-quay`/
`render`/`deploy`/`verify`/`argocd-apply`), driven by [Makefile.env](Makefile.env):

```sh
make build-image PLATFORM=linux/arm64   # docker build -t $(IMAGE)
make push-quay IMAGE_TAG=0.3.0          # build + push to quay.io/luban-ci/luban-ci-mcp
make gitops-init                        # uv run deployer -o $(GITOPS_DIR) init
make render ENV=snd                     # kustomize build $(OVERLAY)
make deploy ENV=snd                     # kubectl apply the rendered overlay (bootstrap/dev)
make verify ENV=snd                     # assert the ENV resources exist
make argocd-apply ENV=snd               # register the ArgoCD Application
```

The deploy tree pulls the image from **Quay** (`quay.io/luban-ci/luban-ci-mcp`);
Harbor remains available as an internal alternative. Both push flows — including
the registry credentials — are covered in the
[publish-image guide](docs/guides/publish-image.md).

| Env | Namespace | HTTPRoute host | ArgoCD sync |
|---|---|---|---|
| `snd` | `snd-luban-ci-mcp` | `snd-luban-ci-mcp.apps.k8s.orb.local` | automated (prune + self-heal) |
| `prd` | `prd-luban-ci-mcp` | `luban-ci-mcp.apps.metasync.cc` | manual |

## Release gate

One **host-agnostic** command validates a change before release:

```sh
make check        # lint (ruff) + tests (pytest) + GitOps drift (deployer diff)
```

`make check` composes the same targets a developer runs, so it cannot drift from
local, and it **exits non-zero if any gate fails** — a lint error, a failing test,
or a GitOps tree that drifts from [`deploy.yaml`](deploy.yaml) (a hand-edit
without a re-render). It is the **single documented release entrypoint**: the
suite's CI is **Argo-native** (webhook → Argo Events → Argo Workflows → kpack),
not GitHub Actions / GitLab CI / Jenkins, and adding a gate step there is a
separate `luban-ci` change.

Enforce it in-repo so it is not left to memory:

```sh
make hooks        # git config core.hooksPath .githooks → pre-push runs 'make check'
```

See the [release guide](docs/guides/release.md).

## Relationship to neighbouring products

| Product | Relationship |
|---|---|
| `luban-ci` | The operator. `luban-ci-mcp` triggers and observes its workflows. |
| `luban-aiops` | A consumer. Its agent runtime reaches `luban-ci-mcp` through the AIOps tool-gateway / mcp-broker, subject to its policy layer. |
| `dbt-dagsterizer`, `dagster-gateway` | Downstream of code-location operations; not directly integrated. |
