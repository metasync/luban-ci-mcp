# Shared Contracts

Machine-readable contracts for `luban-ci-mcp`. These schemas are the **single source of truth** for the tool catalog and every payload that crosses a boundary of the server.

## Why these exist

Because `luban-ci-mcp` *is* an interface, its contracts are first-class artifacts. The same schemas are intended to drive later:

- server-side MCP tool registration,
- client / agent stubs,
- contract tests,
- the tool catalog reference in `docs/reference/`.

Specs in `docs/spec/` reference these schemas rather than restating them in prose.

## Schemas (`schemas/`)

| Schema | Describes |
|---|---|
| `tool-catalog.schema.json` | The catalog manifest: every tool/resource/prompt with its metadata (risk tier, idempotency, scoping, input/output schemas). |
| `tool-invocation.schema.json` | The request envelope for invoking a tool and the response envelope returned (including the `Operation` handle). |
| `operation.schema.json` | The asynchronous operation lifecycle object (handle, phase, steps, partial failure, links). |
| `identity-context.schema.json` | The authenticated caller's identity context (human or agent, roles, tenant grants, environments, on-behalf-of). |
| `audit-event.schema.json` | The audit record emitted for every invocation. |

## Conventions

- JSON Schema draft 2020-12.
- Enum-valued fields are defined as named `$defs` so they can be reused across schemas.
- Schemas are versioned alongside the product; breaking changes require a version bump and a migration note.
