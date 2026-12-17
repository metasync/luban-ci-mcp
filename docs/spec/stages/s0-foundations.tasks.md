# Tasks — S0 Foundations

- **Stage:** S0
- **Spec:** [s0-foundations.spec.md](s0-foundations.spec.md)
- **Plan:** [s0-foundations.plan.md](s0-foundations.plan.md)
- **Status:** Verified

Every task references the requirement(s) it satisfies. A task is done only when its "Done when" condition holds.

Status markers: ⬜ todo · 🚧 doing · ✅ done (see [Status tracking](../../README.md#status-tracking)).

## Progress

| Milestone | Done | Total |
|---|---|---|
| M1 — Scaffold & build | 4 | 4 |
| M2 — Config, catalog & models | 4 | 4 |
| M3 — Identity | 4 | 4 |
| M4 — Transports & proof-of-path (read) | 4 | 4 |
| M5 — Operation abstraction | 4 | 4 |
| M6 — Observability & audit | 3 | 3 |
| M7 — Deployment | 4 | 4 |
| M8 — Acceptance | 4 | 4 |
| **Overall** | **31** | **31** |

Outstanding: none — all tasks ✅.

## M1 — Scaffold & build

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S0-001 | ✅ | Create the Python package (`src/luban_ci_mcp`, `pyproject.toml`, `uv.lock`) with `uv` + `hatchling`. | FR-S0-001 | `uv build` succeeds. |
| T-S0-002 | ✅ | Add the `luban-ci-mcp-server` entry point that starts and prints its version. | FR-S0-001 | Running the entry point exits cleanly and reports a version. |
| T-S0-003 | ✅ | Add Makefile / Makefile.env targets (build, test, lint, image). | FR-S0-001, FR-S0-003 | `make test` and `make lint` run. |
| T-S0-004 | ✅ | Add a minimal Dockerfile. | FR-S0-002 | Image builds and runs the entry point. |

## M2 — Config, catalog & models

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S0-010 | ✅ | Implement settings loading with defaults and startup validation. | FR-S0-020, FR-S0-021 | Missing required config fails fast with a clear message. |
| T-S0-011 | ✅ | Author the tool catalog data file for the S0 capabilities. | FR-S0-072 | Catalog loads; entries declare risk tier and operation kind. |
| T-S0-012 | ✅ | Load and validate the catalog against `tool-catalog.schema.json`. | FR-S0-072 | Invalid catalog is rejected at startup. |
| T-S0-013 | ✅ | Define Pydantic models mirroring identity-context, operation, and audit-event schemas. | FR-S0-032/051/060 | Models serialize to schema-valid payloads. |

## M3 — Identity

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S0-020 | ✅ | Implement OIDC bearer-token validation (JWKS fetch + cache, audience, expiry). | FR-S0-030 | Valid tokens accepted; invalid/expired/audience-mismatch rejected. |
| T-S0-021 | ✅ | Implement agent service-identity resolution into `agent:<name>` principals. | FR-S0-031 | Agent callers resolve a distinct principal. |
| T-S0-022 | ✅ | Build the identity context (grants/environments/clusters; `on_behalf_of` preserved). | FR-S0-032, FR-S0-034 | Context validates against the schema; `on_behalf_of` survives. |
| T-S0-023 | ✅ | Add the coarse authorization gate that rejects unauthenticated calls. | FR-S0-033 | Unauthenticated calls are rejected; no RBAC re-implementation. |

## M4 — Transports & proof-of-path (read)

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S0-030 | ✅ | Wire remote MCP over Streamable HTTP behind auth middleware. | FR-S0-040 | An MCP client can connect over HTTP with a bearer token. |
| T-S0-031 | ✅ | Implement the local stdio bridge that forwards using only the caller token. | FR-S0-041 | Bridge works with no cluster credentials present. |
| T-S0-032 | ✅ | Implement the `whoami` resource. | FR-S0-070 | Returns the caller's identity context over both transports. |
| T-S0-033 | ✅ | Assert both transports expose the same catalog/semantics. | FR-S0-042 | Test shows identical catalog and `whoami` result. |

## M5 — Operation abstraction

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S0-040 | ✅ | Define the `OperationBackend` interface (`submit`/`poll`/`cancel`/`result`). | FR-S0-050 | Interface documented and imported by both backends. |
| T-S0-041 | ✅ | Implement `MockOperationBackend` with controllable phase transitions. | FR-S0-050, FR-S0-051 | Phases advance deterministically in tests, incl. `partial`. |
| T-S0-042 | ✅ | Ensure backed capabilities return a handle immediately. | FR-S0-052 | No capability blocks on completion. |
| T-S0-043 | ✅ | Implement `get_operation`. | FR-S0-071 | Returns a schema-valid Operation by id. |

## M6 — Observability & audit

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S0-050 | ✅ | Set up OTel tracing with one span per invocation. | FR-S0-061 | Spans exported; `trace_id` available to the audit emitter. |
| T-S0-051 | ✅ | Implement the audit emitter conforming to `audit-event.schema.json`. | FR-S0-060 | One audit event per invocation, correlated by `trace_id`. |
| T-S0-052 | ✅ | Add health and readiness endpoints. | FR-S0-062 | Probes return healthy once dependencies are ready. |

## M7 — Deployment

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S0-060 | ✅ | Author namespace, ServiceAccount, and least-privilege Role/RoleBinding. | FR-S0-010, FR-S0-011 | SA has ConfigMap read only; no workflow write. |
| T-S0-061 | ✅ | Author Deployment, Service, and ConfigMap manifests with hardened pod security. | FR-S0-012 | Pod runs non-root with read-only rootfs. |
| T-S0-062 | ✅ | Add Makefile targets to apply manifests. | FR-S0-013 | `make deploy` applies all manifests. |
| T-S0-063 | ✅ | Deploy and verify readiness. | AC-001 | Server reports ready in the namespace. |

## M8 — Acceptance

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S0-070 | ✅ | Contract tests: all emitted payloads validate against the shared schemas. | AC-008 | CI fails on any schema drift. |
| T-S0-071 | ✅ | Integration test over both transports covering AC-002/003/004/005. | AC-002–005 | Assertions pass. |
| T-S0-072 | ✅ | RBAC negative test: SA cannot create/modify Workflows. | AC-006 | Test asserts the operation is forbidden. |
| T-S0-073 | ✅ | Verify the stdio bridge holds no cluster credentials. | AC-007 | No credential source is read by the bridge. |
