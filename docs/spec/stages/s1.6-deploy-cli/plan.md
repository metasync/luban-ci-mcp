# Plan — S1.6 Deployment Generator (`deployer` CLI)

- **Version:** 0.1.0
- **Stage:** S1.6
- **Spec:** [S1.6 spec](spec.md)
- **Status:** Verified

## 1. Approach

Extract the S1.5 Kustomize tree into a **template** and add a small generator that renders it from a committed `deploy.yaml`. The generator ships as an **independent sub-package** (`src/luban_ci_mcp_deploy/`) with its own version, so the server is untouched (Art. III). It is scoped to `luban-ci-mcp` — not a suite-wide tool.

The mental model shifts from *"the deploy tree is authored"* to *"the deploy tree is generated"*:

```
app repo (this repo)                       app-gitops repo (separate git)
├── deploy.yaml        ──render──▶         └── deploy/
├── src/luban_ci_mcp_deploy/                   ├── base/
│   └── templates/deploy/  (the skeleton)      ├── overlays/{snd,prd}/
└── Makefile (wraps deployer)                  └── argocd/{snd,prd}-<app>.yaml
                                                   ▲
                                           ArgoCD reconciles from here
```

`render` is the deterministic primitive; `init` = render + an existence guard (`-f` to force); `diff` = render to a temp dir + compare. The CLI writes the tree only — it never runs `git` (the app-gitops repo is tracked separately).

## 2. Technology choices

| Concern | Choice | Rationale |
|---|---|---|
| CLI framework | `argparse` (stdlib) | Matches the server's existing CLI style; zero new runtime deps. |
| Templating | `jinja2` | Conditional per-env rendering; deterministic with sorted context. Stable, ubiquitous. |
| YAML | `pyyaml` (already a dependency) | Parse `deploy.yaml`; deterministic dump for generated YAML. |
| Config validation | `pydantic` (already a dependency) | One typed model for `deploy.yaml`; fails closed. |
| Determinism | Sorted keys + no timestamps | Makes `diff` meaningful and re-render a no-op. |
| Packaging | Sub-package + second `[project.scripts]` entry | Independent version; isolated from the server runtime. |

## 3. Design

### 3.1 Sub-package layout

```
src/luban_ci_mcp_deploy/
├── __init__.py            # __version__ (independent of luban_ci_mcp)
├── __main__.py            # python -m luban_ci_mcp_deploy
├── cli.py                 # argparse: init | diff | render | publish
├── config.py              # deploy.yaml Pydantic model + loader (fails closed)
├── render.py              # deterministic Jinja2 render into a tree
├── commands.py            # init/diff/render/publish wiring + exit codes
└── templates/deploy/      # committed app code / packaged data (the skeleton)
    ├── base/…
    ├── overlays/__env__/…
    └── argocd/__env__-__app__.yaml.j2
```

The sub-package MUST NOT import `luban_ci_mcp` (enforced by a test), so the deploy tool stays isolated from the server runtime.

### 3.2 `deploy.yaml` model

```yaml
apiVersion: luban/v1
app: luban-ci-mcp
image: {registry: harbor.luban.metasync.cc, namespace: luban-ci, name: luban-ci-mcp, tag: "0.1.0"}
gitops:
  repo: https://github.com/metasync/luban-ci-mcp-gitops.git
  path: deploy
  revision: {snd: develop, prd: main}
output: ../luban-ci-mcp-gitops          # -o/--output overrides
app_config:                             # → the base ConfigMap
  LUBAN_CI_MCP_TRANSPORT: streamable-http
  LUBAN_CI_MCP_PORT: "8000"
environments:
  snd:
    namespace: snd-luban-ci-mcp
    host: snd-luban-ci-mcp.apps.k8s.orb.local
    tag: 0.1.0
    replicas: 1
    app_config: {LUBAN_CI_MCP_OTEL_SERVICE_NAME: luban-ci-mcp-snd}
    sync: {automated: true, prune: true, selfHeal: true}
  prd:
    namespace: prd-luban-ci-mcp
    host: luban-ci-mcp.apps.metasync.cc
    tag: 0.1.0
    replicas: 2
    app_config: {LUBAN_CI_MCP_OTEL_SERVICE_NAME: luban-ci-mcp-prd}
    sync: {automated: false}
```

Loaded into a Pydantic model (`config.py`); missing/invalid → non-zero exit with a clear message.

### 3.3 Commands & exit codes

| Command | Behaviour | Exit |
|---|---|---|
| `render` | Render to `output`/`<gitops.path>` (creates dirs). Primitive. | 0 on success |
| `init` | Render; if the tree exists, refuse unless `-f/--force`. | 0 ok · non-zero if exists w/o `-f` |
| `diff` | Render to a temp dir; unified-diff against the existing tree; write nothing. | 0 if identical · non-zero if different |

Common flags: `-c/--config`, `-o/--output`, `-f/--force` (init), `--version`. No git operations.

### 3.4 Determinism

- Jinja2 rendered with a fixed context and `keep_trailing_newline=True`.
- Generated YAML emitted with a stable key order (`sort_keys=False` + template-controlled key order) and no timestamps/generated-by comments that vary.
- A test renders twice into two temp dirs and asserts byte-identical output.

### 3.5 Template & ArgoCD target

The template is the S1.5 tree, parameterized: `base/` from `app_config` + RBAC/HTTPRoute bodies; `overlays/<env>/` from each environment (namespace, host, tag, replicas, per-env `app_config`); `argocd/<env>-<app>.yaml` from `gitops.repo`/`gitops.path`/`revision`/`sync`. ArgoCD `spec.source.path = <gitops.path>/overlays/<env>`, `repoURL = gitops.repo`.

The template is committed as **part of the app code** inside the sub-package, so the skeleton is reviewable in-repo and versions with the CLI.

### 3.6 Repo integration

- The committed S1.5 `deploy/` tree moves into `src/luban_ci_mcp_deploy/templates/deploy/` (its content is the skeleton); the app repo's root `deploy/` is removed.
- No `.gitignore` change is needed — the rendered `deploy/` tree never lands in the app repo; its target is the app-gitops working directory (`-o/--output`, default `../luban-ci-mcp-gitops`).
- `Makefile` gains `gitops-init` / `gitops-diff` wrappers (`uv run deployer …`) so the suite-standard `make` verbs drive it.

## 4. Testing strategy

- **Config tests** — valid load; missing file, missing keys, bad types, zero environments each fail closed (AC-S1.6-004).
- **Render tests** — `kustomize build` the rendered tree per env (AC-S1.6-001); two renders byte-identical (AC-S1.6-008).
- **Command tests** — `init` existence guard + `-f` (AC-S1.6-002); `diff` clean vs. dirty + writes nothing (AC-S1.6-003); output precedence (AC-S1.6-005).
- **Artifact tests** — generated `Application`s target the app-gitops repo/path/revision/sync (AC-S1.6-006).
- **Isolation test** — `luban_ci_mcp_deploy` imports no `luban_ci_mcp` and reports its own version (AC-S1.6-007, FR-S1.6-010/011).
- **No-git test** — `render`/`init`/`diff` never shell out to `git` (AC-S1.6-009).

## 5. Rollout

1. Add the `luban_ci_mcp_deploy` sub-package + `[project.scripts]` `deployer` entry + `jinja2` dependency.
2. Port the S1.5 tree into `templates/deploy/`; implement `render`/`init`/`diff`.
3. Wire the `Makefile` `gitops-*` targets; remove the committed root `deploy/`.
4. Verify: render → `kustomize build`; `init`/`diff`/`-f`.
5. Docs + `CHANGELOG`; flip the stage status per the [status convention](../../../README.md#status-tracking).

## 6. Risks & mitigations

| Risk | Mitigation |
|---|---|
| `diff` is noisy / non-deterministic | Deterministic render (sorted keys, no timestamps) + a byte-identical re-render test. |
| The CLI drifts into the server runtime | Sub-package must not import `luban_ci_mcp`; enforced by a test. |
| Template and CLI version skew | Template is packaged data, versioned with the CLI. |
| The CLI drifts into git territory | The CLI has no git code path (no `subprocess` to `git`); asserted by a test. |
| Two "source of truth" trees (app vs. gitops) | App repo commits only `deploy.yaml` + the template; the rendered tree only lands in the app-gitops working dir; ArgoCD reads the gitops repo only. |
