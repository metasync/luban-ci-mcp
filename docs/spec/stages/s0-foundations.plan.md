# Plan — S0 Foundations

- **Version:** 0.1.0
- **Stage:** S0
- **Spec:** [s0-foundations.spec.md](s0-foundations.spec.md)
- **Status:** Verified

## 1. Approach

Build a **walking skeleton with a mock backend** so the entire path — transport → authentication → identity context → operation → audit/trace — is testable end to end without touching Argo. The mock implements exactly the interface the real Argo backend will implement in S2, so S2 is a backend swap, not a rewrite.

Python is the chosen language: it aligns with Luban CI's tooling (`luban-provisioner`) and the Luban AIOps products, and the MCP Python SDK supports both transports we need.

## 2. Technology choices

| Concern | Choice | Rationale |
|---|---|---|
| Language / build | Python 3.12, `uv`, `hatchling` | Project-wide convention. |
| MCP | MCP Python SDK | Native stdio + Streamable HTTP. |
| HTTP host | Starlette / uvicorn (via SDK) | Provided by the SDK's HTTP app. |
| Models | Pydantic v2 | Mirror the JSON Schemas; validate at boundaries. |
| Tracing | `opentelemetry-sdk` + OTLP | Matches existing Luban OTel conventions. |
| Lint / test | Ruff, pytest | Project convention. |

## 3. Components

| Component | Responsibility |
|---|---|
| `transports/` | Wire the MCP server for stdio and Streamable HTTP; attach auth middleware. |
| `identity/` | Validate bearer tokens (JWKS), resolve agent service identities, build the identity context. |
| `catalog/` | Load the tool catalog and validate it against `tool-catalog.schema.json`. |
| `operations/` | `OperationBackend` interface, `MockOperationBackend`, operation models + lifecycle. |
| `policy/` | `PolicyDecisionProvider` interface and an allow-all stub (real policy in S3/S5). |
| `observability/` | Span setup and the audit emitter (conforms to `audit-event.schema.json`). |
| `capabilities/` | `whoami` and `get_operation` implementations. |
| `config.py` | Settings loading and startup validation. |
| `main.py` | Entry point (`luban-ci-mcp-server`) selecting a transport. |

## 4. Repository layout

```
luban-ci-mcp/
├── docs/
├── shared/contracts/schemas/
├── src/luban_ci_mcp/
│   ├── main.py
│   ├── config.py
│   ├── catalog/
│   ├── identity/
│   ├── operations/
│   ├── policy/
│   ├── observability/
│   ├── transports/
│   └── capabilities/
├── deploy/               # Kustomize base + snd/prd overlays; ArgoCD Applications
├── tests/
├── Dockerfile
├── Makefile
├── Makefile.env
├── pyproject.toml
└── uv.lock
```

## 5. Contract usage

- The tool catalog is a data file validated against `tool-catalog.schema.json` at load time (FR-S0-072).
- `identity-context`, `operation`, and `audit-event` are Pydantic models; **contract tests** validate model output against the JSON Schemas so drift fails CI.
- The `tool-invocation` request/response envelope is applied at the transport boundary.

## 6. Deployment

- `deploy/` holds the Kustomize base plus `overlays/{snd,prd}/`, applied via Makefile targets.
- Namespace `luban-ci-mcp`; ServiceAccount `luban-ci-mcp-sa` with a Role granting only ConfigMap reads in S0 (FR-S0-011).
- Pod security: run as non-root, read-only root filesystem, `seccompProfile: RuntimeDefault`.
- A `ConfigMap` carries non-secret server settings; secrets (JWKS URL, client config) via Secret.
- A GitOps overlay (ArgoCD) was deferred at S0 and landed after it (`deploy/overlays/`, `deploy/argocd/`); the base remains directly applyable for bootstrap/dev.

## 7. Security

- Bearer-token validation via JWKS with key caching; audience and expiry checked (FR-S0-030).
- The `stdio` bridge persists no credentials and forwards only the caller's token (FR-S0-041).
- Secrets are never logged; audit records use `arguments_digest` rather than raw arguments.

## 8. Observability

- Service name `luban-ci-mcp`; one span per invocation; `trace_id` written into the audit event (FR-S0-061).
- Audit events emitted as structured records (stderr) and, when configured, forwarded to the shared observability stack.

## 9. Testing strategy

| Layer | What |
|---|---|
| Unit | Config validation, identity resolution, catalog validation, operation lifecycle, audit emission. |
| Contract | Every emitted payload validates against its JSON Schema (uses the `jsonschema` library). |
| Integration | Start the server with the mock backend; drive it with an MCP client over both transports; assert AC-002/003/004/005. |
| RBAC | Negative test asserting `luban-ci-mcp-sa` cannot create/modify Workflows (AC-006). |

## 10. Risks & mitigations

| Risk | Mitigation |
|---|---|
| Streamable HTTP auth maturity | Thin, explicit auth middleware in front of the SDK app. |
| Schema ↔ model drift | Contract tests in CI (fail on drift). |
| S0 creeping into S1/S2 | Enforce the spec's out-of-scope list during review. |
| JWKS availability at startup | Lazy key fetch with retry; do not hard-fail readiness on transient JWKS errors. |

## 11. Sequencing / milestones

1. **M1** Scaffold builds green; `luban-ci-mcp-server` starts and prints version.
2. **M2** Config loading + catalog loading + schema-validated models.
3. **M3** Identity resolution for human and agent callers.
4. **M4** Transports wired; `whoami` works over stdio and HTTP.
5. **M5** Operation abstraction + mock backend; `get_operation`.
6. **M6** Observability + audit emission.
7. **M7** Manifests + deploy into namespace; readiness green.
8. **M8** Acceptance criteria verified end to end.
