# Deployer — Deployment Generator Guide

`deployer` is a small, self-contained CLI that ships with `luban-ci-mcp` and
generates the app's **GitOps deploy tree** from a single committed config file,
[`deploy.yaml`](../../deploy.yaml). Instead of hand-maintaining Kustomize
manifests, you edit config, re-render, and the tree is written into a separate
**app-gitops working directory** that ArgoCD reconciles.

It supersedes the S1.5 hand-written `deploy/` tree: the same Kustomize skeleton
is now a template rendered from config ([S1.6 spec](../spec/stages/s1.6-deploy-cli/spec.md)).

Key properties:

- **Config-driven & fail-closed** — unknown or missing keys, bad types, or zero
  environments abort with a clear message and exit code `2`.
- **Deterministic** — two renders of the same config are byte-for-byte identical
  (no timestamps; sorted iteration and sorted ConfigMap keys).
- **No git operations** — it only writes files. Committing/pushing the gitops
  repo is the operator's or CI's job.
- **Independent** — the sub-package `luban_ci_mcp_deploy` has its own version and
  does not import the server runtime (`luban_ci_mcp`).

## Mental model: two repos

- **app repo (this one)** — holds `deploy.yaml` (the source of truth) and the
  template, shipped as package data. It never contains the rendered manifests.
- **app-gitops repo** — holds the rendered tree (`base/`, `overlays/<env>/`,
  `argocd/<env>-<app>.yaml`). ArgoCD watches *this* repo. `deployer` writes into
  its **local working directory**, not into git.

```
app repo                          gitops working dir (e.g. ../luban-ci-mcp-gitops)
────────                          ──────────────────────────────────────────────
deploy.yaml  ── deployer init ──▶  deploy/
                                     ├── base/*.yaml
                                     ├── overlays/{snd,prd}/*.yaml
                                     └── argocd/{snd,prd}-luban-ci-mcp.yaml
```

`deploy` is `gitops.path`; the working dir is `output` / `-o` (see below).

## Install & invoke

`deployer` is installed as a console script:

```sh
uv run deployer --help              # from a checkout (uses the project venv)
deployer --help                     # if the package is installed
python -m luban_ci_mcp_deploy --help
```

## Commands

| Command | What it does | Writes? | Exit codes |
|---|---|---|---|
| `init` | Render the tree into the working dir; **refuse** if it already exists | yes | `0` ok · `1` exists (use `-f`) · `2` bad config |
| `render` | Render (or re-render) the tree in place — the primitive | yes | `0` · `2` |
| `diff` | Compare the existing tree against a fresh render | **no** | `0` identical · `1` differs or absent · `2` |

`diff` is what CI should gate on: it fails if the committed gitops tree drifts
from `deploy.yaml`.

### Options

Flags are accepted **before or after** the sub-command
(`deployer -c x.yaml init` and `deployer init -c x.yaml` are equivalent).

| Flag | Applies to | Meaning |
|---|---|---|
| `-c, --config PATH` | all | Config file to use (default: `./deploy.yaml`). |
| `-o, --output DIR` | all | App-gitops working directory; overrides `deploy.yaml:output`. |
| `-f, --force` | `init` | Overwrite an existing tree (otherwise `init` refuses). |
| `--version` | — | Print the `deployer` version. |

### Examples

```sh
uv run deployer init                             # generate into the configured output
uv run deployer init -f -o ../luban-ci-mcp-gitops # explicit dir, overwrite if present
uv run deployer render                            # re-render in place (idempotent)
uv run deployer diff -o ../luban-ci-mcp-gitops    # CI gate: fail on drift
uv run deployer --version
```

### Output location precedence

`-o/--output`  ➜  `deploy.yaml:output`  ➜  `../<app>-gitops` (default)

The tree root is always `<output>/<gitops.path>`, i.e. `…/deploy` by default.

## Generated tree

```
deploy/
├── base/
│   ├── kustomization.yaml      # namespace-agnostic base; applies app.kubernetes.io labels
│   ├── serviceaccount.yaml     # <app>-sa
│   ├── rbac.yaml               # Role/RoleBinding + ClusterRole <app>-read + ClusterRoleBinding (both renamed per env: see below)
│   ├── configmap.yaml          # <app>-config (from base app_config)
│   ├── deployment.yaml         # <app>-server (probes on /readyz + /healthz)
│   ├── service.yaml            # <app>-server :8000
│   └── httproute.yaml          # Gateway API HTTPRoute (hostname patched per env)
├── overlays/
│   ├── snd/
│   │   ├── namespace.yaml      # Namespace <env>.namespace
│   │   ├── configmap.yaml      # env app_config, merged over the base ConfigMap
│   │   └── kustomization.yaml  # namespace, image (digest/tag), replicas, hostname
│   └── prd/ …                  # same per env
└── argocd/
    ├── snd-<app>.yaml          # Application → overlays/snd (auto-sync when configured)
    └── prd-<app>.yaml          # Application → overlays/prd (manual by default)
```

Per env, the overlay sets the **namespace**, the **image** (an immutable
**digest** when one is pinned, else a tag), the **replica count**, and the
**HTTPRoute hostname**, and merges the env `app_config` over the
base ConfigMap. It also **renames the cluster-scoped read RBAC to
`<app>-read-<env>`** — both the `ClusterRole` and its `ClusterRoleBinding`, with
the binding's `roleRef` repointed at the renamed role. The name in `base/` is
deliberately shared (`<app>-read`); env-scoping it per overlay means each
environment owns its own cluster-scoped objects, so two Applications never
reconcile over a single object and ArgoCD reports no `SharedResourceWarning`.
`kustomize build deploy/overlays/<env>` produces the final manifests (this is
what `make deploy` applies).

## `deploy.yaml` reference

The committed [`deploy.yaml`](../../deploy.yaml) is the source of truth and
carries inline comments. Every mapping is strict (`extra="forbid"`): an unknown
key is an error.

### Top level

| Key | Type | Required | Default | Description |
|---|---|---|---|---|
| `apiVersion` | string | no | `luban/v1` | Schema tag (informational). |
| `app` | string | **yes** | — | Application name. Drives resource names (`<app>-server`, `<app>-config`, …) and the ArgoCD Application name (`<env>-<app>`). |
| `image` | mapping | **yes** | — | Container image coordinates (see below). |
| `gitops` | mapping | **yes** | — | Target gitops repo/tree (see below). |
| `output` | string | no | `../<app>-gitops` | App-gitops working directory. Overridden by `-o/--output`. |
| `app_config` | map<string,string> | no | `{}` | Base ConfigMap entries every environment inherits. |
| `environments` | map<string, Environment> | **yes** (≥1) | — | One entry per environment (e.g. `snd`, `prd`). |

### `image`

| Key | Type | Required | Default | Description |
|---|---|---|---|---|
| `registry` | string | **yes** | — | Registry host, e.g. `quay.io`. |
| `namespace` | string | **yes** | — | Registry namespace/project, e.g. `luban-ci`. |
| `name` | string | **yes** | — | Image name, e.g. `luban-ci-mcp`. |
| `tag` | string | no | `0.3.0` | Base/default image tag. Each environment can override it. |
| `digest` | string | no | — | Immutable digest (`sha256:` + 64 hex), captured from the pushed artifact (e.g. `make push-quay` prints it). When set, the render pins `repo@sha256:…` and the tag is unused. |

The repository reference is `registry/namespace/name` (the `image:` value used in
manifests, before the per-env digest/tag is applied).

### `gitops`

| Key | Type | Required | Default | Description |
|---|---|---|---|---|
| `repo` | string | **yes** | — | Git URL of the app-gitops repo that ArgoCD reconciles. |
| `path` | string | no | `deploy` | Tree root within the gitops repo (also the tree dir name in the working directory). |
| `revision` | map<string,string> | **yes** | — | Map of **environment → git ref** ArgoCD tracks (e.g. `snd: develop`, `prd: main`). Must contain an entry for **every** environment. |

### `environments.<env>`

| Key | Type | Required | Default | Description |
|---|---|---|---|---|
| `namespace` | string | **yes** | — | Target Kubernetes namespace (e.g. `snd-luban-ci-mcp`). |
| `host` | string | **yes** | — | Public hostname for the Gateway API `HTTPRoute`. |
| `tag` | string | **yes** | — | Image tag deployed to this environment (wins over `image.tag`). |
| `digest` | string | no | — | Immutable digest (`sha256:` + 64 hex) for this environment; wins over `image.digest`, and the tag. Promotion pins the exact bits the gate verified. |
| `replicas` | int | no | `1` | Replica count (must be ≥ 1). |
| `app_config` | map<string,string> | no | `{}` | ConfigMap entries merged **over** the base `app_config` for this env. |
| `secret_ref` | string | no | — | Name of a **pre-existing** Secret in the namespace whose keys are injected into the server as env vars (an optional `envFrom` secretRef). Carries out-of-band service credentials — e.g. the policy-center token (FR-S8-031) — so they never land in the ConfigMap or Git. The Secret is created separately and is never rendered. |
| `sync` | mapping | no | see below | ArgoCD sync policy for this env. |

### `environments.<env>.sync`

| Key | Type | Required | Default | Description |
|---|---|---|---|---|
| `automated` | bool | no | `false` | If `true`, ArgoCD auto-syncs this env. |
| `prune` | bool | no | `true` | Prune resources removed from git (only meaningful when `automated`). |
| `selfHeal` | bool | no | `true` | Revert in-cluster drift (only meaningful when `automated`). |

### Merge & override rules

- `app_config` (top level) → base ConfigMap; `environments.<env>.app_config` is
  merged over it **per key** (env wins).
- `image.tag` is the base tag; `environments.<env>.tag` is applied per env by the
  overlay's `images` transformer (env wins).
- `digest` (at either level) pins `repo@sha256:…` via the overlay's `images`
  transformer and wins over any tag; when no digest is set the env falls back to
  its tag.
- `environments.<env>.replicas` overrides the base replica count.
- `gitops.revision` must have an entry for every defined environment.

### Validation (fail closed → exit 2)

The loader rejects, with a clear message:

- a missing file, a non-mapping YAML document, or invalid YAML;
- **unknown keys anywhere** (`extra="forbid"`);
- missing required keys (`app`; `image.registry`/`namespace`/`name`;
  `gitops.repo`/`revision`; each environment's `namespace`/`host`/`tag`);
- `environments.<env>.replicas` `< 1`;
- a `digest` (at either level) that is not `sha256:` + 64 hex;
- zero environments;
- `gitops.revision` missing an environment.

## Make targets

The suite-consistent wrappers live in the [Makefile](../../Makefile) /
[Makefile.env](../../Makefile.env):

| Target | Runs |
|---|---|
| `make gitops-init` | `deployer -c deploy.yaml -o $(GITOPS_DIR) init` |
| `make gitops-render` | `deployer -c deploy.yaml -o $(GITOPS_DIR) render` |
| `make gitops-diff` | `deployer -c deploy.yaml -o $(GITOPS_DIR) diff` |
| `make deploy ENV=snd` | `kustomize build $(OVERLAY) \| kubectl apply -f -` |
| `make verify ENV=snd` | assert the env's resources exist |
| `make argocd-apply ENV=snd` | register the ArgoCD `Application` |

## Local cluster testing workflow

Use `deployer` for every release validation against the local k8s cluster so it
is continuously exercised against the most recent release:

```sh
# 1. Generate the tree from deploy.yaml
make gitops-init                                   # or: uv run deployer init

# 2. Apply the sandbox overlay to the local cluster
make deploy ENV=snd

# 3. Assert the resources exist and the pod is ready
make verify ENV=snd
kubectl -n snd-luban-ci-mcp get pods

# 4. Prove no drift between the cluster/gitops tree and deploy.yaml
uv run deployer diff -o $(GITOPS_DIR)              # expect: "no differences"
kubectl diff -f <(kustomize build $(OVERLAY))      # expect: empty

# 5. Exercise the running server
kubectl -n snd-luban-ci-mcp port-forward svc/luban-ci-mcp-server 18000:8000 &
curl -fsS localhost:18000/healthz && curl -fsS localhost:18000/readyz
```

To prove the **generated artifact** (not a stale manifest) drives the cluster,
delete a resource and re-apply the overlay:

```sh
kubectl -n snd-luban-ci-mcp delete deploy luban-ci-mcp-server
make deploy ENV=snd
kubectl -n snd-luban-ci-mcp rollout status deploy/luban-ci-mcp-server
```

## Troubleshooting

| Symptom | Fix |
|---|---|
| `error: config file not found: deploy.yaml` | Run from the repo root, or pass `-c PATH`. |
| `error: deploy tree already exists at …` | Use `-f/--force` to overwrite, or `diff` first to review. |
| `error: invalid deploy config in …` | Fix the reported key; unknown keys are rejected, so typos surface immediately. |
| `deployer diff` exits `1` | The gitops tree drifted from `deploy.yaml`; re-`render` (or `init -f`) and commit the gitops repo. |
| `deployer diff` exits `1` with "no existing deploy tree" | The tree hasn't been generated yet; run `init`. |

## Guarantees & non-goals

- Deterministic output; nothing time-dependent.
- No `git` and no shell-out (asserted by the test suite).
- It does **not** touch a cluster itself — it only writes files. Applying,
  syncing, and promoting are done by `make deploy`, `kubectl`, or ArgoCD.
