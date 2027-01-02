# Build operations reference

The S6 build surface: **build observability** (reads) plus a single bounded
**build intent** (the trigger). Every entry is a catalog capability dispatched
through the same `Runtime.call()` pipeline as every other tool (Art. I). The
authoritative source is
[`src/luban_ci_mcp/tool_catalog.json`](../../src/luban_ci_mcp/tool_catalog.json),
the schemas under [`shared/contracts/schemas/`](../../shared/contracts/schemas/),
and — for the trigger's template parameters — the existing CI dispatcher in
`luban-ci`.

## Observability (reads)

An application's CI **build stream** — its workflow/build runs and their logs — is
resolved **server-side** from the app's own `ci-*` namespaces and narrowed to the
caller's tenant scope. The caller supplies only the `app` (and a `build` name);
no namespace, URL, or secret is accepted (FR-S6-020/023/043).

| Capability | Risk tier | Tenant-scoped | Arguments | Result schema |
|---|---|---|---|---|
| `list_builds` | `read_only` | yes | `app` (required), `cluster`, `limit` | [build](../../shared/contracts/schemas/build.schema.json#/$defs/BuildHistory) |
| `get_build` | `read_only` | yes | `app`, `build` (required), `cluster` | [build](../../shared/contracts/schemas/build.schema.json#/$defs/BuildSummary) |
| `get_build_logs` | `read_only` | yes | `app`, `build` (required), `cluster`, `tail_lines` | [build](../../shared/contracts/schemas/build.schema.json#/$defs/BuildLogs) |

- A **build** is a CI workflow run labeled with the app (the `app` label), so the
  stream is the app-labeled slice — never the whole namespace.
- A failed build carries a **machine-readable failure reason** on its status
  (`failure_reason`): `build_failed`, or `superseded` when the dispatcher stopped
  it because a newer revision of the same `app+ref` stream arrived (FR-S6-021).
- **Logs are bounded**: `tail_lines` is a caller-selectable tail, clamped
  server-side to `build_log_max_lines`; the response echoes the bound actually
  applied (`tail_lines`), so a caller can tell the payload was windowed
  (FR-S6-022).

## The build trigger

`rebuild_app` re-emits the **existing CI webhook/dispatcher entry point** — the
same `WorkflowTemplate` the GitHub sensor drives — so the CI pipeline, its
**supersede/dedup**, and the kpack submission all run unchanged inside Luban CI
under its own ServiceAccount. The server **never** submits kpack objects
(`Image`/`Build`) and holds no kpack or CI credential (FR-S6-010/011, Art. III/V).

| Capability | Risk tier | `operation_kind` | Required args | Result schema |
|---|---|---|---|---|
| `rebuild_app` | `mutating_snd` | `webhook` | `project`, `app` | [operation](../../shared/contracts/schemas/operation.schema.json) |

It returns an asynchronous **`Operation`** (Art. IV). `rebuild_app` also accepts
`ref`, `build`, `cluster`, `dry_run`, and `idempotency_key`.

### Intent, not parameters

The caller supplies **intent**; every coordinate and secret is resolved
server-side (FR-S6-031/043, Art. VIII):

| Caller supplies | Server resolves |
|---|---|
| `app` | the app's repository URL (from the ArgoCD `Application` `<env>-<project>-<app>`) |
| `ref` (optional) | the `git_ref` to build (default `build_default_git_ref`) |
| `build` (optional) | the pinned `revision`, read from that build's CI stream |
| — | `revision`: the app's latest build revision for the `app+ref` stream (a plain rebuild), or the named build's revision (a retry) |
| — | `git_provider` (inferred from the repo URL), the credential Secret, the CI namespace |

- **Rebuild** — `rebuild_app(app, ref?)` re-emits the dispatcher at the app's
  **latest build revision** for its `app+ref` stream. The `git_ref → revision`
  mapping is resolved from the platform's own CI build stream (the
  `luban-revision` label), so the server holds no git credential and queries no
  external host (Art. III/V). If the stream has no build yet there is nothing to
  rebuild, and the call is refused with a machine-readable reason rather than
  submitting a build the dispatcher would reject.
- **Retry** — `rebuild_app(app, build=<prior>)` retries that build's exact
  revision. Both are one bounded verb; they differ only by whether a revision is
  pinned (FR-S6-031, spec §8 decision 3).
- **Idempotent/deduplicated** — a repeat of the same intent (a caller
  `idempotency_key`, or the dispatcher's own dedup) maps to the existing build; an
  in-flight build at a different revision is superseded (FR-S6-012/032).

### Template parameters

The trigger produces exactly the dispatcher's declared parameters (only
server-resolved values; no free-form URL, namespace, or secret can reach the
submission — FR-S6-043):

| Parameter | Source |
|---|---|
| `repo_url` | the app's registered repository URL |
| `revision` | the app's latest build revision for the stream (rebuild), or the prior build's revision (retry) |
| `app_name` | the `app` argument |
| `git_ref` | the `ref` argument, or `build_default_git_ref` |
| `git_provider` | inferred from the repo URL (`github`/`azure`) |
| `git_creds_secret` | `build_git_creds_secret` |

## Governance

- Build tools are ordinary catalog entries: policy → authorize → (approval) →
  tier check → rate-limit → submit → audit + span, all in the one
  `Runtime.call()` pipeline (FR-S6-040/060). Reads are `read_only`; the trigger is
  `mutating_snd` and **rate-limited** (FR-S6-041).
- A build stream is resolved on the operation's `target_cluster` (FR-S6-044); no
  cross-cluster credential is introduced.
- A cross-tenant build read is structurally impossible: the caller's own
  `ci-<project>` namespaces are the only ones searched, and a build found under a
  different app is refused (FR-S6-023, AC-S6-006).

## Configuration keys

All settings are environment-driven with the `LUBAN_CI_MCP_` prefix; see
[`src/luban_ci_mcp/config.py`](../../src/luban_ci_mcp/config.py). Nothing —
endpoint, secret, or template name — is hardcoded (FR-S6-051).

| Setting (env var) | Default | Meaning |
|---|---|---|
| `build_app_label` | `app` | Workflow label naming the app a build belongs to. |
| `build_revision_label` | `luban-revision` | Workflow label carrying a build's git revision. |
| `build_supersede_key_label` | `luban-supersede-key` | Workflow label carrying the app+ref stream key. |
| `build_log_default_lines` | `200` | Default log tail when `tail_lines` is unset. |
| `build_log_max_lines` | `2000` | Server-side cap on a log tail (≥ the default). |
| `build_dispatch_template` | `luban-pipeline-dispatcher-template` | The dispatcher entry point the trigger re-emits. |
| `build_git_creds_secret` | `github-creds` | Secret the dispatcher reads for git credentials. |
| `build_default_git_ref` | `refs/heads/main` | Git ref built when no `ref` is given. |

## Related

- [Read capabilities reference](read-capabilities.md) — the S1 read surface.
- [Write capabilities reference](write-capabilities.md) — the S2 write surface.
- [Risk tiers & limits](risk-tiers-and-limits.md) — tier/rate-limit enforcement.
- [S6 spec](../spec/stages/s6-build-operations/spec.md) — requirements and ACs.
