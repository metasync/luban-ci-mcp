# Tasks — S1 Read-only

- **Stage:** S1
- **Spec:** [s1-read-only.spec.md](s1-read-only.spec.md)
- **Plan:** [s1-read-only.plan.md](s1-read-only.plan.md)
- **Status:** Implemented

Every task references the requirement(s) it satisfies. A task is done only when its "Done when" condition holds.

Status markers: ⬜ todo · 🚧 doing · ✅ done (see [Status tracking](../../README.md#status-tracking)).

## Progress

| Milestone | Done | Total |
|---|---|---|
| M1 — RBAC & platform read client | 4 | 4 |
| M2 — Contracts & models | 5 | 5 |
| M3 — Read capabilities | 8 | 8 |
| M4 — Tenant isolation | 3 | 3 |
| M5 — Transports, observability & errors | 3 | 3 |
| M6 — Acceptance | 4 | 4 |
| M7 — Documentation | 3 | 3 |
| **Overall** | **30** | **30** |

Outstanding: none — all 30 tasks are ✅. Live-cluster acceptance (T-S1-050)
verified all seven read surfaces against the `orbstack` context on 2026-12-18
(4 surfaces read pre-existing cluster state; 3 exercised seeded, clearly-labelled
dev fixtures — no code paths are fixture-only).

## M1 — RBAC & platform read client

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S1-001 | ✅ | Add the read-only ClusterRole allowlisting `workflows`/`workflowtemplates`/`clusterworkflowtemplates`/`applications`/`appprojects`/`configmaps`/`namespaces` with `get`/`list`/`watch`. | FR-S1-010 | ClusterRole applies and lists exactly the allowlisted resources. |
| T-S1-002 | ✅ | Bind the ClusterRole to `luban-ci-mcp-sa`; retain the S0 namespace Role. | FR-S1-011 | SA resolves the read ClusterRole; the namespace Role is unchanged. |
| T-S1-003 | ✅ | Implement `KubernetesPlatformClient` with in-cluster auth and config-driven cluster resolution. | FR-S1-020, FR-S1-021 | Reads authenticate via the pod identity; cluster comes from `cluster_map`. |
| T-S1-004 | ✅ | Extend the RBAC negative test: no mutating verb, no `secrets` access. | AC-S1-002 | Test fails if any mutating verb or secret access is introduced. |

## M2 — Contracts & models

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S1-010 | ✅ | Author `workflow-summary.schema.json`. | FR-S1-050 | Schema validates a sample workflow summary. |
| T-S1-011 | ✅ | Author `application-summary.schema.json`. | FR-S1-050 | Schema validates a sample application summary. |
| T-S1-012 | ✅ | Author `platform-registry.schema.json`. | FR-S1-050 | Schema validates a sample `registry.json` payload. |
| T-S1-013 | ✅ | Author `code-location-registry.schema.json`. | FR-S1-050 | Schema validates a sample `workspace.yaml` payload. |
| T-S1-014 | ✅ | Author `tenant.schema.json` + `cluster-config.schema.json`, Pydantic mirrors, and contract tests. | FR-S1-050 | Contract tests fail on any schema drift. |

## M3 — Read capabilities

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S1-027 | ✅ | Discovery: derive projects/tenants from ArgoCD `AppProject`s (`<env>-<project>`) and inventory from `Application`s (`<env>-<project>-<app>`); resolve registry namespaces from `spec.destination.namespace` (+ `gateway`). | FR-S1-037 | Discovery needs no caller-supplied namespace; returns schema-valid targets. |
| T-S1-020 | ✅ | Workflow runs & history: list with filters (project/environment/phase/time) and fetch one run; echo the retention window (best-effort). | FR-S1-030 | Returns schema-valid summaries from `ci-*`/`luban-ci`. |
| T-S1-021 | ✅ | Application inventory: list ArgoCD `Application`s/`AppProject`s with sync & health. | FR-S1-031 | Returns schema-valid application summaries. |
| T-S1-022 | ✅ | Platform registry: discover the registry namespace via ArgoCD, then read `<app>-registry` ConfigMap and expose `platforms`. | FR-S1-032 | Returns the registry payload, schema-valid. |
| T-S1-023 | ✅ | Code-location registry: discover the platform namespace via ArgoCD, then read `dagster-workspace` ConfigMap and expose `load_from`. | FR-S1-033 | Returns the code-location entries, schema-valid. |
| T-S1-024 | ✅ | Tenant namespaces: derive tenants from `AppProject`s (`<env>-<project>`), cross-referenced with `ci-*`/`snd-*`/`prd-*` namespaces. | FR-S1-034 | Returns schema-valid tenant summaries. |
| T-S1-025 | ✅ | Cluster configuration: reconstruct from `luban-config` + app-type ConfigMaps, exposed as `luban://config/cluster` and labeled `scope: cluster` + "reconstruction". | FR-S1-035 | Returns a schema-valid merged config flagged as cluster-scope/reconstructed. |
| T-S1-026 | ✅ | Register every read in the catalog with `risk_tier: read_only`. | FR-S1-036 | Catalog validates against `tool-catalog.schema.json`. |

## M4 — Tenant isolation

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S1-030 | ✅ | Apply `TenantScope` to every read in the runtime. | FR-S1-040 | Results are filtered to the caller's granted namespaces. |
| T-S1-031 | ✅ | Port the project→namespace slug derivation from the dispatcher. | FR-S1-041 | Derived namespaces match the dispatcher's scope. |
| T-S1-032 | ✅ | Tenant isolation tests. | AC-S1-003 | Cross-tenant reads are denied; own-tenant reads pass. |

## M5 — Transports, observability & errors

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S1-040 | ✅ | Emit one audit event and one span per read, correlated by `trace_id`. | FR-S1-060 | Counts and correlation asserted by test. |
| T-S1-041 | ✅ | Serve the read surface identically over both transports. | FR-S1-070 | Same read returns identical results over stdio and HTTP. |
| T-S1-042 | ✅ | Fail-closed, audited error semantics (unreachable / RBAC denied / not found / scope violation). | FR-S1-022 | Each failure class returns a distinct, audited error. |

## M6 — Acceptance

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S1-050 | ✅ | Live-cluster acceptance for all six read surfaces. | AC-S1-001 | Reads succeed against a real cluster. |
| T-S1-051 | ✅ | Validate all new payloads against the shared contracts. | AC-S1-005 | Every emitted payload validates. |
| T-S1-052 | ✅ | Verify the stdio bridge holds no cluster credentials for reads. | AC-S1-007 | No credential source is read by the bridge. |
| T-S1-053 | ✅ | Reject a caller-supplied cluster target that is not the resolved cluster. | AC-S1-008 | Unsafe target is rejected, audited. |

## M7 — Documentation

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S1-060 | ✅ | Author architecture/concepts notes for the read boundary and tenant model. | FR-S1-080 | Docs under `docs/architecture/` and `docs/concepts/`. |
| T-S1-061 | ✅ | Reference: read-capability catalog and new configuration keys. | FR-S1-080 | Docs under `docs/reference/`. |
| T-S1-062 | ✅ | Update `CHANGELOG.md` and the `README.md` status line. | FR-S1-080 | Both reflect S1. |
