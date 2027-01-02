# Documentation

This product uses **Spec-Driven Development (SDD)** and a documentation taxonomy aligned with `luban-ci`.

## Taxonomy

| Folder | Purpose |
|---|---|
| `spec/` | SDD artifacts: the constitution, the product spec, and one spec increment per delivery stage. |
| `architecture/` | System-level design: runtime topology, operation lifecycle, backend boundary, multi-cluster. |
| `concepts/` | Conceptual explanations: the governed surface, risk tiers, identity & tenancy, policy seam. |
| `guides/` | Task-oriented operation guides for humans (e.g. "promote an app to prod"). |
| `ops/runbooks/` | Day-2 operational runbooks (failures, recovery, incidents) — see the [runbook index](ops/runbooks/README.md). |
| `reference/` | Lookup material: tool catalog reference, configuration keys, environment variables. |

Folders are created as content is authored. This index is the source of truth for the intended structure.

## Spec-Driven Development

SDD treats the specification as the source of truth; implementation derives from it. We apply it at two levels:

1. **Product level** — `spec/constitution.md` (immutable principles) and `spec/product-spec.md` (scope, consumers, boundaries, architecture, delivery stages).
2. **Stage level** — one increment per delivery stage (`S0`, `S1`, `S1.5`, `S1.6`, `S2`, `S3`–`S7`) in its own folder under `spec/stages/<stage>/`, each using the full spec-kit flow:
   - `spec.md` — requirements and acceptance criteria (the "what" and "why").
   - `plan.md` — design and technical approach (the "how").
   - `tasks.md` — ordered, traceable task breakdown (each task references a spec requirement and carries a status; see *Status tracking*).

### Status tracking

Progress is tracked at two levels so any spec artifact answers "where are we at?" without reading the code.

**Task status** — every task row in a `tasks.md` carries a status marker:

| Marker | Status | Meaning |
|---|---|---|
| ⬜ | Todo | Not started. |
| 🚧 | Doing | Started, but the task's "Done when" condition does not yet hold. |
| ✅ | Done | The "Done when" condition holds and has been verified. |

A task is marked ✅ only when its "Done when" condition is actually satisfied — authoring an artifact is not enough when the condition requires it to run (e.g. an image that builds, a deploy that reports ready).

**Stage status** — the `Status:` field of every stage artifact (`spec` / `plan` / `tasks`) uses one lifecycle vocabulary:

| Status | Meaning |
|---|---|
| Proposed | Drafted for review; not yet approved to start. |
| In progress | Approved; implementation underway; at least one task is not ✅. |
| Implemented | Every task in `tasks.md` is ✅. |
| Verified | All acceptance criteria verified end to end in a real environment. |

**Product status** — product-level artifacts (`constitution.md`, `product-spec.md`) use `Proposed` → `Accepted`, meaning the artifact has been reviewed and adopted as the governing baseline. Delivery progress is tracked per stage, not here.

Each `tasks.md` carries a **Progress** rollup (per-milestone ✅ / total, plus the remaining tasks) so the outstanding work is visible at a glance.

### Contracts are first-class

Because this product *is* an interface, the tool catalog and all cross-boundary payloads are defined as versioned, machine-readable JSON Schemas in [`../shared/contracts/schemas/`](../shared/contracts/schemas/). Specs reference these schemas rather than restating them in prose, so the same contract source can later drive server tool registration, client stubs, and contract tests.

### Traceability rules

- Every task in a `tasks.md` MUST reference the spec requirement it satisfies.
- Every task in a `tasks.md` MUST carry a status marker, and every stage artifact's `Status:` field MUST use the stage lifecycle vocabulary (see *Status tracking*).
- Every tool in the catalog MUST declare a risk tier and map to a spec requirement.
- Any spec that would violate an article of the constitution MUST be rejected or the constitution formally amended first.
