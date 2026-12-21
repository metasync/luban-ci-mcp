# Spec — S1.6 Deployment Generator (`deployer` CLI)

- **Version:** 0.1.0
- **Stage:** S1.6
- **Status:** Verified
- **Constitution:** [../constitution.md](../../constitution.md)
- **Product spec:** [../product-spec.md](../../product-spec.md)
- **Predecessor:** [S1.5 spec](../s1.5-gitops-deployment/spec.md) — Verified (**superseded** by this stage's delivery model)

## 1. Stage goal

Replace the hand-maintained `deploy/` tree with a **config-driven generator**: a
`deployer` CLI — shipped with `luban-ci-mcp` — that renders the GitOps deployment
tree from a committed `deploy.yaml` and emits it into a separate **app-gitops repository**
that ArgoCD reconciles.

The app repo commits the `deploy.yaml` **and the deploy template** (as part of the app code);
the rendered `deploy/` tree is a generated artifact that never lives in the app repo — its
output target is the app-gitops working directory. The CLI is a self-contained, independently
versioned sub-package scoped to **this product** (it is not a suite-wide tool).

The CLI writes the tree only; it does **not** commit or push. The app-gitops repository is
tracked separately, so committing/pushing it from the app repo is out of scope.

This stage adds **no product capability** — it changes *how the deployment is produced and
where it is stored* (Art. III).

## 2. In scope

- A `deployer` CLI (console script) with `init`, `diff`, and `render`.
- A committed `deploy.yaml` config (default), overridable with `-c/--config`.
- A deploy **template** committed as part of the app code (inside the CLI sub-package) describing the Kustomize skeleton.
- Deterministic rendering, an existence guard with `-f/--force`, and a `diff` sub-command.
- Output into the **app-gitops working directory** (`-o/--output`, or `deploy.yaml:output`).
- ArgoCD `Application`s that point at the app-gitops repository.
- A CLI version independent of the `luban-ci-mcp` server version.

## 3. Out of scope

- Any new MCP tool, resource, or capability (delivery only; Art. III).
- Changes to the S0/S1 read/write behavior or contracts.
- Running/wiring a real ArgoCD instance (the app-gitops repo is the contract boundary).
- **Git operations** — the CLI never commits or pushes; the app-gitops repo is tracked separately.
- A hosted service — the CLI is a local developer/CI tool.
- Generalizing or sharing the CLI across other Luban products — this is a **`luban-ci-mcp`-scoped** tool.

## 4. Requirements

### 4.1 CLI package & versioning

- **FR-S1.6-010** Provide a `deployer` console script backed by a self-contained sub-package `src/luban_ci_mcp_deploy/`, with **no dependency on the server runtime** (`luban_ci_mcp`), keeping the deploy tool isolated from the server.
- **FR-S1.6-011** The CLI version is **independent** of the server version: its own `__version__` (and changelog), reported by `deployer --version`, and NOT derived from `luban_ci_mcp.__version__`.
- **FR-S1.6-012** The deploy template MUST be committed as **part of the app code**, shipped as package data inside the sub-package, so the skeleton is reviewable in-repo, versions with the CLI, and the CLI works when installed.

### 4.2 Configuration

- **FR-S1.6-020** The CLI reads a YAML config. `-c/--config PATH` selects the file; the default is `deploy.yaml`; if the resolved file does **not exist**, the CLI errors out with a non-zero exit and a clear message.
- **FR-S1.6-021** `deploy.yaml` declares: the app name; the image (`registry`/`namespace`/`name`/`tag`); the GitOps repo (`repo`, in-repo `path`, per-env `targetRevision`); the `output` location; a base `app_config` map; and one block per **environment** (`namespace`, `host`, `tag`, `replicas`, per-env `app_config`, `sync` policy).
- **FR-S1.6-022** The config is validated (required keys, types, at least one environment) and fails **closed** on unknown/missing/invalid values (Art. VII, Art. VIII).

### 4.3 Commands

- **FR-S1.6-030** `init` renders the template from the config into the output directory. If the target deploy tree already exists, `init` **errors out** with a non-zero exit unless `-f/--force` is given.
- **FR-S1.6-031** `-f/--force` overwrites an existing deploy tree.
- **FR-S1.6-032** `diff` compares the existing deploy tree against the freshly rendered tree and reports the differences **without writing anything**; it exits non-zero when they differ.
- **FR-S1.6-033** `render` writes the rendered tree to the output directory — the primitive `init` and `diff` build on.
- **FR-S1.6-035** Rendering MUST be **deterministic** (stable key ordering, no timestamps) so that `diff` is meaningful and re-rendering is a no-op.

### 4.4 Output location

- **FR-S1.6-040** The output target is the **app-gitops working directory**; the CLI writes the `deploy/` tree inside it. Precedence: `-o/--output DIR` > `deploy.yaml:output` > a documented default (`../<app>-gitops`).
- **FR-S1.6-041** If the output directory does not exist, `render`/`init` create it. The CLI treats it as a plain directory — it performs no git operations.

### 4.5 Generated artifacts

- **FR-S1.6-050** The generated `deploy/` tree MUST reproduce the S1.5 Kustomize skeleton — a `base/` (ServiceAccount, RBAC, ConfigMap, Deployment, Service, HTTPRoute, `labels` transformer) plus per-env `overlays/<env>/` (namespace, host, image tag, replicas) — parameterized from `deploy.yaml`.
- **FR-S1.6-051** The generated ArgoCD `Application`s MUST target the **app-gitops repo** (`spec.source.repoURL = gitops.repo`) with `spec.source.path = <gitops.path>/overlays/<env>`, `targetRevision` per env, and the env `sync` policy (`snd` automated, `prd` manual by default).

### 4.6 Integration & docs

- **FR-S1.6-060** The repo's `Makefile` MUST expose the generator (e.g. `make gitops-init` / `make gitops-diff`) so the suite-standard `make` workflow drives it.
- **FR-S1.6-061** Document the CLI (usage, `deploy.yaml` reference, the app-repo-vs-gitops-repo split) and record the change in `CHANGELOG.md`.

## 5. Acceptance criteria

- **AC-S1.6-001** `deployer init` with a valid `deploy.yaml` produces a tree that `kustomize build deploy/overlays/<env>` renders for every configured environment.
- **AC-S1.6-002** `init` exits non-zero when the output already exists; `-f/--force` overwrites it successfully.
- **AC-S1.6-003** `diff` exits 0 on a freshly generated tree and non-zero after a config change — and writes nothing in either case.
- **AC-S1.6-004** A missing config (`-c missing.yaml`, or no default `deploy.yaml`) exits non-zero with a clear error.
- **AC-S1.6-005** `-o/--output` overrides the configured output; `deploy.yaml:output` is honored when `-o` is absent.
- **AC-S1.6-006** Generated ArgoCD `Application`s point at the app-gitops repo with `path = <gitops.path>/overlays/<env>` and the correct per-env `targetRevision`/sync policy.
- **AC-S1.6-007** `deployer --version` reports a version independent of `luban-ci-mcp-server --version`.
- **AC-S1.6-008** Two consecutive renders are byte-identical (deterministic).
- **AC-S1.6-009** The CLI performs **no git operations** — `render`/`init`/`diff` never invoke `git`.

## 6. Constitution compliance

| Article | How S1.6 honors it | Requirements |
|---|---|---|
| I — One governed surface | No MCP surface change; a build-time tool only | (scope §3) |
| II — Platform is authz source of truth | No auth logic added; deployment only | (scope §3) |
| III — Trigger and observe only | The server is untouched; the generator is external tooling | (scope §3) |
| V — Least privilege | Generated RBAC stays least-privilege (carried from S1.5) | FR-S1.6-050 |
| VII — Versioned contracts | `deploy.yaml` is schema-validated; the CLI/template are independently versioned | FR-S1.6-011/022 |
| VIII — Safe by default | Config is validated and fails closed; no free-form baked into the tree | FR-S1.6-022 |
| IX/X — Auditable / risk-tiered | Unchanged by this stage | (scope §3) |

## 7. Assumptions & dependencies

- `kustomize` available locally (for verification).
- The suite's GitOps conventions (`<app>-gitops` repo, `<env>-<project>` naming, Gateway API `HTTPRoute`) as captured in the [S1.5 plan](../s1.5-gitops-deployment/plan.md).
- A separate app-gitops git working directory; the tree is committed there by the operator/CI, **not** by this CLI.
- A templating dependency (`jinja2`) is acceptable for the sub-package.

## 8. Resolved decisions

1. **Generated output lives in the app-gitops repo.** `deploy.yaml` (committed in the app repo) is the source of truth; the CLI renders the `deploy/` tree into the app-gitops working directory (`-o/--output`), which is committed to a **separate** GitOps repo that ArgoCD reads. The app repo holds only `deploy.yaml` + the template — never the rendered tree. This **supersedes** S1.5 §8.2 (in-repo committed `deploy/`) and revises the ArgoCD `spec.source.repoURL` to the app-gitops repo.
2. **Product-scoped, independently versioned CLI.** The CLI ships as the `deployer` console script over `src/luban_ci_mcp_deploy/` (import namespace kept qualified to avoid squatting a generic top-level package) with its own version/changelog and no server-runtime dependency. It is a `luban-ci-mcp` tool, **not** a suite-wide generator.
3. **Template committed as app code.** The deploy skeleton lives in the sub-package (`src/luban_ci_mcp_deploy/templates/deploy/`) and is committed in the repo; the S1.5 `deploy/` tree is relocated there and its root copy removed. No `.gitignore` entry is needed — the rendered tree only ever lands in the app-gitops working directory.
4. **No git operations.** The CLI only writes the tree; it never runs `git`. The app-gitops repo is tracked separately, so committing/pushing is left to the operator/CI. (An earlier `publish` verb was dropped for this reason.)
5. **Default output location.** `../<app>-gitops` when neither `-o/--output` nor `deploy.yaml:output` is set (documented, overridable).
