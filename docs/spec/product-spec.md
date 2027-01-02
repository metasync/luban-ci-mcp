# Product Spec — luban-ci-mcp

- **Version:** 0.1.0
- **Status:** Accepted
- **Related:** [constitution.md](constitution.md), [../shared/contracts/schemas/](../../shared/contracts/schemas/)

## 1. Summary

`luban-ci-mcp` is a governed MCP server that exposes Luban CI operations (bootstrapping, provisioning, promotion, build operations) as a single capability surface usable by both human operators and autonomous AIOps agents. It is a **trigger + observer**: it translates MCP tool calls into Argo `WorkflowTemplate` submissions and status reads, delegates all orchestration to Luban CI, and delegates authorization to the platform.

## 2. Problem

Luban CI today has no programmatic, governed control surface. Its verbs are reachable only through:

- the `luban-provisioner` CLI,
- manual `kubectl` / `argo submit` of `WorkflowTemplate`s, and
- Git webhooks.

This blocks two things:

1. **Agentic operation** — AIOps agents cannot safely perform bootstrapping/deployment tasks the way a human engineer does via Argo Workflows / ArgoCD.
2. **A uniform governed surface** — there is no single place where human and agent actions share the same authorization, tenancy, and audit trail.

## 3. Goals

- Expose Luban CI operations through MCP with a **consistent, versioned tool catalog**.
- Provide **one governed surface** for humans and agents (Article I).
- Enforce **least privilege** with a dedicated ServiceAccount and per-agent identities (Article V).
- Make every operation **asynchronous** with an explicit lifecycle and partial-failure reporting (Article IV, VIII).
- Be **auditable and observable** end to end (Article IX).
- Be **multi-cluster ready** in design, even if v1 is single-cluster (Article VI).
- Be **extensible by policy** without re-architecture (Article X).

## 4. Non-goals

- Replacing `luban-provisioner`, Argo Workflows, or ArgoCD.
- A general-purpose cluster/command gateway.
- Implementing provisioning or Git-mutation logic inside the server.
- Coupling to the Luban AIOps platform (it is one consumer, not the owner).
- A human approval workflow as a v1 requirement (approval is a *policy decision*, not hardcoded — see §8).

## 5. Consumers

| Consumer | Identity path | Notes |
|---|---|---|
| Human developer / DevOps engineer | OIDC via Keycloak (existing `snd` / `prd` realms); token forwarded through the remote HTTP transport | Interactive MCP clients (IDE/CLI). |
| AIOps agent | Service identity (per-agent client credentials / workload identity) via the AIOps identity-broker | Reaches the server through the AIOps tool-gateway / mcp-broker, subject to the AIOps policy layer. |

## 6. System context

```
Human dev/DevOps ─┐
                  ├─▶ MCP client ─▶ [ luban-ci-mcp-server ] ─▶ Argo / Kubernetes API
AIOps agent ──────┘        ▲                     │
  (via policy /            │                     └─▶ (observe) Workflow status, logs
   tool-gateway)     MCP protocol
```

- The server is a **Deployment** in its own namespace, under a dedicated least-privilege ServiceAccount.
- It exposes **two transports, one brain**: remote MCP over Streamable HTTP (for agents / remote clients, behind the existing gateway + Keycloak), and a local stdio bridge (for IDE clients) that forwards to the remote server with the caller's token.
- The **actual orchestration** runs inside Argo workflows under Luban CI's own ServiceAccounts. The MCP server never holds those privileges.

## 7. Architecture

### 7.1 Operation abstraction

A single internal interface — `submit / poll / cancel / result` — backs every write tool, implemented against the Kubernetes/Argo API today. This isolates the backend so a future Luban CI control-plane API can replace Argo without changing any tool schema.

### 7.2 Backend mapping

| Verb family | Backing mechanism |
|---|---|
| infra init / update | existing infra `WorkflowTemplate`s |
| project setup | `luban-project-setup-template` |
| python-app / dagster platform / gateway / code-location setup | matching setup templates |
| promote snd→prd | `luban-promotion-template` |
| `register-location` / `register-platform` | **new thin `WorkflowTemplate`s** (they mutate GitOps repos; no CLI shell-outs) |
| build operations | reuse the existing **webhook / dispatcher** path; never submit kpack directly |
| `dry-run` / `config` render | **in-process, read-only** (no mutation, no workflow submission) — the "plan" half of plan/apply |

### 7.3 Tool-surface model

- **Resources** (read-only): workflow status/history, app registry, platform and code-location registries, tenant namespaces, effective merged config, **render-plan**.
- **Tools** (mutating): the verb families above, excluding render.
- **Prompts** (guided flows): e.g. "onboard a dbt code location", "promote app to prod".

Every tool carries machine-readable metadata: `risk_tier`, `requires_approval`, `idempotent`, `tenant_scoped`, `environment_scoped`, `operation_backed`. This metadata is the contract consumed by both the AIOps policy layer and any approval flow.

### 7.4 Build operations (reframed)

The server exposes build **intent**, not build **parameters**. Tools take an `app` (and optional `ref`) and resolve everything else server-side from the registry. This avoids the tight coupling to repository parameters, prevents injection/typo risk, and routes through the existing supersede/dedup logic. In v1, build is primarily **observability** (status, logs, failure reason) plus a bounded `rebuild`/`retry` intent.

## 8. Identity, authorization & policy

- **Platform is the source of truth** (Article II). The caller's real identity is presented to Kubernetes/Argo so platform RBAC decides what may be submitted where. Where the cluster API is already OIDC-enabled against Keycloak, the user token is forwarded directly; impersonation is the fallback.
- **Per-agent identities.** Each agent gets a distinct service principal (`agent:<name>`) so it can be audited, rate-limited, and revoked independently. No shared broad ServiceAccount.
- **Attribution is always preserved.** Even though workflows execute under their own ServiceAccount, the requesting principal is recorded on the workflow (`luban.io/requested-by`, `luban.io/on-behalf-of`) and in the audit trail.
- **Tenancy.** A Luban tenant corresponds to a Luban project. Tenant scoping is derived from the authenticated principal and validated server-side; a caller from project X cannot name project Y.
- **Approval is policy.** v1 requires **run-time authorization** and **rate limiting** but not a manual approval gate, because most pipelines are pre-approved at design time. A `PolicyDecisionProvider` seam is kept so approval can be enabled per tool/tenant/environment later without re-architecture.

## 9. Multi-cluster

Multi-cluster is a target deliverable. Even in single-cluster v1:

- every `Operation` carries a `target_cluster` dimension (defaulting to the registered cluster),
- the cluster is resolved from the Luban cluster map and the tenant — never from a raw tool argument.

Adding a second cluster later is therefore a registration step, not a refactor.

## 10. Delivery stages

Full SDD increments (spec / plan / tasks) are authored per stage under `spec/stages/`.

| Stage | Scope |
|---|---|
| **S0 — Foundations** | Product scaffold, namespace, least-priv ServiceAccount + Role, both transports, Keycloak client registration, config loading, observability/audit skeleton, `Operation` abstraction against a mock backend. |
| **S1 — Read-only** | Workflow status/history (best-effort), ArgoCD application inventory, platform & code-location registries, tenant namespaces, cluster-scope config (reconstruction); ArgoCD-based discovery. |
| **S1.5 — GitOps Deployment** | Delivery-only: Kustomize base + `snd`/`prd` overlays reconciled by ArgoCD, env-scoped naming (`<env>-luban-ci-mcp`), and a suite-standard `Makefile`/`Makefile.env` so `make build`/`make deploy` are uniform across the Luban suite. Adds no capability. |
| **S1.6 — Deployment Generator** | Delivery-only: the `deployer` CLI renders the GitOps tree from a committed `deploy.yaml` into a separate app-gitops repo (init/render/diff; deterministic; `-f`/`-o`; no git operations); supersedes S1.5's in-repo committed `deploy/`. Adds no capability. |
| **S2 — Sandbox writes** | In-process template `render-plan` (the plan half of plan/apply); submit setup workflows + new `register-*` templates; async handles + status. |
| **S3 — Platform bootstrap & readiness** | Read-only `platform_status` readiness (status marker + workflow-history heuristic); governed `bootstrap_platform` bring-up of the shared infra repos through the S2 submission path; fail-fast project-write precondition (`PLATFORM_NOT_BOOTSTRAPPED`); `platform:admin` scope; the `mutating_infra` risk tier. |
| **S3.5 — Governed prod** | The remainder of the original S3: promote→prd, `mutating_prod`/`destructive`, run-time authorization, rate limiting, per-principal identity, audit hardening. |
| **S4 — Multi-cluster** | Cluster dimension end to end. |
| **S5 — AIOps integration** | Register behind the AIOps tool-gateway / mcp-broker; delegate policy to `policy-center`. |
| **S6 — Build operations** | App-resolved build observability (status, logs, failure reason) plus a bounded `rebuild`/`retry` intent, reusing the existing webhook/dispatcher path; never submitting kpack directly. |
| **S7 — Guided flows (prompts)** | The MCP **prompt** primitive (§7.3): catalog-driven guided flows that compose the existing governed tools (e.g. "promote app to prod", "onboard a dbt code location"). A prompt is **guidance, not an operation** — it adds no capability, no bypass, and no privilege. |
| **S8 — Production hardening** | Delivery-only: a **hardening increment, not a capability** — no tool, prompt, or bypass is added. Makes the guarantees Articles VIII–X already name hold in a multi-replica production deployment: a single **host-agnostic release gate** (`make check` — lint + tests + GitOps drift, enforced in-repo), **immutable deploys** (the pushed artifact's **digest** pinned in the render and GitOps tree), **cross-replica state** (a shared rate-limit store, the `policy-center` approval provider selected in production, a required-or-server-derived idempotency key), and the promised **day-2 runbooks**. |

## 11. Contracts & versioning

All cross-boundary payloads are versioned JSON Schemas under [`shared/contracts/schemas/`](../../shared/contracts/schemas/):

- `tool-catalog.schema.json`
- `tool-invocation.schema.json`
- `operation.schema.json`
- `identity-context.schema.json`
- `audit-event.schema.json`

Tool schemas have a single source of truth and are tied to the `luban-provisioner` / workflow-template versions they depend on.

The **product version** is independent of the document/schema versions above
(the `- **Version:**` header on each spec is that document's own revision). The
released product version is tracked in the root [`CHANGELOG.md`](../../CHANGELOG.md);
the current release is **0.6.0** (image `quay.io/luban-ci/luban-ci-mcp:0.6.0`, pinned by digest).

## 12. Observability & audit

- Every invocation emits an **audit event** (principal, tool, target, decision, operation id, result) — see `audit-event.schema.json`.
- Every invocation emits an **OpenTelemetry span**, using the same conventions as the rest of Luban.
- Operation lifecycle events flow to the shared observability stack so an agent's action is traceable end to end.

## 13. Questions & resolutions

The four questions carried during v1 were resolved during delivery; **none remains
open for the v1 surface**.

| Question | Resolution |
|---|---|
| Single-cluster v1 vs. cluster-aware from the start | **Cluster-aware (S4).** Every `Operation` carries a `target_cluster`, resolved fail-closed from the registered cluster map ∩ the caller's grants — never a raw argument; submit/poll/cancel route to the resolved cluster's API server under the caller's own identity. Adding a cluster is a registration step, not a refactor. |
| v1 approval mechanism shape (interactive vs. policy config), and its mapping to `policy-center` later | **Policy config, not interactive (S5, S8).** The run-time `PolicyDecisionProvider` returns `allow` / `deny` / `require_approval`; a `require_approval` outcome creates an asynchronous `Approval` (**held** — nothing submitted) rather than a tool call. The production approval provider is `policy-center` (durable, cross-replica, fail-closed on outage). Approval is **opt-in per policy** — the shipped `policy.json` carries no `require_approval` rule, so v1 does not gate by default (§8). |
| Tenant → principal mapping source (Keycloak groups vs. ArgoCD `AppProject` bindings vs. a new registry) | **Signed token claims (S1, S4).** The caller's tenant / environment / cluster grants arrive as token claims (`luban_tenants` / `luban_environments` / `luban_clusters`, issued by the identity provider) with config defaults for local/dev; the server narrows every read to those grants (coarse, fail-closed) and the platform remains the authorization source of truth (Art. II). The *tenant inventory* surfaced by `list_tenants` is discovered from ArgoCD `AppProject`s — discovery, not authorization. |
| Whether build triggering is exposed in v1 at all, given it overlaps the webhook path | **Yes, as a bounded intent (S6).** `rebuild_app` (`mutating_snd`, `operation_kind: webhook`) re-emits the existing CI webhook / dispatcher path — so supersede/dedup run unchanged inside Luban CI — and returns an `Operation`; build observability (`list_builds` / `get_build` / `get_build_logs`) is read-only. The server never submits kpack and holds no CI credential. |

## 14. Product-level acceptance

- Human and agent callers reach the same governed surface with identical semantics.
- No tool can act outside the caller's authorized tenants/environments.
- Every mutating call returns an `Operation` handle and reports partial failures.
- Every invocation produces an audit event and a trace.
- Adding a second cluster requires no change to any tool schema.
