# Deployer Changelog

All notable changes to the **`deployer`** CLI (`luban_ci_mcp_deploy`) are
documented here. This changelog tracks the deployer's own version, which is
**independent** of the `luban-ci-mcp` server version (see the server's
[`CHANGELOG.md`](../../CHANGELOG.md)); it is reported by `deployer --version`.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Fixed

- **Environment-scoped read `ClusterRole`.** Each overlay now renames the
  read-only `ClusterRole` to `<app>-read-<env>` as well as its binding (and
  repoints the binding's `roleRef` at the renamed role). Both are cluster-scoped,
  so this gives `snd` and `prd` distinct objects and removes the ArgoCD
  `SharedResourceWarning` reported when one `ClusterRole` is rendered by two
  `Application`s.

## [0.1.0] - 2026-12-22

### Added

- Initial `deployer` CLI (`init`, `render`, `diff`) that generates the
  luban-ci-mcp GitOps deploy tree — `base/`, `overlays/<env>/`, and the ArgoCD
  `Application`s — from a committed `deploy.yaml` into the app-gitops working
  directory (`-o/--output`). Shipped as a self-contained sub-package with no
  dependency on the server runtime (S1.6, FR-S1.6-010/012).

### Fixed

- **Shared `ClusterRole`, environment-scoped binding.** The read-only
  `ClusterRole` (`<app>-read`) is shared across environments, but its
  `ClusterRoleBinding` is a single cluster-scoped object. Each overlay now
  renames the binding to `<app>-read-<env>` so `snd` and `prd` no longer render
  the same object with conflicting subjects (which made ArgoCD flap it).
- **`ignoreDifferences` for Gateway API `HTTPRoute`.** The generated ArgoCD
  `Application` now ignores the API-server-defaulted `HTTPRoute` reference fields
  (`parentRefs[].group/kind`, `rules[].backendRefs[].group/kind/weight`) so a live
  route is not reported as permanent drift.
