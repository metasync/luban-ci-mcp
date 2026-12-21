# Policy provider reference

The run-time authorization seam (Art. X). Every invocation is decided by a
`PolicyDecisionProvider` before any handler runs; S3.5 replaces the S0 `allow-all`
stub with a config-driven **`local-config`** provider that evaluates a
declarative document. The provider is selected **server-side** (mirroring the
backend selection) — no handler branches on it, and the interface is unchanged,
so a later provider (the AIOps `policy-center`, S5) can drop in without touching
any capability (FR-S3.5-030/032).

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
| `provider` | The provider name (`allow-all` or `local-config`). |
| `reason` | A human-readable reason (the matched rule's `reason`, or the default). |
| `matched_rule` | The id of the rule that decided, when one matched. A blanket default leaves it `None` — an `allow` **carrying** a matched rule is an *explicit* allowance, which is what fail-closed tiers require (FR-S3.5-020/031). |

The provider name and matched rule are carried onto the audit event's `decision`
(FR-S3.5-031/070).

## Configuration

| Setting (env var) | Default | Meaning |
|---|---|---|
| `policy_provider` | `local-config` | Which provider is live: `local-config` (evaluates the document) or `allow-all` (the S0 stub, for local development only). |
| `policy_path` | (shipped `policy.json`) | Path to the policy document; required (and existence-checked at startup) when `policy_provider: local-config`. |

The default document ships inside the package at
[`src/luban_ci_mcp/policy.json`](../../src/luban_ci_mcp/policy.json) so the default
deployment is fail-closed without extra infrastructure.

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

`require_approval` is a first-class outcome but, until an approval path exists
(S5), it is surfaced as a **denial-with-reason**: the submit is blocked and the
call is audited (`result_status: denied`, `reason` set). It is never a silent
no-op (FR-S3.5-031).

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
