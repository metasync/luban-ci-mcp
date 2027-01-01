# Register behind the AIOps broker

Registering `luban-ci-mcp` behind the AIOps tool-gateway / **mcp-broker** is a
**declarative** step: the server publishes a machine-readable **registration
descriptor**, and the broker registers it as a **standard MCP upstream** from
that descriptor alone — **no bespoke protocol and no embedded broker client**
(FR-S5-010/011, AC-S5-001). This guide walks through it; the mechanics live in
[`src/luban_ci_mcp/descriptor.py`](../../src/luban_ci_mcp/descriptor.py) and the
contract is
[`registration-descriptor.schema.json`](../../shared/contracts/schemas/registration-descriptor.schema.json).

## What the broker gets

The server exposes the descriptor on a public `GET /descriptor` (like the health
routes, it carries no caller data — the broker has no token yet when it reads
it):

```sh
kubectl -n luban-ci port-forward svc/luban-ci-mcp-server 8000:8000 &
curl -s http://127.0.0.1:8000/descriptor | jq .
```

```jsonc
{
  "descriptor_version": "1",
  "server":  { "name": "luban-ci-mcp", "version": "0.3.0" },
  "transport": { "type": "streamable-http", "url": "https://luban-ci-mcp.luban-ci.svc.cluster.local/mcp" },
  "auth":    { "scheme": "bearer", "issuer": "https://keycloak…/realms/luban",
               "jwks_url": "https://keycloak…/…/certs", "audience": "luban-ci-mcp" },
  "catalog": { "version": "0.5.0", "digest": "sha256:…" },
  "health":  { "live_path": "/healthz", "ready_path": "/readyz" }
}
```

| Field | Meaning |
|---|---|
| `transport.type` / `url` | The **standard** Streamable HTTP MCP endpoint the broker fronts (`resource_server_url` + `http_path`). No bespoke transport. |
| `auth.scheme` | `bearer` when OIDC is configured (the in-cluster posture); `none` for local development. `issuer`/`jwks_url`/`audience` let the broker **validate** the token it presents. |
| `catalog.version` / `digest` | The versioned tool catalog the broker/policy layer aggregates — the **single source of truth**. The digest pins the exact served catalog. |
| `health.live_path` / `ready_path` | The liveness/readiness paths the broker wires from one artifact. |

Everything is **derived from the catalog + configuration** — nothing is
hardcoded beyond the descriptor-contract version and the server's own health
paths (FR-S5-011).

## Prerequisites

- The server is reachable **in-cluster** at a stable address; set
  `LUBAN_CI_MCP_RESOURCE_SERVER_URL` so the descriptor advertises the URL the
  broker can actually reach (otherwise it falls back to `host:port`).
- OIDC is configured (`LUBAN_CI_MCP_OIDC_JWKS_URL` / `_ISSUER` / `_AUDIENCE`) so
  the descriptor advertises `bearer`, and the broker can validate the token it
  presents.
- If the AIOps identity-broker fronts the tokens, its `iss` is the **non-URL**
  string `luban-identity-broker`. Set `LUBAN_CI_MCP_OIDC_ISSUER_URL` to the
  authorization-server URL advertised in the OAuth metadata; the verifier still
  matches `LUBAN_CI_MCP_OIDC_ISSUER` (the `iss` string) exactly, so the token
  validates while the metadata stays a real URL (FR-S5-040).
- The broker is configured to reach the cluster's MCP upstreams.

## Steps

### 1. Register the upstream from the descriptor

Point the broker at the descriptor (or its fields). It registers an upstream of
`transport.type` at `transport.url` and wires liveness/readiness from
`health.*`. The broker consumes the **same catalog** the MCP surface serves — it
does not maintain a second tool list.

### 2. Configure the credential

The broker presents a token per `auth.scheme`. The server resolves the caller's
grants from **that** identity (the same OIDC path as a direct caller); it never
trusts broker-supplied context in place of platform RBAC (FR-S5-014, Art. II).

### 3. Verify the registration

Through the broker, list the tools and confirm the **catalog is intact** — the
broker's aggregated view equals the server's catalog, and no second list exists
(FR-S5-012, AC-S5-001):

```text
{ tool.name for tool in listed.tools } == { entry.name for entry in catalog.tools } - {"whoami"}
```

(`whoami` is served as the `luban://whoami` resource, not a tool.) A call routed
through the broker returns the **same** result and the **same** governance as a
direct call.

## Governance: the broker fronts, it does not bypass

- **One governed surface.** The broker is a *front*, not a second surface:
  reaching the server directly confers **no additional capability** and is
  **equally governed** — a policy denial is enforced identically direct or proxied
  (FR-S5-013/050, AC-S5-006).
- **The server still decides and audits.** Every brokered invocation flows
  through the single `Runtime.call()` pipeline: policy decision, risk-tier
  enforcement, rate limiting, one audit event + span (Art. I). The broker adds no
  new governance path.
- **No secret in the descriptor.** The descriptor carries the *scheme* and
  issuer/JWKS, never a credential. The broker presents its own token; the
  `policy-center` credential and the caller's identity stay server-side.

## Expected behaviors

| Situation | Result |
|---|---|
| Broker registers from the descriptor only | Upstream reachable as a standard MCP endpoint; catalog intact (AC-S5-001). |
| Direct call bypassing the broker | Equally governed; **no** extra capability (AC-S5-006). |
| Broker-supplied context vs. platform RBAC | A policy `allow` that RBAC rejects surfaces as `rbac_denied` (Art. II, AC-S5-007). |

## Roll back

Deregister the upstream at the broker. The server is unaffected — registration
is configuration on the broker side; no server code or redeploy is involved.

See also: the [policy provider reference](../reference/policy-provider.md) and
the [approval flow reference](../reference/approval-flow.md).
