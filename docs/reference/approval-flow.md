# Approval flow reference

The S5 approval surface. A `require_approval` policy decision no longer denies —
it **holds** the invocation behind a distinct, versioned **`Approval`** handle
and submits **nothing** until the approval is granted (FR-S5-030/031). The handle
is managed by an `ApprovalProvider` — the self-contained **`in-memory`** provider
(the default) or the AIOps **`policy-center`** approval API (SPEC-089) — selected
**server-side** by configuration. The authoritative sources are
[`src/luban_ci_mcp/approvals.py`](../../src/luban_ci_mcp/approvals.py) and
[`approval.schema.json`](../../shared/contracts/schemas/approval.schema.json).

The handle is deliberately **not** an `Operation` phase, so the Article IV
`Operation` lifecycle is unchanged: the backing `Operation` is created only once
the approval is granted (FR-S5-032).

## The handle

An `Approval` carries (schema `additionalProperties: false`):

| Field | Meaning |
|---|---|
| `approval_id` | Stable identifier. A repeat of the same invocation returns the **same** id. |
| `status` | `pending` \| `approved` \| `denied` \| `expired`. Only `approved` proceeds. |
| `tool` | The catalog tool whose invocation is held. |
| `target` | The resolved `{ project?, environment?, cluster? }`, if any. |
| `idempotency_key` | The invocation's key the handle is tied to (repeat dedupe). |
| `requested_by` | The requesting principal (agent id or subject) the approval is attributed to (FR-S5-034). |
| `on_behalf_of` | The human a delegated agent acts for, when applicable (FR-S5-041). |
| `reason` | Machine-readable reason: the policy reason while pending; the deciding reason once decided (FR-S5-032/080). |
| `approver` | The principal that decided, once decided (FR-S5-034). |
| `policy_matched_rule` | The policy-center rule that required the approval (decision provenance). |
| `created_at` / `expires_at` / `decided_at` | Lifecycle timestamps. `expires_at` bounds how long a pending approval stays grantable. |

## Lifecycle

```text
require_approval  →  Approval(pending)        # held; NOTHING submitted
        pending   →  approved   → submit the (idempotent) Operation
        pending   →  denied     → deny + audit; nothing submitted
        pending   →  expired    → deny + audit; nothing submitted (TTL elapsed)
pending + repeat call       →  the SAME Approval (deduped by idempotency_key)
```

- **Hold.** No workflow is submitted before a grant — the `Operation` is created
  only on approval (FR-S5-031, AC-S5-004).
- **Grant.** On approval the (idempotent, deduplicated) submission proceeds; a
  repeat key does not submit twice (FR-S5-032).
- **Deny / expiry.** The call is denied and **audited** with a reason — never a
  silent no-op (FR-S5-032).
- **Scope is a policy decision.** *What* requires approval is decided by
  `policy-center`; there is no per-tool hardcoding, so changing approval scope is
  a policy change, not a code change (FR-S5-033).
- **Provenance.** The approver principal and the decision are recorded on the
  handle and the audit trail (FR-S5-034).

## Providers

| Provider (`approval_provider`) | When | Behavior |
|---|---|---|
| `in-memory` (default) | Self-contained deployments and tests. | Deterministic, in-process. Dedupes by `idempotency_key`; a pending approval expires once its TTL elapses; `decide` records the approver and outcome. |
| `policy-center` | The AIOps `policy-center` (SPEC-089) is live. | The handle is created and looked up through the policy-center approval API. Any transport failure or malformed response is normalized to a denial (fail-closed — nothing submitted). |

## Configuration

All settings are environment-driven under `LUBAN_CI_MCP_*` (see
[`src/luban_ci_mcp/config.py`](../../src/luban_ci_mcp/config.py)). Selecting
`policy-center` without an endpoint **fails fast** at startup rather than falling
back to a built-in URL (FR-S5-061).

| Setting (env var) | Default | Meaning |
|---|---|---|
| `approval_provider` | `in-memory` | Which `ApprovalProvider` holds a `require_approval` call: `in-memory` or `policy-center`. |
| `approval_endpoint` | — | Base URL of the policy-center approval API; **required** when `approval_provider: policy-center`. |
| `approval_timeout_seconds` | `3600.0` | How long a pending approval stays grantable before it expires. |

## The `policy-center` approval API

When `approval_provider: policy-center`, the provider calls the AIOps API
(server-to-server, with the service credential — never caller-supplied):

| Call | Purpose |
|---|---|
| `POST {approval_endpoint}/approvals` | Create (or dedupe) the handle for a held invocation; the body carries `tool`, `requested_by`, `idempotency_key`, and the optional `target`/`on_behalf_of`/`reason`/`policy_matched_rule`. |
| `GET {approval_endpoint}/approvals/{approval_id}` | Look up the current handle state. |

Both responses are validated against `approval.schema.json`; a transport error,
a timeout, or a schema mismatch is normalized to a **denial with a reason** —
the runtime submits nothing (fail-closed).

## Transports

The approval flow is **identical** over the stdio bridge and streamable HTTP.
The bridge holds **no** policy-center credential and resolves no policy or
approval — it forwards the caller's token to the remote server, which mediates
the handle (FR-S5-070, AC-S5-008).

See also: the [policy provider reference](policy-provider.md) for the
`require_approval` decision itself, and the
[register-behind-the-broker guide](../guides/register-with-aiops-broker.md).
