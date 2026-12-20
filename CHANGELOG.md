# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## \[Unreleased]

Stage S1 (Read-only) — a governed read/observation surface over a live Luban CI
cluster. S1 exposes no mutating capability (Art. III, Art. V).

### Added

- **Read capabilities**: `list_workflow_runs`, `get_workflow_run`,
  `list_applications`, `list_tenants`, `get_platform_registry`,
  `get_code_location_registry`, and `get_cluster_config` — each a catalog entry
  with `risk_tier: read_only`, dispatched through the same `Runtime.call()`
  pipeline as S0 (Art. I, Art. X).
- **Read-only platform client**: a `PlatformClient` interface backed by an
  in-cluster `KubernetesPlatformClient` that reads Argo `Workflow` /
  `Application` / `AppProject` and core `ConfigMap` / `Namespace`, with no
  caller-supplied cluster or credentials (Art. III, Art. V).
- **ArgoCD-based discovery**: tenants from `AppProject`s (`<env>-<project>`) and
  the application/registry inventory from `Application`s (`<env>-<project>-<app>`),
  resolving registry namespaces from `spec.destination.namespace` plus the shared
  `gateway` namespace — no caller-supplied namespace and no Luban CI change
  (Art. VIII).
- **Server-side tenant isolation**: a `TenantScope` narrows every read to the
  caller's granted projects, deriving `ci-<slug>` / `<env>-<slug>` namespaces with
  the dispatcher's slug rule; cross-tenant reads fail closed (Art. I, Art. VIII).
- **Cluster resolution**: the target cluster is resolved from `luban-config`
  `cluster_map` and the identity context; a mismatched caller-supplied cluster is
  rejected as a `scope_violation` (Art. VI, Art. VIII).
- **Fail-closed error semantics**: distinct, audited codes for
  `cluster_unreachable`, `rbac_denied`, `not_found`, and `scope_violation`
  (Art. IX).
- **Contracts**: JSON Schemas (draft 2020-12) for the workflow summary,
  application summary, platform registry, code-location registry, tenant, and
  cluster configuration payloads, with Pydantic models mirroring them and
  contract tests guarding drift (Art. VII).
- **Docs**: [docs/architecture/read-surface.md](docs/architecture/read-surface.md),
  [docs/concepts/tenancy.md](docs/concepts/tenancy.md), and
  [docs/reference/read-capabilities.md](docs/reference/read-capabilities.md).
- **Deployment generator (`deployer`)** (S1.6): a self-contained CLI
  (`luban_ci_mcp_deploy`, with no dependency on the server runtime and its own
  version) renders the GitOps tree from a committed `deploy.yaml` — `init` /
  `render` / `diff`, deterministic, with `-c/--config`, `-o/--output`, and
  `-f/--force`. The deploy template (the S1.5 Kustomize skeleton) ships as
  package data (Art. VII, Art. VIII). See the
  [Deployer guide](docs/guides/deployer.md) for usage and the `deploy.yaml`
  reference.

### Changed

- **GitOps-first deployment**: the raw manifests were replaced by a Kustomize
  `deploy/` tree — a `deploy/base/` (ServiceAccount, RBAC, ConfigMap, Deployment,
  Service, HTTPRoute) with `deploy/overlays/{snd,prd}/` per-env overlays and
  `deploy/argocd/` `Application`s (`snd-luban-ci-mcp` auto-syncs with prune +
  self-heal; `prd-luban-ci-mcp` is manual). Env scoping is now
  `<env>-luban-ci-mcp`, aligning the product with the rest of the Luban suite.
- **Suite-consistent Makefile**: added `Makefile.env` and standardized targets to
  the product-suite pattern — `build`, `build-image`, `push-image`, `render`,
  `deploy`, `undeploy`, `verify`, and `argocd-apply` — so `make build`/`make deploy`
  work uniformly across Luban products.
- **Generated GitOps tree** (S1.6): the committed in-repo `deploy/` tree is
  replaced by one **generated** from `deploy.yaml` and written into a separate
  app-gitops working directory (`../luban-ci-mcp-gitops`, overridable with
  `-o/--output`). The app repo no longer commits or pushes the tree — ArgoCD
  reconciles the gitops repo, and the CLI performs **no git operations**.
  `make gitops-init`/`gitops-render`/`gitops-diff` wrap the CLI.

### Fixed

- **In-cluster client bootstrap**: `KubernetesPlatformClient.from_in_cluster()`
  called a non-existent `kubernetes.config.load_in_cluster_config`; corrected to
  `load_incluster_config()`. The defect was caught by the deploy-based smoke test
  against the `orbstack` cluster — the first time the real in-cluster
  ServiceAccount path was exercised — and is now guarded by a regression test.

### Security

- **Read-only ClusterRole**: `luban-ci-mcp-read` allowlists
  `argoproj.io/{workflows,workflowtemplates,clusterworkflowtemplates,applications,appprojects}`
  and `""/{configmaps,namespaces}` with `get`/`list`/`watch` only — no mutating
  verb on any resource and no access to `secrets` (Art. V, AC-S1-002). The S0
  namespace Role is retained and unchanged.

## \[0.1.0] - 2026-12-17

Stage S0 (Foundations) — the first implementation of `luban-ci-mcp`, a governed
MCP server that exposes Luban CI operations as a single capability surface for
both human operators and autonomous AIOps agents.

### Added

- **Governed capability surface**: a single runtime that wraps every capability
  with the same pipeline — identity resolution, policy decision, coarse
  authorization, audit emission, and tracing — so humans and agents share one
  surface and the same guardrails (Art. I).
- **Capabilities (S0)**: the `luban://whoami` resource and the `get_operation`
  tool, both backed by the operation abstraction.
- **Identity & authorization**: Keycloak OIDC bearer-token validation against a
  JWKS document (RS256; issuer, audience, and expiry checks), agent/service
  principal resolution into `agent:<name>` identities, `on_behalf_of`
  preservation, and a fail-closed coarse authorization gate for
  tenant/environment/cluster scope.
- **Operations abstraction**: an `OperationBackend` protocol with
  `submit`/`poll`/`result`/`cancel` and the
  `submitted`/`running`/`succeeded`/`failed`/`partial`/`cancelled` lifecycle;
  S0 ships a mock backend.
- **Transports**: stdio and streamable HTTP served from the same server object,
  plus `/healthz` and `/readyz` probe routes.
- **Local stdio bridge**: `luban-ci-mcp-server bridge` forwards stdio MCP
  clients to a remote server using only the caller's bearer token and holds no
  cluster credentials (AC-007).
- **Policy seam**: a `PolicyDecisionProvider` interface with an allow-all stub,
  so a real policy provider can be dropped in without touching any capability.
- **Observability**: OpenTelemetry tracing and structured JSON-lines audit
  events emitted once per invocation, recording an argument digest rather than
  raw arguments.
- **Machine-readable contracts**: JSON Schema (draft 2020-12) for the tool
  catalog, tool invocation, identity context, operation, and audit event, with
  Pydantic models mirroring them and contract tests guarding against drift.
- **Deployment manifests**: a dedicated `luban-ci-mcp` namespace,
  ServiceAccount, least-privilege Role, Deployment, Service, and ConfigMap.
- **Packaging & tooling**: a `uv` + `hatchling` package exposing the
  `luban-ci-mcp-server` entry point (`serve` and `bridge` subcommands), a
  Makefile (`sync`/`lint`/`fmt`/`test`/`build`/`image`/`deploy`), and a minimal
  Dockerfile.
- **Spec-Driven Development set**: constitution, product spec, and the S0 stage
  spec/plan/tasks under `docs/spec/`.
- **Tests**: contract, unit, integration (over both transports), and deployment
  (RBAC negative) suites.

### Security

- The deployed ServiceAccount is least-privilege: its Role grants only
  `get`/`list`/`watch` on ConfigMaps, never any Argo Workflows mutation, and no
  cluster-wide Role is created. Kubernetes and Argo RBAC remain the source of
  truth for authorization (Art. II).

### Docs

- Added `docs/spec/constitution.md`, `docs/spec/product-spec.md`, and the S0
  stage artifacts (`s0-foundations.spec.md`, `s0-foundations.plan.md`,
  `s0-foundations.tasks.md`).
