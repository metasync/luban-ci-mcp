# Spec — S5 AIOps integration

- **Version:** 0.1.0
- **Stage:** S5
- **Status:** Verified
- **Constitution:** [../constitution.md](../../constitution.md)
- **Product spec:** [../product-spec.md](../../product-spec.md)
- **Predecessor:** [S4 spec](../s4-multi-cluster/spec.md) — Verified

## 1. Stage goal

Make `luban-ci-mcp` a **first-class upstream of the Luban AIOps platform** and
**externalize run-time policy** to it. Product spec §10 schedules this stage as
"S5 — AIOps integration: register behind the AIOps tool-gateway / mcp-broker;
delegate policy to `policy-center`", and §5 already defines the agent path as
"service identity … via the AIOps identity-broker … through the AIOps
tool-gateway / mcp-broker, subject to the AIOps policy layer."

Today the AIOps path is **described but not integrated**, and the policy seam is
**deliberately under-implemented**:

- The server is a standalone MCP endpoint; nothing registers it as an upstream of
  the AIOps tool-gateway / mcp-broker, and there is no discovery surface for an
  aggregator to consume.
- Run-time authorization is decided by the server-local
  [`local-config`](../../../../src/luban_ci_mcp/policies.py) provider (S3.5);
  the AIOps `policy-center` is not consulted. [`policy-provider.md`](../../../reference/policy-provider.md)
  recorded this as the deliberate seam: "a later provider (the AIOps
  `policy-center`, S5) can drop in."
- The `require_approval` outcome is realized only as a **denial-with-reason**
  ([`require_approval`](../../../reference/policy-provider.md)); there is no
  approver or queue — the [S3.5 spec](../s3.5-governed-prod/spec.md) defers
  "a real approver/queue" to S5.

S5 closes these gaps with **four concerns**:

1. **Registration behind the gateway/broker** — the server advertises a
   machine-readable descriptor and is consumed as a standard MCP upstream, with
   no bespoke protocol and no ungoverned bypass (Art. I).
2. **Policy delegation to `policy-center`** — a `policy-center`-backed
   `PolicyDecisionProvider` becomes selectable server-side, preserving the seam
   and the fail-closed posture (Art. X).
3. **A real approval path** — `require_approval` becomes an asynchronous,
   policy-center-mediated approval instead of a denial (Art. IV, Art. VIII).
4. **Per-agent identity through the AIOps identity-broker** — distinct,
   auditable, revocable agent principals with `on_behalf_of` preserved (Art. V).

All of it flows through the **same** `Runtime.call()` pipeline and the same tool
catalog (Art. I); the AIOps platform stays a **consumer**, never the owner
(product spec §4, §5).

## 2. In scope

- **Broker registration & discovery**: a machine-readable **registration
  descriptor** (transport URL/path, auth scheme, catalog version/digest, health
  paths) that lets the AIOps tool-gateway / mcp-broker register the server
  declaratively — no per-integration code on the server.
- **Standard-MCP exposure**: the server is consumed as a normal MCP upstream over
  its existing Streamable HTTP transport; the integration introduces **no**
  bespoke protocol and **no** server-embedded broker client.
- **Policy delegation**: a `policy-center`-backed [`PolicyDecisionProvider`](../../../../src/luban_ci_mcp/policies.py)
  selected server-side by configuration, replacing `local-config` where the AIOps
  policy layer is authoritative — with the same `allow | deny | require_approval`
  contract and audit provenance (`decision.provider = policy-center`).
- **Fail-closed delegation**: a policy-center error/timeout/unreachable MUST NOT
  yield `allow`; the default is a denial-with-reason, with an explicit, bounded,
  opt-in degrade to `local-config` only if a deployment configures it.
- **A real approval path**: `require_approval` returns a distinct **`Approval`
  handle** (`pending | approved | denied | expired`) mediated by `policy-center`;
  the backing `Operation` is created only once approved, so no workflow is
  submitted before a grant and Article IV's `Operation` lifecycle is unchanged.
- **Per-agent identity**: agent principals (`kind: agent`, `agent.agent_id`)
  resolved by the AIOps identity-broker; `on_behalf_of` preserved on the workflow
  labels and the audit trail; per-principal rate limiting and revocability kept.
- **Governance invariants**: one governed surface for human and agent callers,
  reached directly or via the broker; no ungoverned bypass; platform RBAC stays
  the source of truth (Art. I, Art. II, Art. V).
- **Contracts & configuration**: the registration descriptor and the `Approval`
  handle are versioned JSON Schemas under `shared/contracts/schemas/`;
  policy-center endpoint/auth, provider selection, approval timeout and descriptor
  fields are `LUBAN_CI_MCP_*`-driven with safe defaults.
- **Observability & audit**: every invocation still emits one audit event and a
  span; the policy decision, the approval grant/denial/expiry, and any fail-closed
  degradation carry a machine-readable reason (Art. IX).
- **Documentation**: broker registration, the policy-center delegation contract,
  and the approval flow.
- **Live acceptance**: a broker-fronted, policy-center-mediated call proven end
  to end (including the approval path and a fail-closed outage), against the
  `orbstack` context plus the AIOps platform's test/`snd` endpoints.

## 3. Out of scope

- **Implementing the AIOps platform** — the tool-gateway / mcp-broker, the
  `policy-center`, and the identity-broker are owned by `luban-aiops`; S5
  *considers them as dependencies and integrates* (product spec §4 — "AIOps …
  is one consumer, not the owner").
- **Moving authorization off the platform** — `policy-center` is a coarse,
  fail-fast guard; Kubernetes / Argo RBAC remains the source of truth (Art. II).
- **An approval UI** — where an approver *acts* is owned by AIOps; S5 defines the
  server-side request/hold/resume contract only.
- **Cross-product orchestration / agent planning** — S5 exposes one governed
  surface; it does not sequence multi-product workflows.
- **New capabilities** — S5 adds no tool; it changes *who fronts the surface* and
  *where the policy decision comes from*.
- **Retiring `local-config`** — it remains the default provider for local/dev and
  the (opt-in) fallback; `policy-center` is additive.

## 4. Requirements

### 4.1 Registration behind the gateway / broker

- **FR-S5-010** The server MUST be consumable as a **standard MCP upstream** by
  the AIOps tool-gateway / mcp-broker over its existing Streamable HTTP transport
  — no bespoke protocol and no server-embedded broker client (Art. I, Art. VII).
- **FR-S5-011** The server MUST expose a machine-readable **registration
  descriptor** (transport URL/path, auth scheme, catalog version/digest, health
  paths) so the broker can register it declaratively, without per-integration
  code (Art. VII).
- **FR-S5-012** The published **tool catalog** (versioned) MUST remain the single
  source of truth the broker/policy layer aggregates — including `risk_tier`,
  `requires_approval` and `required_scope` metadata (Art. VII). The integration
  MUST NOT fork or hand-maintain a second tool list.
- **FR-S5-013** Reaching the server **directly** (bypassing the broker) MUST NOT
  confer any capability the broker path does not, and MUST be equally governed —
  there is no ungoverned bypass (Art. I).
- **FR-S5-014** The identity/grants the server acts on MUST be the ones it
  resolves from the presented caller identity; broker-supplied context MUST NOT
  be trusted in place of platform RBAC (Art. II).

### 4.2 Policy delegation to `policy-center`

- **FR-S5-020** A `policy-center`-backed [`PolicyDecisionProvider`](../../../../src/luban_ci_mcp/policies.py)
  MUST be added and selectable **server-side** by configuration (mirroring the
  backend/provider selection); no handler branches on the provider
  (Art. X, FR-S3.5-030/032).
- **FR-S5-021** The decision contract MUST be unchanged — `outcome`
  (`allow | deny | require_approval`), `provider`, `reason` and the provenance
  `matched_rule` — and the provider name `policy-center` MUST be carried onto the
  audit event's `decision.provider` (FR-S3.5-031/070).
- **FR-S5-022** Delegation MUST be **fail-closed**: a policy-center error, timeout
  or unreachability MUST NOT produce `allow`. The default is a denial-with-reason
  (audited). An explicit, bounded **degrade to `local-config`** MAY be enabled by
  configuration; without that opt-in there is no fallback to allow (Art. II, X).
- **FR-S5-023** `policy-center` is a **coarse guard only**; Kubernetes / Argo RBAC
  remains the source of truth for authorization. A policy `allow` that platform
  RBAC rejects MUST surface as `rbac_denied` and MUST NOT be retried or widened
  (Art. II).
- **FR-S5-024** The decision MUST be requested **exactly once** per invocation,
  from the single `Runtime.call()` pipeline, preserving the existing
  policy → authorize → submit order and the existing audit semantics (Art. I, IX).

### 4.3 Approval path (the S3.5 deferral)

- **FR-S5-030** A `require_approval` decision MUST become a real **asynchronous
  approval** mediated by `policy-center`, not the S3.5 denial-with-reason
  (Art. IV, Art. X).
- **FR-S5-031** A `require_approval` decision MUST NOT submit any workflow before
  a grant. On grant the (idempotent, deduplicated) submission proceeds; on denial
  or expiry the call is denied and audited. It is never a silent no-op
  (Art. VIII).
- **FR-S5-032** The pending approval MUST be modeled as a **distinct, versioned
  `Approval` handle** with lifecycle `pending | approved | denied | expired` and a
  machine-readable reason; the caller can poll it. The backing `Operation` is
  created only once approved, so the Article IV `Operation` lifecycle
  (`submitted | running | succeeded | failed | partial | cancelled`) is unchanged.
- **FR-S5-033** Which tools/tiers/tenancies require approval MUST remain a
  **policy-center decision**, never hardcoded per tool (Art. X, FR-S3.5-031/034).
- **FR-S5-034** The approval outcome and its provenance (approver principal,
  policy-center decision) MUST be recorded on the audit trail and attributed to
  the requesting principal (`agent` + `on_behalf_of` where applicable)
  (Art. IX).

### 4.4 Agent identity & attribution

- **FR-S5-040** Agent callers MUST arrive with a **distinct per-agent principal**
  (`kind: agent`, `agent.agent_id`) resolved via the AIOps identity-broker
  (`client_credentials` / `workload_identity`); no shared broad agent credential
  (Art. V).
- **FR-S5-041** When an agent acts for a human, `on_behalf_of` MUST be carried
  and preserved onto the workflow labels (`luban.io/requested-by`,
  `luban.io/on-behalf-of`) and the audit event (product spec §8).
- **FR-S5-042** Per-principal rate limiting and independent revocation MUST hold
  for agent principals exactly as for humans (FR-S3.5).

### 4.5 Governance invariants

- **FR-S5-050** One governed surface (Art. I): the same catalog, semantics, risk
  tiers and governance apply to human and agent callers, reached directly or via
  the broker.
- **FR-S5-051** Least privilege is unchanged (Art. V): the server's ServiceAccount
  and per-cluster identities are untouched; the integration adds no broad
  credential, and the stdio bridge gains none.

### 4.6 Contracts & configuration

- **FR-S5-060** New contracts — the **registration descriptor** and the
  **`Approval`** handle — MUST be versioned JSON Schemas under
  [`shared/contracts/schemas/`](../../../../shared/contracts/schemas/) and
  contract-tested. The tool catalog, identity context and audit event are reused
  (the audit `decision.provider` already admits `policy-center`) (Art. VII).
- **FR-S5-061** New settings (provider selection, policy-center endpoint/auth,
  approval timeout, descriptor fields) MUST be environment-driven under
  `LUBAN_CI_MCP_*` with safe defaults; no endpoint or credential is hardcoded
  (FR-S0-020).

### 4.7 Transports

- **FR-S5-070** Governance MUST be identical over the stdio bridge and Streamable
  HTTP; the bridge holds **no** policy-center credential and resolves no policy —
  it forwards the caller's token to the remote server (Art. I, Art. V).

### 4.8 Observability & audit

- **FR-S5-080** Every invocation MUST still emit exactly one audit event and an
  OpenTelemetry span; a policy-center decision, an approval
  grant/denial/expiry, and any fail-closed degradation MUST carry a
  machine-readable reason (Art. IX).

### 4.9 Documentation

- **FR-S5-090** Document broker registration (descriptor + steps), the
  policy-center delegation contract (endpoint, decision mapping, fail-closed
  behavior), and the approval flow.

## 5. Acceptance criteria

- **AC-S5-001** The server is registered behind the tool-gateway / mcp-broker
  from its descriptor; an AIOps agent reaches a tool **through the broker** with
  the catalog intact.
- **AC-S5-002** A run-time decision is made by `policy-center` and the audit event
  carries `decision.provider = policy-center` (with `matched_rule` provenance).
- **AC-S5-003** A policy-center outage/timeout **fails closed** — no `allow`, a
  denial-with-reason is audited, and **nothing is submitted**; the opt-in
  `local-config` degrade, when enabled, is the only exception.
- **AC-S5-004** A `require_approval` call creates an `Approval` handle and submits
  **nothing**; on grant the `Operation` is submitted (idempotently under a repeat
  key); on denial/expiry it is denied and audited — never a silent no-op.
- **AC-S5-005** An agent is a **distinct** principal (audited, rate-limited,
  revocable) and `on_behalf_of` is preserved on both the workflow and the audit.
- **AC-S5-006** Reaching the server **directly** (bypassing the broker) confers no
  additional capability and is equally governed.
- **AC-S5-007** Platform RBAC stays the source of truth: a policy `allow` that
  platform RBAC rejects surfaces as `rbac_denied`.
- **AC-S5-008** Both transports return identical results for the same call and
  caller; the bridge holds no policy-center credential.
- **AC-S5-009** The registration descriptor and `Approval` contract are versioned
  and contract-tested; the Article IV `Operation` lifecycle is unchanged.

## 6. Constitution compliance

| Article | How S5 honors it | Requirements |
|---|---|---|
| I — One governed surface | The same catalog/semantics/governance for human and agent callers, direct or via the broker; no ungoverned bypass | FR-S5-010/013/050, AC-S5-006 |
| II — Platform is authz source of truth | `policy-center` is a coarse fail-fast guard; platform RBAC decides; a policy `allow` RBAC rejects surfaces as `rbac_denied` | FR-S5-014/022/023, AC-S5-007 |
| III — Trigger and observe only | No new capability or orchestration; the integration only fronts/authorizes the existing surface | §3 |
| IV — Async by nature | Approval is a distinct `Approval` handle; the `Operation` lifecycle is unchanged and created on grant | FR-S5-030/032, AC-S5-004/009 |
| V — Least privilege | Per-agent identities via the identity-broker; no shared broad credential; the bridge holds none | FR-S5-040/051/070, AC-S5-005 |
| VI — Multi-cluster ready | The delegated decision composes with the resolved cluster; no cross-cluster credential is introduced | FR-S5-023/051 |
| VII — Versioned contracts | The descriptor and `Approval` are versioned JSON Schemas; the catalog stays the single source of truth | FR-S5-011/012/060, AC-S5-001/009 |
| VIII — Safe by default | No pre-approval submit; no silent no-op; fail-closed delegation; serverside-resolved targets unchanged | FR-S5-022/031, AC-S5-003/004 |
| IX — Auditable | One audit event + span per invocation; decisions, approvals and degradations carry a reason and provenance | FR-S5-024/034/080, AC-S5-002/005 |
| X — Risk-tiered, policy-driven | Approval/policy flow through the pluggable `PolicyDecisionProvider`; `policy-center` is a provider, never hardcoded | FR-S5-020/021/033, AC-S5-002 |

## 7. Assumptions & dependencies

- **AIOps platform (external, `luban-aiops`).** S5 depends on three AIOps
  services that are **not** in this repository:
  - a **tool-gateway / mcp-broker** able to register a standard MCP upstream
    (Streamable HTTP) from a descriptor, and to front it for agents;
  - a **`policy-center`** exposing a run-time **decision API** that returns
    `allow | deny | require_approval` (with provenance) for a
    (principal, tool, target) request, plus an **approval mechanism**;
  - an **identity-broker** issuing distinct per-agent principals
    (`client_credentials` / `workload_identity`) and an `on_behalf_of` claim.
- A reachable Luban CI cluster (the `orbstack` context) holds the server's own
  namespace and the `luban-config` ConfigMap; the AIOps test/`snd` endpoints are
  reachable from the server over the cluster network with a service credential.
- An OIDC/identity provider (Keycloak) whose tokens carry the grants the server
  normalizes into `IdentityContext` (product spec §8).
- The S3.5 `PolicyDecisionProvider` seam, the `require_approval` outcome, and the
  `local-config` provider exist and are unchanged in shape.
- **Client-side M2/M3 landed contract-first (handoff).** The `policy-center`
  `PolicyDecisionProvider` and the self-contained `Approval` handle/provider ship
  **ahead of** the AIOps service, selected server-side by configuration and
  contract-tested against the new schemas. The AIOps-side counterpart is authored
  as **`luban-aiops` SPEC-089** (*Policy Center — Decision & Approval APIs*), so
  the `policy-center` service is built to the exact same contract. Live
  acceptance (M7) is gated on that service existing.
- **Live-acceptance gates confirmed with the SPEC-089 owner (joint).** Two
  conditions must hold before M7 acceptance, recorded on the AIOps side in
  SPEC-089 **R-5**:
  - **Roles-claim mapping.** The client reads roles from the `luban_roles` claim
    (the S3.5 `luban_*` convention) and now **falls back to the standard `roles`
    claim** the AIOps identity-broker emits, so `policy-center`'s canonical roles
    (`platform-admin | approver | operator | developer`) reach the decision
    request and its `roles_any` gating is satisfiable; unmapped, roles arrive
    empty and every `luban-ci:*` call denies.
  - **Cluster network.** The server (orbstack) and the platform (dev-k8s) must
    share a cluster network; SPEC-089's `policy-center` ships
    `POLICY_CENTER_ENABLED` default-off until this acceptance.

## 8. Resolved decisions

1. **Registration is descriptor-driven and standard-MCP.** The server advertises a
   descriptor and is consumed as a normal MCP upstream; no bespoke protocol and no
   embedded broker client (FR-S5-010/011).
2. **Policy delegation preserves the seam.** `policy-center` is an additional
   `PolicyDecisionProvider`, selected server-side; no handler changes (FR-S5-020).
3. **Delegation is fail-closed.** A policy-center failure denies by default; a
   degrade to `local-config` is opt-in and bounded — never a silent allow
   (FR-S5-022).
4. **Approval is a distinct handle, not an operation phase.** Modeling it as an
   `Approval` (`pending | approved | denied | expired`) keeps the Article IV
   `Operation` lifecycle unchanged and makes "nothing submitted before a grant"
   structural (FR-S5-030/032).
5. **`policy-center` is a coarse guard.** Platform RBAC remains the source of
   truth; the integration never moves enforcement off the platform (FR-S5-023).
6. **Delegation protocol is synchronous.** The decision is a single request/response
   call to `policy-center` with a bounded timeout, health-checked at startup
   (FR-S5-022/024, §11 Q1).
7. **Degrade-to-`local-config` is opt-in.** With no opt-in there is no fallback at
   all; when enabled it is bounded and audited each time it fires (FR-S5-022,
   §11 Q2).
8. **Approval UX is owned by AIOps.** S5 defines only the server-side
   request/hold/resume contract, not where an approver acts (§11 Q3).
9. **The descriptor is its own versioned contract.** The registration descriptor
   is a dedicated schema under `shared/contracts/schemas/`, derived from the
   catalog + configuration — not a field of the tool catalog (§11 Q4).
10. **Approval applies to writes.** `require_approval` on `read_only` tools is not
    expected; whether it ever may is a `policy-center` decision, not a server
    rule (FR-S5-033, §11 Q5).
11. **Pending calls are idempotent.** A repeated call that is already pending
    returns the **same `Approval`**, tied to the S3.5 idempotency key
    (FR-S5-031, §11 Q6).

## 9. Relationship to the product spec & stage numbering

This stage delivers product spec §10's **S5 — AIOps integration ("Register behind
the AIOps tool-gateway / mcp-broker; delegate policy to `policy-center`.")**. It
closes the deferrals left by earlier stages: the S3.5 approval deferral
("a real approver/queue lands with the AIOps `policy-center` integration (S5)")
and its "externalizing policy to the AIOps `policy-center`" item, and the S4
out-of-scope "Externalizing policy to `policy-center` — S5" item. It also resolves
product-spec §13 open question 2 (the v1 approval mechanism shape and its mapping
to `policy-center`).

## 10. Constitution impact

**None required, given decision 4.** The stage is deliberately shaped to avoid an
Article IV amendment: approval is a **separate `Approval` handle**, so the
`Operation` lifecycle (`submitted | running | succeeded | failed | partial |
cancelled`) is unchanged. Articles I, II, V, VII, VIII, IX and X already cover the
stage's obligations (one surface; platform source of truth; least privilege;
versioned contracts; fail-closed defaults; audit; pluggable policy).

> The alternative — modeling approval as an `Operation` phase (e.g.
> `pending_approval`) — was considered and **rejected** at review (§8 decision 4):
> it would force an Article IV amendment (version bump + migration note) for no
> benefit. The stage as specified uses the distinct-handle design and needs no
> amendment.

## 11. Open questions (resolved at review)

1. **`policy-center` protocol — synchronous request/response.** A single decision
   call with a bounded timeout, health-checked at startup (FR-S5-022/024); a
   streaming/subscribe model is deferred.
2. **Degrade-to-`local-config` — opt-in, deny-by-default.** No fallback unless a
   deployment explicitly enables it, and every fire is audited (FR-S5-022).
3. **Approval UX — owned by AIOps.** Where an approver acts (`policy-center` UI vs.
   broker) is not a server concern; S5 ships only the request/hold/resume
   contract (FR-S5-030/032).
4. **Descriptor home — its own versioned contract.** The registration descriptor
   is a dedicated schema under `shared/contracts/schemas/`, derived from the
   catalog + configuration, not folded into the tool catalog (FR-S5-011/060).
5. **Approval on read tools — not expected; policy-driven.** `require_approval`
   targets writes; whether it may ever apply to `read_only` stays a `policy-center`
   decision, never a server rule (FR-S5-033).
6. **Idempotency across approval — the same pending `Approval`.** A repeated call
   that is already pending returns the existing `Approval`, tied to the S3.5
   idempotency key — never a second pending request (FR-S5-031).
