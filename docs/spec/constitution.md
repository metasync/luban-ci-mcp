# Constitution — luban-ci-mcp

- **Version:** 0.2.0
- **Status:** Accepted
- **Applies to:** every stage spec, plan, task, and line of implementation in this product.

## Purpose

This constitution defines the non-negotiable principles that keep `luban-ci-mcp` coherent across a multi-stage delivery and two consumer classes (human operators and autonomous agents). It is intentionally short and hard to change. When a stage spec and this document disagree, this document wins.

## Articles

### Article I — One governed surface

Humans and agents use the **same** tool surface, with the same semantics, risk tiers, and governance. There MUST NOT be an ungoverned bypass path — no generic `kubectl`/`run_command` tool, no side channel that skips authorization.

### Article II — The platform is the source of truth for authorization

Authorization MUST be enforced by the underlying platform (Kubernetes / Argo RBAC). The MCP layer MAY perform coarse, fail-fast checks for good error messages, but MUST NOT re-implement or replace platform RBAC.

### Article III — Trigger and observe only

`luban-ci-mcp` triggers orchestration (Argo `WorkflowTemplate`s) and observes results. It MUST NOT itself provision resources, mutate Git repositories, or re-implement orchestration already encapsulated by workflows and templates.

### Article IV — Asynchronous by nature

Every mutating operation MUST be modeled as an `Operation` that returns a handle immediately, with an explicit lifecycle (`submitted | running | succeeded | failed | partial | cancelled`). Blocking synchronously on long-running work is prohibited.

### Article V — Least privilege

The server runs under a dedicated, minimal ServiceAccount. Agent consumers MUST have distinct identities. Shared, broad credentials are prohibited. A local stdio process MUST NOT hold cluster credentials — it forwards to the remote server instead.

### Article VI — Multi-cluster ready

Multi-cluster is a target deliverable. A `target_cluster` dimension MUST exist in the operation and identity models from day one, even when v1 registers only a single cluster.

### Article VII — Versioned, machine-readable contracts

The tool catalog and all cross-boundary payloads (operation, identity context, audit event) MUST be defined as versioned, machine-readable schemas (JSON Schema). Tool definitions have a single source of truth; prose documentation references it.

### Article VIII — Safe by default

Write tools MUST be idempotent or deduplicated and rate-limited, and MUST report partial failures explicitly. Free-form, unbounded parameters (raw repository URLs, arbitrary namespaces, shell strings) are prohibited — targets are resolved server-side from a registry or from the authenticated identity.

### Article IX — Auditable

Every tool invocation MUST emit an audit event (principal, tool, target, decision, operation id, result) and an OpenTelemetry span.

### Article X — Risk-tiered and policy-driven

Every tool MUST declare a risk tier (`read_only | mutating_snd | mutating_infra | mutating_prod | destructive`), where `mutating_infra` denotes org-scoped platform bring-up that affects shared infrastructure but targets no single environment. Approval and policy decisions MUST flow through a pluggable `PolicyDecisionProvider`; approval logic MUST NOT be hardcoded into individual tools.

## Governance

- **Amendments:** a proposed change to this document requires review by the product owner, a version bump, and a short migration note describing what existing specs must change.
- **Compliance:** a stage spec that violates an article MUST be rejected, or the article formally amended before the spec is accepted.
- **Precedence:** constitution > product spec > stage spec > plan > tasks > code.

## Migration notes

### 0.1.0 → 0.2.0

- Article X adds the `mutating_infra` risk tier for org-scoped, environment-independent platform bring-up (introduced by [S3 — Platform bootstrap & readiness](stages/s3-platform-bootstrap/spec.md)).
- Existing specs are unaffected: no prior tool used `mutating_infra`. Any tool that declares a risk tier MUST use the five-value enum; a tier validator or catalog schema that enumerates the tiers MUST be extended with `mutating_infra`.
