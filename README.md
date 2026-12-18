# luban-ci-mcp

A governed [Model Context Protocol](https://modelcontextprotocol.io) server that exposes **Luban CI operations** as a single capability surface for both human operators and autonomous AIOps agents.

- **Repository / product name:** `luban-ci-mcp`
- **Deployed service name:** `luban-ci-mcp-server`
- **Status:** S0 (Foundations) **verified** — all 31 tasks done; the server deploys and reports ready in a cluster ([S0 tasks](docs/spec/stages/s0-foundations.tasks.md)). S1 (Read-only) is **implemented** — all 30 tasks done; live acceptance passed all seven read surfaces against the `orbstack` dev cluster ([S1 tasks](docs/spec/stages/s1-read-only.tasks.md)).

## What it is

`luban-ci-mcp` is a **trigger + observer** for Luban CI. It translates MCP tool calls into the operations that Luban CI already supports — submitting Argo `WorkflowTemplate`s, reading their status, and reusing the CI webhook/dispatcher path — while enforcing identity, tenancy, and audit at the edge.

It does **not** provision resources, mutate Git repositories, or re-implement orchestration. That responsibility stays with Luban CI (`luban-ci`), whose workflows remain the actual operator.

## What it is not

- Not a general-purpose `kubectl` / shell gateway.
- Not a replacement for Argo Workflows, ArgoCD, or the `luban-provisioner` CLI.
- Not coupled to the Luban AIOps platform — AIOps connects to it as one MCP client among others.

## Repository layout

```
luban-ci-mcp/
├── docs/                     # design docs + SDD specifications
│   ├── architecture/         # system design, operation lifecycle, backend boundary
│   ├── concepts/             # governed surface, risk tiers, identity & tenancy
│   ├── guides/               # operation / usage guides (human + agent)
│   ├── ops/runbooks/         # day-2 operational runbooks
│   ├── reference/            # tool catalog reference, configuration keys
│   └── spec/                 # Spec-Driven Development artifacts
├── shared/contracts/schemas/ # machine-readable contracts (tool catalog, operation, identity, audit)
├── src/                      # server implementation
└── tests/                    # tests
```

## Where to start

1. [docs/spec/constitution.md](docs/spec/constitution.md) — the non-negotiable principles every stage must honor.
2. [docs/spec/product-spec.md](docs/spec/product-spec.md) — scope, consumers, boundaries, architecture, and delivery stages.
3. [shared/contracts/schemas/](shared/contracts/schemas/) — the machine-readable contracts that back the spec.

## Relationship to neighbouring products

| Product | Relationship |
|---|---|
| `luban-ci` | The operator. `luban-ci-mcp` triggers and observes its workflows. |
| `luban-aiops` | A consumer. Its agent runtime reaches `luban-ci-mcp` through the AIOps tool-gateway / mcp-broker, subject to its policy layer. |
| `dbt-dagsterizer`, `dagster-gateway` | Downstream of code-location operations; not directly integrated. |
