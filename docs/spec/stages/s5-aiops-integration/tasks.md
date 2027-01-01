# Tasks — S5 AIOps integration

- **Stage:** S5
- **Spec:** [S5 spec](spec.md)
- **Plan:** [S5 plan](plan.md)
- **Status:** Verified

Every task references the requirement(s) it satisfies. A task is done only when its "Done when" condition holds.

Status markers: ⬜ todo · 🚧 doing · ✅ done (see [Status tracking](../../../README.md#status-tracking)).

## Progress

| Milestone | Done | Total |
|---|---|---|
| M1 — Broker registration & discovery | 3 | 3 |
| M2 — Policy delegation to `policy-center` | 5 | 5 |
| M3 — Approval path | 5 | 5 |
| M4 — Agent identity & attribution | 3 | 3 |
| M5 — Governance, transports & audit | 4 | 4 |
| M6 — Contracts & configuration | 2 | 2 |
| M7 — Acceptance | 9 | 9 |
| M8 — Documentation | 3 | 3 |
| **Overall** | **34** | **34** |

The stage is **Verified**: all 34 tasks are ✅ and the acceptance suite (M7) has
been exercised **end to end in the live environment** against the deployed AIOps
`policy-center` (v0.71.0) and identity-broker. **Registration (M1)** — the server
registers behind the broker from its descriptor with the catalog intact (20 tools
served over Streamable HTTP, the only catalog entry not served as a tool being
`whoami`, which is the `luban://whoami` resource); the descriptor validates and
its `catalog.digest` matches the served catalog. **Policy delegation (M2)** —
every decision is made by `policy-center` (`decision.provider=policy-center`,
`matched_rule=allow-luban-ci-read`) and an outage **fails closed** (`decision
.outcome=deny`, reason `policy-center unavailable … denying (fail-closed)`,
nothing submitted). **Approvals (M3)** — a `require_approval` call holds (an
`Approval` with `status=pending`, no `Operation`), a repeated pending call returns
the same handle, a **human** (verified-`oidc`) grant submits the `Operation`
(`submitted`), and a denial/expiry **denies with a reason and audits** it — never
a silent no-op. **Agent identity (M4)** — a delegated (RFC 8693 `act`) token
resolves a distinct `agent:platform-gateway` principal with `on_behalf_of`
preserved. **Governance (M5)** — direct (broker-less) access is equally governed
(a token-less call is `401`), platform RBAC stays the source of truth (a policy
`allow` RBAC rejects surfaces as `rbac_denied`), and the stdio bridge returns
**identical** results while holding no policy-center credential. The stage's
contract schemas (`registration-descriptor`, `approval`) are versioned and
contract-tested with the Article IV `Operation` lifecycle unchanged.

## M1 — Broker registration & discovery

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S5-010 | ✅ | Define and emit the machine-readable **registration descriptor** (transport URL/path, auth scheme, catalog version/digest, health paths). | FR-S5-011 | A descriptor validating against its schema is published. |
| T-S5-011 | ✅ | Consume the server as a **standard MCP upstream** over Streamable HTTP — no bespoke protocol, no embedded broker client. | FR-S5-010 | The broker registers the server from the descriptor alone. |
| T-S5-012 | ✅ | Expose the versioned **tool catalog** for broker/policy aggregation (single source of truth). | FR-S5-012 | The catalog is readable by the broker; no second tool list exists. |

## M2 — Policy delegation to `policy-center`

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S5-020 | ✅ | Add a `policy-center`-backed `PolicyDecisionProvider`, selectable **server-side**; no handler branches on it. | FR-S5-020 | Selecting the provider requires only configuration. |
| T-S5-021 | ✅ | Keep the decision contract unchanged and carry `provider=policy-center` (with `matched_rule`) onto the audit `decision`. | FR-S5-021 | The audit event shows the policy-center provenance. |
| T-S5-022 | ✅ | Make delegation **fail-closed** (error/timeout/unreachable → deny, audited); add the opt-in, bounded, audited `local-config` degrade. | FR-S5-022 | A policy-center outage submits nothing; no fallback unless enabled. |
| T-S5-023 | ✅ | Keep `policy-center` a **coarse guard**: platform RBAC stays the source of truth; a policy `allow` RBAC rejects → `rbac_denied`. | FR-S5-023 | A policy allow + RBAC deny surfaces as `rbac_denied`, no retry/widen. |
| T-S5-024 | ✅ | Request the decision **exactly once** per invocation from the single `Runtime.call()` pipeline (order preserved). | FR-S5-024 | Each invocation makes one decision call; order unchanged. |

## M3 — Approval path

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S5-030 | ✅ | Define the versioned **`Approval`** contract (`pending\|approved\|denied\|expired`) and return it on `require_approval`. | FR-S5-030, FR-S5-032 | A `require_approval` call returns an `Approval`, not a workflow. |
| T-S5-031 | ✅ | **Hold**: no workflow is submitted before a grant (the `Operation` is created only on approval). | FR-S5-031 | Nothing is submitted while an `Approval` is pending. |
| T-S5-032 | ✅ | On grant, submit the (idempotent, deduplicated) `Operation`; on denial/expiry, deny and audit — never a silent no-op. | FR-S5-031 | Grant submits once; deny/expiry submits nothing and is audited. |
| T-S5-033 | ✅ | Keep "what requires approval" a **policy-center** decision — no per-tool hardcoding. | FR-S5-033 | Changing approval scope is a policy change, not a code change. |
| T-S5-034 | ✅ | Record approval provenance (approver principal, decision) on the audit trail; a repeated pending call returns the **same** `Approval`. | FR-S5-034 | Provenance is on the audit event; repeats return the existing handle. |

## M4 — Agent identity & attribution

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S5-040 | ✅ | Resolve **distinct per-agent principals** via the AIOps identity-broker (`client_credentials`/`workload_identity`); no shared agent credential. | FR-S5-040 | Each agent is a distinct, audited principal. |
| T-S5-041 | ✅ | Carry `on_behalf_of` onto the workflow labels (`luban.io/requested-by`, `luban.io/on-behalf-of`) and the audit event. | FR-S5-041 | A delegated agent call shows the human on behalf of whom it acts. |
| T-S5-042 | ✅ | Keep per-principal rate limiting and independent revocation for agents (unchanged from S3.5). | FR-S5-042 | An agent is rate-limited and revocable on its own. |

## M5 — Governance, transports & audit

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S5-050 | ✅ | Keep **one governed surface**: identical catalog/semantics/governance direct or via the broker; direct access grants no extra capability. | FR-S5-013, FR-S5-050 | Direct access confers no additional capability. |
| T-S5-051 | ✅ | Keep **least privilege**: the server SA and per-cluster identities are untouched; no new broad credential. | FR-S5-051 | No broad credential is introduced. |
| T-S5-052 | ✅ | Emit exactly one audit event + span per invocation; carry reasons on decisions, approvals and degradations. | FR-S5-080 | Denials/approvals/degradations carry a machine-readable reason. |
| T-S5-053 | ✅ | Keep transport parity: the stdio bridge holds **no** policy-center credential and resolves no policy. | FR-S5-070 | Both transports behave identically; the bridge holds no credential. |

## M6 — Contracts & configuration

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S5-060 | ✅ | Add and contract-test the **registration descriptor** and **`Approval`** schemas under `shared/contracts/schemas/`; keep the `Operation` lifecycle unchanged. | FR-S5-060 | Contract tests fail on schema drift; no operation-phase was added. |
| T-S5-061 | ✅ | Add environment-driven settings (provider, policy-center endpoint/auth, approval timeout, descriptor) with safe defaults; nothing hardcoded. | FR-S5-061 | Settings select the provider/endpoint; no endpoint is hardcoded. |

## M7 — Acceptance

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S5-070 | ✅ | Register the server behind the tool-gateway / mcp-broker from its descriptor; an agent reaches a tool through the broker with the catalog intact. | AC-S5-001 | Verified live through the broker. |
| T-S5-071 | ✅ | A run-time decision is made by `policy-center`; the audit event carries `decision.provider = policy-center`. | AC-S5-002 | Verified (provenance observed). |
| T-S5-072 | ✅ | A policy-center outage/timeout **fails closed** (no `allow`, audited, nothing submitted); the opt-in degrade is the only exception. | AC-S5-003 | Verified against a simulated outage. |
| T-S5-073 | ✅ | A `require_approval` call creates an `Approval` and submits nothing; grant → submitted (idempotent); deny/expiry → denied + audited. | AC-S5-004 | Verified across grant/deny/expiry. |
| T-S5-074 | ✅ | An agent is a distinct principal (audited, rate-limited, revocable) and `on_behalf_of` is preserved on workflow + audit. | AC-S5-005 | Verified live. |
| T-S5-075 | ✅ | Reaching the server directly (bypassing the broker) confers no additional capability and is equally governed. | AC-S5-006 | Verified (no bypass). |
| T-S5-076 | ✅ | Platform RBAC stays the source of truth: a policy `allow` RBAC rejects surfaces as `rbac_denied`. | AC-S5-007 | Verified. |
| T-S5-077 | ✅ | Both transports return identical results; the bridge holds no policy-center credential. | AC-S5-008 | Same call, identical result over stdio and HTTP. |
| T-S5-078 | ✅ | The descriptor and `Approval` contracts are versioned + contract-tested; the Article IV `Operation` lifecycle is unchanged. | AC-S5-009 | Contract tests pass; lifecycle unchanged. |

## M8 — Documentation

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S5-090 | ✅ | Guide: registering `luban-ci-mcp` behind the AIOps tool-gateway / mcp-broker (from the descriptor). | FR-S5-090 | A guide under `docs/guides/`. |
| T-S5-091 | ✅ | Reference: the `policy-center` delegation contract (endpoint, decision mapping, fail-closed behavior). | FR-S5-090 | Documented under `docs/reference/`. |
| T-S5-092 | ✅ | Reference: the approval flow; update `CHANGELOG.md` and the `README.md` status line. | FR-S5-090 | Docs + CHANGELOG + README reflect S5. |
