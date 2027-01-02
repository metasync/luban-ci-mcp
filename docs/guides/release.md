# Validate and release a change

The release gate is one **host-agnostic** command that must pass before a change
leaves the app repo:

```sh
make check        # lint + tests + GitOps drift
```

`make check` is a thin composition of the same targets a developer runs, so it
cannot drift from local, and it **exits non-zero as soon as any gate fails**:

| Gate | Runs | Fails when |
|---|---|---|
| **Lint** | `make lint` (`ruff check src tests`) | a lint error is present |
| **Tests** | `make test` (`pytest`, including the contract tests) | any test fails |
| **GitOps drift** | `make gitops-diff` (`deployer diff`) | the committed GitOps tree differs from a fresh render (exit `1`) or the render errors (exit `2`) |

The **drift gate** is the one that catches a **hand-edit of the GitOps tree**, or
a `deploy.yaml` change without a re-render — the documented `deployer diff`
contract (`0` identical · `1` differs · `2` error); see the
[deployer guide](deployer.md#L54-L61).

## Why it is host-agnostic

The suite's CI is **Argo-native** — a GitHub org webhook → Argo Events →
Argo Workflows (kpack) — and runs **no** test gate. `luban-ci-mcp` builds through
its own `Dockerfile`, so nothing automated gates this repo today. `make check` is
therefore defined as a **repo-local** gate that runs anywhere, with **no** GitHub
Actions / GitLab CI / Jenkins config. Wiring a gate step into the Argo pipeline is
a separate cross-repo `luban-ci` change, tracked as an S8 follow-up
([S8 spec §11](../spec/stages/s8-production-hardening/spec.md)).

## Enforce it locally

A gate is only as good as how often it runs. Point git at the committed hooks so
`pre-push` runs `make check` (once per clone):

```sh
make hooks        # git config core.hooksPath .githooks
```

A failing gate then **blocks the push**.

## Release procedure

1. **Validate** — `make check` must pass on a clean tree.
2. **Publish** the image — see the [publish-image guide](publish-image.md).
3. **Promote** — re-render the GitOps tree and promote to the target environment —
   see the [deployer guide](deployer.md) and the
   [promote-to-prod guide](promote-to-prod.md).

Each step references the gate-verified artifact, so what is promoted is what was
checked.

## Related

- [Deployer guide](deployer.md) — the GitOps overlays the drift gate compares.
- [Publish-image guide](publish-image.md) — building and pushing the image.
- [`Makefile`](../../Makefile) — the `check` / `hooks` targets.
