# Spec — S0 Foundations

- **Version:** 0.1.0
- **Stage:** S0
- **Status:** Verified
- **Constitution:** [../constitution.md](../../constitution.md)
- **Product spec:** [../product-spec.md](../../product-spec.md)

## 1. Stage goal

Deliver a deployable, authenticated, observable **walking skeleton** of `luban-ci-mcp`.

By the end of S0 the server runs in its own namespace under a least-privilege ServiceAccount, accepts MCP calls over both transports, authenticates human and agent callers into a normalized identity context, exercises the `Operation` abstraction against an in-memory mock backend, and emits audit events and traces end to end.

**No real Luban CI verbs are exposed in S0.** Real Argo-backed operations arrive in S1/S2; S0 proves the seams.

## 2. In scope

- Product scaffold and build.
- Deployment: namespace, least-privilege ServiceAccount + Role, Deployment, Service.
- Configuration loading.
- Identity resolution (human OIDC + agent service identity) into an identity context.
- MCP transports: remote Streamable HTTP and a local stdio bridge.
- `Operation` abstraction with an in-memory mock backend.
- Observability and audit skeleton.
- Proof-of-path capabilities (read-only): `whoami`, `get_operation`.

## 3. Out of scope

- Real Argo workflow submission (S2).
- Read-only catalogs of apps/registries/tenants (S1).
- Production verbs and real policy enforcement beyond an allow-all stub (S3).
- Multi-cluster resolution beyond carrying the `target.cluster` field (S4).
- AIOps tool-gateway / mcp-broker registration (S5).
- Approval flows.

## 4. Requirements

### 4.1 Product scaffold & build

- **FR-S0-001** Build the product as a Python package using `uv` + `hatchling`, with a `src/` layout, a locked dependency file, Makefile targets, and a runnable `luban-ci-mcp-server` entry point.
- **FR-S0-002** Provide a Dockerfile producing a minimal runtime image.
- **FR-S0-003** Provide tests runnable via Makefile/CI.

### 4.2 Deployment & runtime

- **FR-S0-010** Deploy into a dedicated namespace `luban-ci-mcp`.
- **FR-S0-011** Run under a dedicated ServiceAccount `luban-ci-mcp-sa` whose Role grants only what S0 needs (read its own ConfigMaps) — **no workflow write** (Art. V). The narrowly-scoped workflow-submit permission is added in S2.
- **FR-S0-012** Expose a Service so the remote transport is reachable over cluster networking.
- **FR-S0-013** Make all manifests applyable through Makefile targets.

### 4.3 Configuration

- **FR-S0-020** Load settings from environment and mounted configuration with sane defaults; no hardcoded cluster, tenant, or environment values.
- **FR-S0-021** Validate required configuration at startup and fail fast with a clear error.

### 4.4 Identity & authorization (calling side)

- **FR-S0-030** Authenticate human callers via OIDC bearer tokens from Keycloak; validate signature via JWKS and check audience and expiry.
- **FR-S0-031** Authenticate agent callers via service identity (client credentials / workload identity) and represent them as a distinct principal (`agent:<name>`).
- **FR-S0-032** Produce a normalized identity context conforming to `identity-context.schema.json`, including tenant grants, environments, and clusters (derivation from groups/config is acceptable in S0).
- **FR-S0-033** Perform **coarse** authorization only and reject unauthenticated calls; the platform remains the source of truth for authorization (Art. II).
- **FR-S0-034** Preserve `on_behalf_of` when an agent acts on behalf of a human.

### 4.5 MCP transports

- **FR-S0-040** Expose remote MCP over Streamable HTTP.
- **FR-S0-041** Provide a local stdio bridge that forwards to the remote server using the caller's token and holds **no** cluster credentials (Art. V).
- **FR-S0-042** Both transports surface the same tool catalog and semantics (Art. I).

### 4.6 Operation abstraction

- **FR-S0-050** Define an internal `OperationBackend` interface (`submit` / `poll` / `cancel` / `result`) and an in-memory `MockOperationBackend`.
- **FR-S0-051** Emit `Operation` objects conforming to `operation.schema.json`, including phase transitions and the `partial` phase.
- **FR-S0-052** Backed capabilities return a handle immediately; synchronous blocking is prohibited (Art. IV). In S0 this is exercised only through the mock.

### 4.7 Observability & audit

- **FR-S0-060** Emit an audit event conforming to `audit-event.schema.json` for every invocation.
- **FR-S0-061** Emit an OpenTelemetry span per invocation and correlate `trace_id` into audit events.
- **FR-S0-062** Expose health and readiness endpoints.

### 4.8 Proof-of-path capability

- **FR-S0-070** `whoami` resource returns the caller's identity context.
- **FR-S0-071** `get_operation` returns an `Operation` from the mock backend by id.
- **FR-S0-072** The tool catalog is loadable and validates against `tool-catalog.schema.json`.

## 5. Acceptance criteria

- **AC-001** The server deploys into the `luban-ci-mcp` namespace and reports ready.
- **AC-002** Unauthenticated calls are rejected; authenticated human and agent calls both resolve an identity context.
- **AC-003** `whoami` over both transports returns the same identity context for the same caller.
- **AC-004** `get_operation` returns a schema-valid `Operation`, and phase transitions are observable.
- **AC-005** Every invocation produces exactly one audit event and one span, correlated by `trace_id`.
- **AC-006** The ServiceAccount cannot create or modify Workflows (verified by an RBAC negative test).
- **AC-007** The stdio bridge functions with only a caller token and holds no cluster credentials.
- **AC-008** All emitted payloads validate against the shared contracts.

## 6. Constitution compliance

| Article | How S0 honors it | Requirements |
|---|---|---|
| I — One governed surface | Both transports share one catalog and semantics | FR-S0-042 |
| II — Platform is authz source of truth | Only coarse checks; no RBAC re-implementation | FR-S0-033 |
| III — Trigger and observe only | No provisioning/Git mutation in the server | (scope §3) |
| IV — Async by nature | Operation abstraction; no blocking writes | FR-S0-050/051/052 |
| V — Least privilege | Dedicated SA; stdio holds no creds | FR-S0-011, FR-S0-041 |
| VI — Multi-cluster ready | `target.cluster` carried in models | FR-S0-032, FR-S0-051 |
| VII — Versioned contracts | Catalog + payloads validated against schemas | FR-S0-032/051/060/072 |
| VIII — Safe by default | No free-form targets; mock only in S0 | FR-S0-020, FR-S0-052 |
| IX — Auditable | Audit event + span per invocation | FR-S0-060/061 |
| X — Risk-tiered, policy-driven | Catalog declares risk; `PolicyDecisionProvider` stub | FR-S0-072, plan §3 |

## 7. Assumptions & dependencies

- Keycloak reachable, with a client registered for the remote transport.
- The `luban-config` ConfigMap is readable from the `luban-ci-mcp` namespace.
- Kubernetes API OIDC against Keycloak is desirable (for later token forwarding) but not required in S0.

## 8. Open questions

1. stdio bridge packaging: separate binary vs. a subcommand of the server.
2. Keycloak client registration for the remote transport: workflow-driven (consistent with Luban CI) vs. an ops script.
3. Where the audit sink terminates in S0 (structured stderr only vs. an OTLP/log backend).
