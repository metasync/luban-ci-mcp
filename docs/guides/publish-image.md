# Publish the server image

`luban-ci-mcp` ships one container image — image name `luban-ci-mcp`, run as the
`luban-ci-mcp-server` Deployment — built from the [root `Dockerfile`](../../Dockerfile).
This guide covers how to build and publish it to the two registries the suite
uses, and how credentials are supplied.

All image coordinates come from [`Makefile.env`](../../Makefile.env) and can be
overridden per invocation.

## Registries

| Registry | Coordinates | Target | Credentials |
|---|---|---|---|
| **Quay** (default — referenced by the deploy tree) | `quay.io/luban-ci/luban-ci-mcp:<tag>` | `make push-quay` | `QUAY_USERNAME` / `QUAY_PASSWORD` (robot), else existing docker creds |
| **Harbor** (internal alternative) | `harbor.luban.metasync.cc/luban-ci/luban-ci-mcp:<tag>` | `make push-image` | `REGISTRY_USERNAME` / `REGISTRY_PASSWORD`, else existing docker creds |

The **deploy tree (`deploy.yaml`) references Quay** — `quay.io/luban-ci/luban-ci-mcp`
is public, so the cluster needs no `imagePullSecret` or in-cluster registry DNS.
Publish the tag the tree references before deploying. Harbor remains available as
an internal alternative (the suite's workloads such as `dagster-gateway` live
there); publish to it with `make push-image`.

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `REGISTRY_SERVER` | `harbor.luban.metasync.cc` | Harbor registry host. |
| `REGISTRY_NAMESPACE` | `luban-ci` | Harbor org/repo namespace. |
| `IMAGE_NAME` | `luban-ci-mcp` | Image repository name. |
| `VERSION` | `0.1.0` | Base version. |
| `IMAGE_TAG` | `$(VERSION)` | Tag applied to the built image. |
| `IMAGE` | `$(REGISTRY_SERVER)/$(REGISTRY_NAMESPACE)/$(IMAGE_NAME):$(IMAGE_TAG)` | Harbor image reference. |
| `PLATFORM` | `linux/amd64` | Build platform (override for local `linux/arm64`). |
| `QUAY_REGISTRY_SERVER` | `quay.io` | Quay registry host. |
| `QUAY_REGISTRY_NAMESPACE` | `luban-ci` | Quay organization. |
| `QUAY_IMAGE` | `$(QUAY_REGISTRY_SERVER)/$(QUAY_REGISTRY_NAMESPACE)/$(IMAGE_NAME):$(IMAGE_TAG)` | Quay image reference. |

`push-image` and `push-quay` both build for `$(PLATFORM)` (`linux/amd64` by
default — the suite default).

## Publish to Quay (default, public)

`push-quay` is idempotent: if the tag already exists on Quay it skips the build
and push, so re-running is safe.

```sh
QUAY_USERNAME=luban-ci+luban \
QUAY_PASSWORD=<robot-token> \
make push-quay IMAGE_TAG=0.1.0
```

If `QUAY_USERNAME`/`QUAY_PASSWORD` are not set, the target falls back to the
existing docker credentials; if none are usable the push fails with
`unauthorized`.

## Publish to Harbor (internal alternative)

```sh
make push-image IMAGE_TAG=0.1.0
# build-image → login (REGISTRY_USERNAME/PASSWORD if set) → docker push
```

### Credentials

The Quay push authenticates as a **robot account**, the same account the
`luban-ci` CI uses (`QUAY_USERNAME=your_org+robot`). The credentials live in the
`luban-ci` repo — admin in `luban-ci/secrets/quay.env` and the bot
(`luban-ci+luban`) alongside it — and are materialized into the `quay-creds`
Secret in the `luban-ci` namespace for in-cluster use.

### Repository visibility & permissions

A robot can only push to a repository it has **Write** on. In the `luban-ci`
organization every published repo is **public**; a freshly auto-created repo
(created by the first push of a *new* image name) defaults to **private**, and
the robot then gets `unauthorized: access to the requested resource is not
authorized`. If you hit that, in the Quay UI open the repo's **Settings** and:

1. set **Repository Visibility** to **Public**, and
2. add robot `luban` (owner `luban-ci`) — or its team — with role **Write**.

## Verify

```sh
docker manifest inspect quay.io/luban-ci/luban-ci-mcp:0.1.0
docker manifest inspect harbor.luban.metasync.cc/luban-ci/luban-ci-mcp:0.1.0
```

## Related

- [Deployer guide](deployer.md) — the GitOps overlays that reference the image.
- [`Makefile`](../../Makefile) / [`Makefile.env`](../../Makefile.env) — target and
  variable definitions.
