# Tasks — S1.6 Deployment Generator (`deployer` CLI)

- **Stage:** S1.6
- **Spec:** [S1.6 spec](spec.md)
- **Plan:** [S1.6 plan](plan.md)
- **Status:** Verified

Every task references the requirement(s) it satisfies. A task is done only when its "Done when" condition holds.

Status markers: ⬜ todo · 🚧 doing · ✅ done (see [Status tracking](../../../README.md#status-tracking)).

## Progress

| Milestone | Done | Total |
|---|---|---|
| M1 — CLI package & versioning | 4 | 4 |
| M2 — Configuration | 3 | 3 |
| M3 — Commands | 3 | 3 |
| M4 — Template & artifacts | 3 | 3 |
| M5 — Repo integration | 3 | 3 |
| M6 — Documentation & status | 2 | 2 |
| **Overall** | **18** | **18** |

Outstanding: none — all 18 tasks are ✅. The stage is **Verified**: all nine acceptance criteria were exercised end to end on the `orbstack` cluster — the generated tree applied cleanly to `snd-luban-ci-mcp` (`make deploy`/`make verify`), the pod reports `Running`/Ready with `/healthz`+`/readyz` `200`, `kubectl diff` against a fresh render is empty (no drift from the S1.5-verified state), the ArgoCD `Application` passes server-side validation, and the CLI guards (`init`/`diff`/missing-config), determinism, and no-git behaviour all hold.

## M1 — CLI package & versioning

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S1.6-001 | ✅ | Create `src/luban_ci_mcp_deploy/` with its own `__version__` and a `deployer` console script. | FR-S1.6-010, FR-S1.6-011 | `deployer --version` prints the CLI version; the package imports without the server. |
| T-S1.6-002 | ✅ | Test that `luban_ci_mcp_deploy` imports no `luban_ci_mcp` and versions independently of the server. | FR-S1.6-010, FR-S1.6-011 | Test fails if the sub-package pulls in the server runtime or shares its version. |
| T-S1.6-003 | ✅ | Package the deploy template as data under the sub-package. | FR-S1.6-012 | The template ships in the wheel and loads via `importlib.resources`. |
| T-S1.6-004 | ✅ | Add the `jinja2` dependency and the second `[project.scripts]` entry. | FR-S1.6-010, FR-S1.6-012 | `uv build` succeeds and includes the sub-package + template data. |

## M2 — Configuration

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S1.6-010 | ✅ | Define the `deploy.yaml` Pydantic model (app, image, gitops, output, app_config, environments). | FR-S1.6-021 | A representative `deploy.yaml` loads into the model. |
| T-S1.6-011 | ✅ | Implement config loading: `-c/--config`, default `deploy.yaml`, error if missing. | FR-S1.6-020 | A missing config exits non-zero with a clear message. |
| T-S1.6-012 | ✅ | Validate the config; fail closed on missing/invalid keys or zero environments. | FR-S1.6-022 | Invalid configs exit non-zero; valid ones proceed. |

## M3 — Commands

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S1.6-020 | ✅ | Implement `render` — deterministic render into the output directory. | FR-S1.6-033, FR-S1.6-035 | Rendering writes the tree; a second render is byte-identical. |
| T-S1.6-021 | ✅ | Implement `init` with the existence guard and `-f/--force`. | FR-S1.6-030, FR-S1.6-031 | `init` refuses an existing tree; `-f` overwrites. |
| T-S1.6-022 | ✅ | Implement `diff` — temp render + unified diff, no writes. | FR-S1.6-032 | Clean tree → exit 0; changed config → non-zero; nothing written. |

## M4 — Template & artifacts

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S1.6-030 | ✅ | Port the S1.5 Kustomize tree into the template (base + overlays + labels transformer). | FR-S1.6-050 | The rendered tree matches the S1.5 skeleton, parameterized per env. |
| T-S1.6-031 | ✅ | Generate ArgoCD `Application`s targeting the app-gitops repo/path/revision/sync. | FR-S1.6-051 | `repoURL`/`path`/`targetRevision`/`syncPolicy` come from `deploy.yaml`. |
| T-S1.6-032 | ✅ | Determinism + render tests: two renders byte-identical; `kustomize build` per env; no git invocation. | FR-S1.6-035, FR-S1.6-050 | Both assertions hold for every configured environment. |

## M5 — Repo integration

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S1.6-040 | ✅ | Move the committed S1.5 `deploy/` tree into `src/luban_ci_mcp_deploy/templates/deploy/` as committed app code (packaged data). | FR-S1.6-012, FR-S1.6-050 | The skeleton lives under the sub-package and is committed in the app repo. |
| T-S1.6-041 | ✅ | Add `Makefile` `gitops-init` / `gitops-diff` wrappers. | FR-S1.6-060 | `make gitops-init`/`gitops-diff` invoke the CLI. |
| T-S1.6-042 | ✅ | Remove the committed root `deploy/` tree from the app repo (now generated into the app-gitops working dir). | FR-S1.6-040 | No root `deploy/` is committed in the app repo; the tree is relocated into the template. |

## M6 — Documentation & status

| ID | Status | Task | Req | Done when |
|---|---|---|---|---|
| T-S1.6-050 | ✅ | Document the CLI (usage, `deploy.yaml` reference, app-repo vs gitops-repo split). | FR-S1.6-061 | Docs cover the commands, config, and the repo split. |
| T-S1.6-051 | ✅ | Update `CHANGELOG` and `README`; register the stage and note S1.5 supersession. | FR-S1.6-061 | Status surfaces reflect S1.6; S1.5 carries a forward note. |
