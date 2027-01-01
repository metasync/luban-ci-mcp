# Plan — S5 AIOps integration

- **Version:** 0.1.0
- **Stage:** S5
- **Spec:** [spec.md](spec.md)
- **Status:** Verified

## 1. Approach

S0–S4 built a governed MCP surface that a **human** reaches directly. S5 makes
that same surface reachable by the **AIOps platform** and moves the **run-time
policy decision** off the server and into the platform's `policy-center`, closing
the seams earlier stages deliberately left open:

- the S3.5 provider is `local-config`; [`policy-provider.md`](../../../reference/policy-provider.md)
  records that a later provider "can drop in" — S5 adds it;
- `require_approval` is realized only as a denial-with-reason; the S3.5 spec
  defers "a real approver/queue" to S5.

S5 adds **no new capability and no new governance path**. It changes *who fronts
the surface* (the AIOps tool-gateway / mcp-broker) and *where the decision comes
from* (`policy-center`), behind the **same** `Runtime.call()` pipeline and the
**same** tool catalog (Art. I). The AIOps platform stays a **consumer**, never
the owner (product spec §4/§5).

The work splits into four concerns:

1. **Register.** Publish a machine-readable **registration descriptor** and be
   consumed as a standard MCP upstream — no bespoke protocol, no bypass.
2. **Delegate.** Add a `policy-center`-backed `PolicyDecisionProvider`, selected
   server-side, **fail-closed**, preserving the decision contract and audit
   provenance.
3. **Approve.** Turn `require_approval` into a real, asynchronous **`Approval`**
   handle mediated by `policy-center` — nothing submitted before a grant.
4. **Attribute.** Resolve **distinct per-agent principals** via the AIOps
   identity-broker and preserve `on_behalf_of`.

## 2. Technology choices

| Concern | Choice | Rationale |
|---|---|---|
| Language / build | Python 3.12, `uv`, `hatchling` | Continuity with S0–S4. |
| Exposure | The existing **Streamable HTTP** transport + `/healthz`/`/readyz` | The broker registers a standard MCP upstream; no new server protocol (FR-S5-010). |
| Discovery | A **registration descriptor** (its own versioned contract) | Declarative registration from a schema, not per-integration code (FR-S5-011, §11 Q4). |
| Policy provider | A new `policy-center` `PolicyDecisionProvider` beside `local-config` | The S3.5 seam is unchanged; selected server-side (FR-S5-020, Art. X). |
| Delegation I/O | Synchronous decision call, bounded timeout, startup health-check | Simple, fail-closed; streaming deferred (FR-S5-022, §11 Q1). |
| Fallback | Off by default; opt-in, bounded degrade to `local-config`, audited | Fail-closed by default (FR-S5-022, §11 Q2). |
| Approval model | A distinct **`Approval`** handle (`pending\|approved\|denied\|expired`) | Keeps the Article IV `Operation` lifecycle unchanged (FR-S5-032, §8 decision 4). |
| Agent identity | Per-agent principal via the AIOps identity-broker; `on_behalf_of` carried | Art. V; auditable, revocable per agent (FR-S5-040/041). |
| Observability | The existing span + audit pipeline | Art. IX without a new path (FR-S5-080). |
| Testing | Unit tests against a fake `policy-center` + a live acceptance | Deterministic CI; one real broker + policy-center proof. |

## 3. Design

### 3.1 Broker registration & standard-MCP exposure

```text
AIOps tool-gateway / mcp-broker
        │  reads the descriptor, registers the upstream, fronts it for agents
        ▼
luban-ci-mcp  (Streamable HTTP MCP + /healthz + /readyz + versioned catalog)
```

The server emits a **registration descriptor** — transport URL/path, auth scheme,
catalog version/digest, health paths — as its own versioned contract
(FR-S5-011/060). The broker consumes it declaratively; the server embeds **no**
broker client and speaks **no** bespoke protocol (FR-S5-010). Reaching the server
directly is equally governed and grants **no** extra capability (FR-S5-013,
AC-S5-006).

### 3.2 Policy delegation to `policy-center`

```text
Runtime.call()  ─▶  PolicyDecisionProvider.decide(identity, tool, target)
                       ├─ local-config     (S3.5 default; dev + opt-in fallback)
                       └─ policy-center    (S5: single request/response, bounded timeout)
                            │  allow | deny | require_approval  (+ provenance)
                            ▼
                       PolicyDecision  →  audit decision.provider / matched_rule
```

A `policy-center` `PolicyDecisionProvider` is added beside `local-config` and
selected **server-side** by configuration; the decision contract and the pipeline
call site are unchanged (FR-S5-020/021/024, Art. X). It is **fail-closed**: an
error/timeout/unreachable yields a denial-with-reason, **never** `allow`; the
opt-in `local-config` degrade is bounded and audited (FR-S5-022, AC-S5-003). It
stays a **coarse guard** — platform RBAC decides, and a policy `allow` that RBAC
rejects surfaces as `rbac_denied` (FR-S5-023, Art. II).

### 3.3 Approval path (the S3.5 deferral)

```text
require_approval  ─▶  Approval(pending)  ── policy-center mediates ──▶
                          ├─ granted  →  submit the (idempotent) Operation
                          ├─ denied   →  audited denial; nothing submitted
                          └─ expired  →  audited denial; nothing submitted
```

A `require_approval` decision returns a distinct, versioned **`Approval`** handle
and submits **nothing** (FR-S5-030/031). On grant the backing `Operation` is
created and the (idempotent, deduplicated) submission proceeds; on denial or
expiry the call is denied and audited — never a silent no-op (FR-S5-031,
AC-S5-004). Modeling approval as its own handle keeps the Article IV `Operation`
lifecycle intact (§8 decision 4). Which tools/tiers/tenancies require approval
stays a `policy-center` decision (FR-S5-033); the approval outcome and its
provenance are recorded on the audit trail (FR-S5-034). A repeated call that is
already pending returns the **same** `Approval` (§8 decision 11).

### 3.4 Agent identity & attribution

Agents arrive with a **distinct per-agent principal** (`kind: agent`,
`agent.agent_id`) resolved via the AIOps identity-broker
(`client_credentials`/`workload_identity`); there is no shared broad agent
credential (FR-S5-040, Art. V). The broker fronts an agent with a **delegated**
token (RFC 8693): the acting agent/service is the `act.sub` and the human is the
`sub`, so the server reads `act.sub` → `agent:<name>` and the `sub` → the human it
acts for; an explicit `luban_on_behalf_of` claim wins when present. When an agent
acts for a human, `on_behalf_of` is carried onto the workflow labels
(`luban.io/requested-by`, `luban.io/on-behalf-of`) and the audit event
(FR-S5-041). Per-principal rate limiting and independent revocation are inherited
unchanged from S3.5 (FR-S5-042).

### 3.5 Governance inheritance

The integration lives in the **descriptor emission**, the **provider selection**,
and the **approval handle** — not in handlers. Audit/span correlation,
idempotency, plan/apply parity, risk tiers and the coarse `authorize()` checks are
inherited from S2–S4, so FR-S5-050/051/070/080 and AC-S5-006/008 follow from the
descriptor plus the new provider and `Approval` contract (Art. I).

## 4. Testing strategy

- **Descriptor test** — the descriptor validates against its schema and is
  derivable from the catalog + configuration; no bespoke protocol is introduced.
- **Provider tests** — a fake `policy-center` drives `allow`/`deny`/
  `require_approval`; the decision contract and `decision.provider=policy-center`
  provenance hold; an error/timeout **fails closed** (no `allow`); the opt-in
  `local-config` degrade fires only when configured and is audited.
- **Approval tests** — a `require_approval` call returns an `Approval` and submits
  **nothing**; grant → the `Operation` is submitted and idempotent under a repeat
  key; denial/expiry → denied + audited; a repeated pending call returns the same
  `Approval`.
- **Identity tests** — an agent principal is distinct and audited; `on_behalf_of`
  is preserved on the workflow and the audit; agent rate limiting/revocation work.
- **No-bypass / parity test** — direct access confers no extra capability; both
  transports behave identically; the bridge holds no policy-center credential.
- **Contract test** — the registration descriptor and `Approval` schemas are
  versioned and validated (Art. VII); the `Operation` lifecycle is unchanged.
- **Live acceptance** — register behind a broker, drive a policy-center-mediated
  call end to end, exercise the approval path and a policy-center outage, against
  `orbstack` plus the AIOps test/`snd` endpoints.

## 5. Rollout

1. Define the **registration descriptor** and **`Approval`** contracts under
   `shared/contracts/schemas/`; add contract tests (Art. VII).
2. Implement the `policy-center` `PolicyDecisionProvider` (sync call, bounded
   timeout, startup health-check, fail-closed) and make it server-side selectable.
3. Add the opt-in, audited `local-config` degrade path (off by default).
4. Implement the `Approval` handle and the request/hold/resume flow; wire it into
   the single pipeline so nothing is submitted before a grant.
5. Resolve per-agent principals via the identity-broker; carry `on_behalf_of` onto
   labels + audit.
6. Emit the descriptor; expose the catalog for broker aggregation; verify no
   bypass and transport parity.
7. Add `LUBAN_CI_MCP_*` settings (provider, endpoint/auth, timeout, descriptor)
   with safe defaults.
8. Run the broker-fronted, policy-center-mediated live acceptance (incl. the
   approval path and a fail-closed outage) against `orbstack`.
9. Write the docs; flip S5 tasks and stage status (Proposed → In progress →
   Implemented → Verified) per the [status convention](../../../README.md#status-tracking).

> **Progress (Verified).** Steps 1–4 landed ahead of the AIOps service — the
> descriptor/`Approval` schemas + contract tests, the fail-closed
> `policy-center` `PolicyDecisionProvider`, the opt-in audited `local-config`
> degrade, and the `Approval` handle/request-hold-resume flow wired into the single
> pipeline (all selected server-side by configuration). Step 6's
> **descriptor emission** ships: the server publishes it at `/descriptor`, derived
> from the catalog + configuration, for the broker to register the server from as a
> standard MCP upstream (`catalog.digest` pins the served catalog). **Step 5 (agent
> identity)** resolves the broker's delegated `act` claim to a distinct
> `agent:<name>` principal with the human on `on_behalf_of`, carried onto the
> labels + audit (§3.4). Step 6's no-bypass/parity invariant (M5) is covered by
> tests: one governed surface (the catalog is the single tool source; a denial is
> enforced identically direct or proxied), the stdio bridge holds no credential and
> resolves no policy, and every invocation still emits exactly one audit event +
> span with a machine-readable reason. The **configuration seam (M6)** is closed:
> every S5 setting (provider, policy-center endpoint/auth/timeout, degrade,
> approval provider/endpoint/timeout) is environment-driven with safe, offline
> defaults and no hardcoded endpoint. The AIOps-side counterpart, **`luban-aiops`
> SPEC-089** (*Policy Center*), is built and deployed, and **step 8 — the fresh,
> independent M7 live acceptance** — has run green against it (2027-01-01):
> registration with the catalog intact, `policy-center`-made decisions, a
> fail-closed outage, the hold/grant/deny/expiry approval path, a distinct agent
> principal with `on_behalf_of`, direct-access parity (`401` token-less, no extra
> capability), `rbac_denied` as the RBAC source of truth, and identical results
> over both transports with a credential-free bridge. The **M8 docs** ship too — a
> broker-registration guide, the `policy-center` delegation contract (with the
> decision mapping) and an approval-flow reference, with the `README` status line
> and `CHANGELOG` reflecting S5.

## 6. Risks & mitigations

| Risk | Mitigation |
|---|---|
| The AIOps platform's endpoints/shape are owned elsewhere and may shift | S5 depends on a documented decision API + descriptor; the seam (`PolicyDecisionProvider`) and the descriptor contract isolate the server from platform internals (FR-S5-020, §7). |
| A `policy-center` outage silently allows a call | Delegation is fail-closed: no `allow` on error/timeout; the fallback is opt-in and audited (FR-S5-022, AC-S5-003). |
| A broker-supplied grant is trusted over platform RBAC | The server acts on the identity it resolves; platform RBAC stays the source of truth (FR-S5-014/023, Art. II, AC-S5-007). |
| Approval is modeled as an operation phase and drifts the constitution | Approval is a distinct handle; the `Operation` lifecycle is unchanged (§8 decision 4, AC-S5-009). |
| A workflow is submitted before approval | Hold is structural: the `Operation` is created only on grant (FR-S5-031, AC-S5-004). |
| Direct access becomes an ungoverned bypass | Direct and broker paths share one governed surface; no extra capability (FR-S5-013/050, AC-S5-006). |
| The bridge leaks a policy-center credential | The bridge holds none and forwards the caller token (FR-S5-070, AC-S5-008). |
