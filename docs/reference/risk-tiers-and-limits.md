# Risk tiers & rate limits reference

Two declarative-to-enforced governance mechanisms that S3.5 activates in the
single `Runtime.call()` pipeline: **risk-tier enforcement** and **per-principal
rate limiting**. Both live in the one pipeline (Art. I), so a new tool cannot opt
out by omission — no handler branches on a tier or a limit (FR-S3.5-021/041).

## Risk-tier enforcement

Every tool declares a `risk_tier`; S3.5 turns the declared tier into a gate
rather than metadata (Art. X, FR-S3.5-020):

| Tier | Meaning | Enforcement |
|---|---|---|
| `read_only` | No mutation. | None beyond coarse authorization. |
| `mutating_snd` | Sandbox-affecting. | None beyond coarse authorization. |
| `mutating_infra` | Org-scoped bring-up (no single environment). | None beyond coarse authorization. |
| `mutating_prod` | Production-affecting. | Effective environment **pinned to `prd`** → the `prd` environment grant is required. |
| `destructive` | Irreversible. | Environment pinned to `prd` **and** fail-closed: denied unless policy *explicitly* allows it. |

How it works:

- **Environment pinning.** A `mutating_prod`/`destructive` capability's effective
  environment is forced to `prd` before policy and authorization run, so the
  caller's `prd` environment grant is enforced and cannot be bypassed by
  omitting a target environment (FR-S3.5-012/020). The plan/`dry_run` output
  reflects the same pinned `prd` target.
- **Destructive is fail-closed.** A `destructive` tool is denied unless the
  policy decision is an `allow` that **names a matched rule** (an *explicit*
  allowance). A blanket default — e.g. the `allow-all` stub, whose decision
  carries no `matched_rule` — does **not** qualify (FR-S3.5-020).
- **Catalog invariant.** A catalog entry declaring `mutating_prod`/`destructive`
  must set `environment_scope: prd`; a mis-scoped entry is rejected at load time
  rather than becoming silently unenforced.

## Per-principal rate limiting

Writes are throttled **before** submit, per `(principal, tool)` (FR-S3.5-040/041):

| Setting (env var) | Default | Meaning |
|---|---|---|
| `rate_limit_window_seconds` | `60` | Sliding-window length. |
| `rate_limit_max_writes` | `20` | Max writes per principal, per tool, per window. `0` disables the limiter. |

- **Keyed by principal.** An agent is keyed by its distinct `agent:<name>`
  principal (`agent_id`); every other principal is keyed by its subject. Two
  agents are therefore limited independently (FR-S3.5-050).
- **Writes only.** Only the four mutating tiers are throttled; `read_only` calls
  are never throttled.
- **A `dry_run` is not a write.** Because it submits nothing, it is not
  throttled.
- **On exceed — deny, don't submit.** The `n+1`-th write is denied with a
  structured reason (naming the limit and the retry window), records **one**
  audit event with `result_status: rate_limited`, and creates **no** workflow
  (AC-S3.5-004).
- **Store.** The counter store defaults to **in-process** (single replica); the
  clock and store are injectable so tests are deterministic (FR-S3.5-042). In
  production a **shared store** is selected so the limit holds across replicas
  (S8, FR-S8-030) — see [production hardening](production-hardening.md#31-rate-limit).

## Where they run

Both are enforced in `Runtime.call()`, in order: identity → policy decision →
`require_approval`/`deny` → **risk-tier guard** → coarse `authorize()` →
**rate limit** → handler → audit. A rate-limit or tier denial returns
`accepted: false` with `denied_reason` and emits exactly one audit event carrying
the decision provenance, the risk tier, an arguments digest and the trace id
(FR-S3.5-060).
