# Deployer Changelog

All notable changes to the **`deployer`** CLI (`luban_ci_mcp_deploy`) are
documented here. This changelog tracks the deployer's own version, which is
**independent** of the `luban-ci-mcp` server version (see the server's
[`CHANGELOG.md`](../../CHANGELOG.md)); it is reported by `deployer --version`.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.1.0]

### Added

- Initial `deployer` CLI (`init`, `render`, `diff`) that generates the
  luban-ci-mcp GitOps deploy tree — `base/`, `overlays/<env>/`, and the ArgoCD
  `Application`s — from a committed `deploy.yaml` into the app-gitops working
  directory (`-o/--output`). Shipped as a self-contained sub-package with no
  dependency on the server runtime (S1.6, FR-S1.6-010/012).
