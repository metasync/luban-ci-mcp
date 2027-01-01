# Policy provider reference

The run-time authorization seam (Art. X). Every invocation is decided by a
`PolicyDecisionProvider` before any handler runs; S3.5 replaces the S0 `allow-all`
stub with a config-driven **`local-config`** provider that evaluates a
declarative document. S5 adds a **`policy-center`** provider that delegates the
decision to the AIOps `policy-center` (SPEC-089) — fail-closed, with an opt-in,
audited degrade to `local-config`. The provider is selected **server-side**
(mirroring the backend selection) — no handler branches on it, and the interface
is unchanged, so a provider drops in without touching any capability
(FR-S3.5-030/032, FR-S5-020).

The provider is a **coarse guard only**: Kubernetes / Argo RBAC remains the
source of truth for authorization (Art. II). It complements, and never
replaces, the coarse `authorize()` checks.

## Interface

```python
class PolicyDecisionProvider(Protocol):
    def decide(
        self, *, identity: IdentityContext, tool: CatalogEntry, target: Target | None
    ) -> PolicyDecision: ...
```

A `PolicyDecision` carries:

| Field | Meaning |
|---|---|
| `outcome` | `allow` \| `deny` \| `require_approval`. |
| `provider` | The provider name: `allow-all`, `local-config`, or `policy-center` (a policy-center call that degraded to `local-config` is reported as `policy-center->local-config`). |
| `reason` | A human-readable reason (the matched rule's `reason`, or the default). |
| `matched_rule` | The id of the rule that decided, when one matched. A blanket default leaves it `None` — an `allow` **carrying** a matched rule is an *explicit* allowance, which is what fail-closed tiers require (FR-S3.5-020/031). |

The provider name and matched rule are carried onto the audit event's `decision`
(FR-S3.5-031/070).

## Configuration

| Setting (env var) | Default | Meaning |
|---|---|---|
| `policy_provider` | `local-config` | Which provider is live: `local-config` (evaluates the document), `policy-center` (delegates to the AIOps service, S5), or `allow-all` (the S0 stub, for local development only). |
| `policy_path` | (shipped `policy.json`) | Path to the policy document; required when `policy_provider: local-config`, and when the policy-center degrade is enabled. |
| `policy_center_endpoint` | — | The policy-center `POST /policy/evaluate` URL; required when `policy_provider: policy-center`. |
| `policy_center_token` | — | The service credential the provider presents (never caller-supplied). |
| `policy_center_timeout_seconds` | `5.0` | Bounded timeout on the synchronous decision call. |
| `policy_center_degrade_to_local_config` | `false` | Off by default: a policy-center failure denies. When enabled, it degrades to `local-config`, audited each time it fires. |
| `approval_provider` | `in-memory` | Which `ApprovalProvider` holds a `require_approval` call: `in-memory` (self-contained, default) or `policy-center` (the AIOps approval API). |
| `approval_endpoint` | — | Base URL of the policy-center approval API; required when `approval_provider: policy-center`. |
| `approval_timeout_seconds` | `3600.0` | How long a pending approval stays grantable before it expires. |

The default document ships inside the package at
[`src/luban_ci_mcp/policy.json`](../../src/luban_ci_mcp/policy.json) so the default
deployment is fail-closed without extra infrastructure.

## `policy-center` delegation (S5)

When `policy_provider: policy-center`, the decision is delegated to the AIOps
`policy-center` over a single synchronous `POST /policy/evaluate`
(FR-S5-020/024). The provider builds a request from the caller identity, the tool
and the resolved target — a **namespaced action** derived from the risk tier
(`read_only → luban-ci:read`, the mutating tiers → `luban-ci:mutate`,
`destructive → luban-ci:destroy`, and an unknown tier → the most restrictive
`luban-ci:destroy`) with the specific tool riding `tool_name`. The returned
`policy-decision` is mapped back onto the **unchanged** `PolicyDecision`,
carrying `provider = policy-center` onto the audit trail (FR-S5-021):

| `policy-center` `policy-decision` | `PolicyDecision` |
|---|---|
| `decision` | `outcome` |
| `matched_rule_ids[0]` | `matched_rule` |
| `reason` | `reason` |
| (the provider that answered) | `provider = policy-center` |

It is **fail-closed** (FR-S5-022): an error, timeout (bounded by
`policy_center_timeout_seconds`) or an unreachable service yields a
denial-with-reason — **never** `allow` — and submits nothing. The only fallback
is the opt-in `local-config` degrade, off by default, bounded, and audited each
time it fires. The provider stays a **coarse guard**: platform RBAC remains the
source of truth, so a policy `allow` that RBAC rejects still surfaces as
`rbac_denied` (FR-S5-023, Art. II).

The request/decision contracts are versioned in the AIOps shared-contracts family
(`policy-center-evaluate-request`, `policy-decision` v2); the AIOps-side service
that answers them is specified by `luban-aiops` **SPEC-089**.

## Rule shape

```jsonc
{
  "policy_version": "0.1.0",
  "default_outcome": "deny",           // fail-closed unless a deployment relaxes it
  "rules": [
    {
      "id": "allow-reads",
      "outcome": "allow",              // allow | deny | require_approval
      "match": { "risk_tiers": ["read_only"] },
      "reason": "optional; defaults to \"matched policy rule '<id>'\""
    }
  ]
}
```

- **Evaluation** — rules are evaluated **in order**; the first whose `match`
  holds decides. With no match the document's `default_outcome` applies, so the
  provider is fail-closed by default (FR-S3.5-033).
- **`match`** — an omitted dimension is a wildcard:

  | Dimension | Values |
  |---|---|
  | `principal_kinds` | `human` \| `agent` \| `service` |
  | `risk_tiers` | `read_only` \| `mutating_snd` \| `mutating_infra` \| `mutating_prod` \| `destructive` |
  | `environments` | `snd` \| `prd` (the *effective* environment — a prod-tier call is matched as `prd`) |
  | `tools` | catalog tool names |

An invalid or missing document is rejected at startup with a `PolicyError`
(`not found` / `not valid JSON` / `invalid`), so a misconfiguration fails fast.

## `require_approval`

`require_approval` is a first-class outcome and, since S5, a real **asynchronous
approval**: the decision returns a distinct **`Approval`** handle
(`pending | approved | denied | expired`) and submits **nothing** until it is
granted. The handle is managed by an `ApprovalProvider` — the self-contained
`in-memory` provider (the default) or the AIOps `policy-center` approval API
(SPEC-089), selected server-side by configuration. On grant the backing
`Operation` is created and the (idempotent) submission proceeds; on denial or
expiry the call is denied and audited; a repeated call that is already pending
returns the **same** handle. The approval is deliberately *not* an `Operation`
phase, so the Article IV `Operation` lifecycle is unchanged. It is never a silent
no-op (FR-S3.5-031, FR-S5-030/031/032). The handle contract, lifecycle,
providers and endpoints are detailed in the
[approval flow reference](approval-flow.md).

## Shipped policy

The default document encodes the S3.5 baseline:

| Rule | Match | Outcome |
|---|---|---|
| `allow-reads` | `read_only` | allow |
| `allow-sandbox-and-infra-writes` | `mutating_snd`, `mutating_infra` | allow |
| `allow-prod-with-grant` | `mutating_prod` | allow (still gated by the caller's `prd` grant — tier enforcement) |
| `deny-destructive-by-default` | `destructive` | deny (fail-closed; needs an explicit deployment override) |

So the S2/S3 sandbox and bring-up tiers keep working, while `mutating_prod`
tightens to require the `prd` grant and `destructive` is denied outright unless a
deployment deliberately allows it.
