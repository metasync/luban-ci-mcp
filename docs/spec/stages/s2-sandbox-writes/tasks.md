# Tasks — S2 Sandbox writes

- **Stage:** S2
- **Spec:** [S2 spec](spec.md)
- **Plan:** [S2 plan](plan.md)
- **Status:** Verified

Every task references the requirement(s) it satisfies. A task is done only when its "Done when" condition holds.

Status markers: ⬜ todo · 🚧 doing · ✅ done (see [Status tracking](../../../README.md#status-tracking)).

## Progress

| Milestone | Done | Total |
|---|---|---|
| M1 — Argo-backed operation backend | 4 | 4 |
| M2 — RBAC & least privilege | 3 | 3 |
| M3 — In-process render-plan | 3 | 3 |
| M4 — Submit capabilities | 7 | 7 |
| M5 — register-* templates (Luban CI) | 3 | 3 |
| M6 — Async status, attribution & idempotency | 5 | 5 |
| M7 — Contracts & models | 2 | 2 |
| M8 — Observability & transports | 3 | 3 |
| M9 — Acceptance | 5 | 5 |
| M10 — Documentation | 4 | 4 |
| **Overall** | **39** | **39** |

All tasks are complete. Live acceptance ran on the `orbstack` context against the
`snd-luban-ci-mcp` deployment (server image `0.2.0`, Argo operation backend,
`workflow_submit_namespace: luban-ci`): `setup_project` and `register_location`
were submitted through the MCP and observed via `get_operation` to a terminal
phase. Attribution labels, idempotency, plan/apply parity and payload-contract
validation were all confirmed against the live cluster. Downstream provisioning
reached a terminal state but not `Succeeded` — the sandbox's Luban Git
repositories (`metasync/luban-infra`, `dwt/dagster-platform-gitops`) are not
reachable with the workflow credentials, an environment concern outside the MCP
server. The stage is **Verified**.

## M1 — Argo-backed operation backend

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S2-001 | ✅ | Implement `ArgoOperationBackend` satisfying the existing `submit / poll / result / cancel` Protocol against `argoproj.io/v1alpha1` `Workflow`. | FR-S2-010 | Backend passes the Protocol; no tool schema or `Runtime.call()` change. |
| T-S2-002 | ✅ | Map the Argo workflow phase + node status onto `Operation.phase` and `OperationStep`s, with `links.workflow_url`/`logs_url`. | FR-S2-011 | Unit tests cover submitted/running/succeeded/failed/partial/cancelled transitions. |
| T-S2-003 | ✅ | Select the backend by configuration (`mock` \| `argo`); no handler branches on the live backend. | FR-S2-015 | Tests run against the mock; production selects Argo. |
| T-S2-004 | ✅ | `cancel` terminates the workflow; `result` returns the terminal operation with per-step outcomes. | FR-S2-014 | Cancel → `cancelled`; result carries terminal phase + step detail. |

## M2 — RBAC & least privilege

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S2-010 | ✅ | Extend the ClusterRole with the minimum submit verbs: `create`/`get`/`list`/`watch` on `workflows`, `get` on `workflowtemplates`. | FR-S2-020 | ClusterRole applies and grants exactly the submit verbs. |
| T-S2-011 | ✅ | RBAC negative test: no mutating verb beyond the submit verbs, no `secrets` access. | AC-S2-005 | Test fails if extra verbs or secret access are introduced. |
| T-S2-012 | ✅ | Confirm the server does not run as, or hold credentials for, the workflow ServiceAccount (`luban-ci-sa`). | FR-S2-021, AC-S2-011 | No reference to the workflow SA's credentials exists in the server. |

## M3 — In-process render-plan

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S2-020 | ✅ | Implement the shared `render_submission()` helper and the `render_plan` resource (inline, read-only, no mutation). | FR-S2-030 | `render_plan` returns template ref, namespace, parameters, and labels and submits no workflow. |
| T-S2-021 | ✅ | Make the plan deterministic (sorted, stable output). | FR-S2-031 | Two identical inputs yield byte-identical plans. |
| T-S2-022 | ✅ | `dry_run: true` on a mutating tool returns the same plan and submits nothing. | FR-S2-032 | A dry-run records no client write; output equals `render_plan`. |

## M4 — Submit capabilities

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S2-030 | ✅ | `setup_project` — submit `luban-project-setup-template` with a bounded parameter set. | FR-S2-033 | Submits the template; returns an `Operation`. |
| T-S2-031 | ✅ | `setup_python_app` — submit `luban-python-app-setup-template`. | FR-S2-034 | Submits the template; returns an `Operation`. |
| T-S2-032 | ✅ | `setup_dagster_platform` — submit `luban-dagster-platform-setup-template`. | FR-S2-035 | Submits the template; returns an `Operation`. |
| T-S2-033 | ✅ | `setup_dagster_gateway` — submit `luban-dagster-gateway-setup-template`. | FR-S2-036 | Submits the template; returns an `Operation`. |
| T-S2-034 | ✅ | `setup_dagster_code_location` and the dbt/StarRocks variant — submit the matching code-location templates. | FR-S2-037 | Both variants submit; return `Operation`s. |
| T-S2-035 | ✅ | Bounded, enumerated `arg_schema` for every write tool; full catalog metadata (`risk_tier`, `idempotent`, `tenant_scoped`, `environment_scope`, `operation_kind`). | FR-S2-039, FR-S2-041 | No free-form repo URL / namespace / shell string; schemas validate against `tool-catalog.schema.json`. |
| T-S2-036 | ✅ | Every write returns an `Operation` handle immediately (`{accepted: true, operation: …}`). | FR-S2-040 | No mutating tool blocks on terminal state. |

## M5 — register-* templates (Luban CI)

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S2-040 | ✅ | Add thin `register-location-template` / `register-platform-template` `WorkflowTemplate`s to `luban-ci/manifests/workflows`. | FR-S2-038 | Templates are installed and submit cleanly via `argo`. |
| T-S2-041 | ✅ | `register_location` / `register_platform` capabilities submit those templates; no CLI shell-out. | FR-S2-038 | Handlers submit `WorkflowTemplate`s; the Git mutation happens inside the workflow. |
| T-S2-042 | ✅ | No-shell-out test: monkeypatch `subprocess.*`; assert write tools never shell out. | AC-S2-007 | Test fails if any write path invokes a subprocess. |

## M6 — Async status, attribution & idempotency

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S2-050 | ✅ | Stamp `luban.io/requested-by` and `luban.io/on-behalf-of` on every submitted workflow. | FR-S2-012, AC-S2-002 | Labels are present on created workflows. |
| T-S2-051 | ✅ | Idempotency: derive a label from the client `idempotency_key`; a repeat submit returns the existing `Operation` and creates no second workflow. | FR-S2-012, AC-S2-003 | Test asserts one workflow and a stable `operation_id` across retries. |
| T-S2-052 | ✅ | Resolve the submission namespace + cluster server-side from the target/config; reject caller-supplied namespace or mismatched cluster. | FR-S2-013, AC-S2-006 | A raw namespace or wrong cluster is rejected as a `scope_violation`. |
| T-S2-053 | ✅ | `get_operation` returns the live operation (phase, steps, links) within tenant scope. | FR-S2-050 | Polling reflects phase transitions to a terminal state. |
| T-S2-054 | ✅ | Tenant isolation test: a cross-project submit is denied and audited. | AC-S2-006 | Cross-project submit fails closed; own-project submit passes. |

## M7 — Contracts & models

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S2-060 | ✅ | Author the `render-plan` JSON Schema + Pydantic mirror + contract tests. | FR-S2-070 | Contract tests fail on any schema drift. |
| T-S2-061 | ✅ | Extend `tool_catalog.json` with the write entries; validate against `tool-catalog.schema.json`. | FR-S2-041, AC-S2-009 | Catalog loads and validates with the new tools. |

## M8 — Observability & transports

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S2-070 | ✅ | Emit one audit event and one span per write, correlated by `trace_id` and carrying the `operation_id`. | FR-S2-060, AC-S2-008 | Counts and correlation (incl. partial failures) asserted by test. |
| T-S2-071 | ✅ | Serve the write surface identically over stdio and streamable HTTP. | FR-S2-071, AC-S2-010 | Same write returns identical results over both transports. |
| T-S2-072 | ✅ | Confirm the stdio bridge holds no cluster credentials for writes. | FR-S2-071 | No credential source is read by the bridge. |

## M9 — Acceptance

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S2-080 | ✅ | Live-cluster acceptance: submit a setup workflow, then `get_operation` to a terminal phase. | AC-S2-001 | A real workflow is submitted and observed to completion on `orbstack`. |
| T-S2-081 | ✅ | Verify attribution labels on the live submitted workflow. | AC-S2-002 | `kubectl get wf -o yaml` shows the labels. |
| T-S2-082 | ✅ | Verify idempotency against the live cluster. | AC-S2-003 | A retry creates no second workflow and returns the same handle. |
| T-S2-083 | ✅ | Verify plan/apply parity and that `render_plan`/`dry_run` mutate nothing. | AC-S2-004 | Plan equals the applied submission; cluster state unchanged by dry runs. |
| T-S2-084 | ✅ | Validate every new payload against the shared contracts. | AC-S2-009 | Every emitted payload validates. |

## M10 — Documentation

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S2-090 | ✅ | Architecture note: trigger+observe boundary and the Argo-backed backend. | FR-S2-080 | Docs under `docs/architecture/`. |
| T-S2-091 | ✅ | Reference: write capabilities and their template-parameter mapping. | FR-S2-080 | Docs under `docs/reference/`. |
| T-S2-092 | ✅ | Guide: the plan/apply flow (`render_plan` + `dry_run`). | FR-S2-080 | A guide under `docs/guides/`. |
| T-S2-093 | ✅ | Update `CHANGELOG.md` and the `README.md` status line. | FR-S2-080 | Both reflect S2. |
