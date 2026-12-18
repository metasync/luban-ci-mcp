# Identity & tenancy

`luban-ci-mcp` narrows every read to the caller's tenants. This note explains the
model; the mechanics live in [`src/luban_ci_mcp/tenancy.py`](../../src/luban_ci_mcp/tenancy.py).

## Why server-side

S1's ServiceAccount reads **broadly** — all `ci-*` namespaces, `argocd`, and
`luban-ci`. Kubernetes RBAC therefore cannot express per-tenant isolation on its own,
so the **server** narrows every result to the caller's tenant grants. This is
deliberately *coarse*: the platform stays the source of truth for authorization
beyond tenant narrowing (Art. II, FR-S1-042).

## The model

1. The validated token normalizes into an `IdentityContext` carrying `tenant_grants`
   (projects) and `environments` (see [../architecture/read-surface.md](../architecture/read-surface.md)).
2. A `TenantScope` derives, for each granted project and environment, the namespaces
   that project owns:

   | Form | Example |
   |---|---|
   | CI namespace | `ci-<slug(project)>` → `ci-payments` |
   | Environment namespace | `<env>-<slug(project)>` → `snd-payments` / `prd-payments` |

3. The slug rule is ported from the Luban CI dispatcher (`slugify_dns_label`) so reads
   and CI agree on namespace names (FR-S1-041).
4. Every result is filtered to the granted namespaces. A read that **names** a
   namespace outside scope is rejected with `scope_violation` (fail closed) — a caller
   scoped to project X cannot read project Y's data, uniformly across all reads
   (AC-S1-003).

## Example

A caller granted `tenant_grants: ["payments"]`, `environments: ["snd"]` may read:

- `ci-payments`, `snd-payments` — allowed.
- `prd-payments`, `ci-other` — denied.

When no environments are granted, the scope covers both `snd` and `prd` for each
granted project.
