# Evidence-Backed (Two-Stroke) Spec-Driven Development

> Harness-agnostic clean-room specification standard enforced mechanically via `core/spec_guard.py` and audited via `skills/spec-distill-and-audit/SKILL.md`.

---

## 1. Core Philosophy: Why Two-Stroke SDD

Pure Spec-Driven Development (SDD) assumes you already know the right specification before writing code (`write spec -> generate code`). That assumption breaks down in empirical R&D, machine learning, robotics, hardware integration, and exploratory UI work where physics, latency budgets, failure modes, and operator workflows can only be discovered by running real experiments against real data. Conversely, leaving discovered invariants buried inside throwaway UI prototypes, scripts, or PR comments destroys institutional memory.

**Two-Stroke (Evidence-Backed) SDD** resolves both failure modes:

1. **Stroke 1 — Explore & Measure First:** Prototype spikes, run ablations against real inputs, and log every win, Pareto trade-off, and rejected dead end in the append-only experiment ledger (`core/ledger_core.py`, `standards/EXPERIMENT_LEDGER.md`).
2. **Stroke 2 — Distill & Lock into Clean-Room `spec/`:** Distill verified physics, fail-closed invariants, UI-agnostic capabilities, typed schemas, stack-independent contracts, and evidence-anchored architectural decisions (including explicit `anti_specs` and `reopen_triggers`) into `spec/`, verified mechanically by `core/spec_guard.py` and audited via a **Cold Clean-Room Rebuild Audit**.

Implementation code (`src/`, `frontend/`, `sim/`) may be refactored or regenerated at any time; `spec/` remains the stack-independent, UI-agnostic source of truth.

---

## 2. Five-Layer Clean-Room `spec/` Layout

```text
spec/
├── architecture/
│   └── system_graph.json          # Layer 1: Acyclic component DAG & forbidden dependency boundaries
├── schemas/
│   └── *.schema.json              # Layer 2: Typed JSON Schema contracts (title, type, properties)
├── capabilities/
│   └── CAP-*.md                   # Layer 3: UI-agnostic behavioral capabilities & operator affordances
├── decisions/
│   └── DEC-*.md                   # Layer 4: Evidence-backed ADRs, reopen_triggers & anti_specs
├── contracts/
│   └── CONTRACT-*.md              # Layer 5: Stack-independent wire, CLI, safety, or protocol contracts
├── spec_graph.json                # Compiled deterministic machine index (core/spec_guard.py --compile-index)
└── SPEC_INDEX.md                  # Compiled deterministic human index (core/spec_guard.py --compile-index)
```

---

## 3. Layer Contracts & YAML-Subset Frontmatter

`core/spec_guard.py` parses frontmatter using a strict, fail-closed pure-stdlib YAML-subset parser (flat `key: value` pairs, quoted/unquoted scalars, `[a, b]` inline lists, and `- item` block lists; no nested mappings, no tabs, no unclosed fences).

### Layer 1 — `spec/architecture/system_graph.json`
- JSON object containing a non-empty `nodes` list.
- Required fields per node:
  - `id` (unique non-empty string), `name` (non-empty string)
  - `tier` (allowlist: `core`, `domain`, `service`, `adapter`, `interface`, `runtime`, `infra`, `data`, `eval`, `tooling`)
  - `purpose` (non-empty string)
  - `depends_on` (list of node IDs), `forbidden_deps` (list of node IDs), `capabilities` (list of `CAP-*` IDs)
- Invariants: no dangling node IDs, no self-edges, no cycles in `depends_on`, no direct or transitive `depends_on` edge reaching any node in `forbidden_deps`, and symmetric `capabilities` links with `CAP-*.md` (`owner_node`).

### Layer 2 — `spec/schemas/*.schema.json`
- Valid finite JSON object (`NaN`/`Infinity` forbidden) with required `title` (non-empty string), `type` (non-empty string), and `properties` (JSON object).

### Layer 3 — `spec/capabilities/CAP-*.md`
- **Required frontmatter:** `id` (must match filename stem), `title`, `status`, `owner_node` (must exist in `system_graph.json`), `tier` (in tier allowlist), `schemas` (list of repo-relative schema paths), `decisions` (list of `DEC-*` IDs), `contracts` (list of repo-relative contract paths), `source_issues` (list of issue numbers/IDs), `source_prs` (list of PR numbers/IDs).
- **Required body headings:**
  - `## Purpose & Physics`
  - `## Fail-Closed Invariants`
  - `## Abstract Operator Affordances` *(describe operator intents and telemetry outputs without prescribing React/DOM/CLI widget frameworks)*
- All `schemas` and `contracts` paths MUST resolve strictly inside `--repo-root` (fail-closed path-traversal guard) and exist on disk.

### Layer 4 — `spec/decisions/DEC-*.md`
- **Required frontmatter:**
  - `id` (must match filename stem), `title`
  - `status` in `("accepted", "provisional_pending_field_test", "superseded", "rejected")`
  - `evidence_refs` (non-empty list of ledger `run_id` strings or verified artifact/run references; checked against `--ledger-path` when supplied)
  - `reopen_triggers` (non-empty list of concrete, falsifiable conditions that invalidate the decision)
  - `anti_specs` (list of explicitly rejected approaches/parameters that must NOT be rebuilt)
  - `capabilities` (list of `CAP-*` IDs, symmetric with `CAP.decisions`)
  - `source_issues`, `source_prs` (lists of issue/PR numbers/IDs)
- **Required body headings:**
  - `## Context & Evidence`
  - `## Decision`
  - `## Anti-Specs (Do Not Rebuild)`

### Layer 5 — `spec/contracts/` & Compiled Indexes
- Contracts (`CONTRACT-*.md` or structured contract specs referenced by `CAP-*.md`) define stack-independent protocol/safety/wire guarantees.
- `core/spec_guard.py --compile-index` deterministically generates `spec/spec_graph.json` and `spec/SPEC_INDEX.md`.
- `core/spec_guard.py --check-index-fresh` fails closed if either compiled index is missing or stale.

---

## 4. Historical Provenance & Coverage Reconstruction

When distilling an existing codebase retroactively into `spec/`, every `CAP-*.md` and `DEC-*.md` records `source_issues` and `source_prs` (positive integers or strings such as `[14, 27]` or `["#14"]`; numeric `#N` and `N` normalize identically). Use `core/spec_guard.py --coverage-report` to audit which historical issues and PRs have been captured in `spec/`.

---

## 5. Cold Clean-Room Rebuild Audit Protocol

Before treating a `spec/` layer as locked:
1. Run `python3 <devkit>/core/spec_guard.py --repo-root . --check --check-index-fresh` (plus `--ledger-path <path>` when an experiment ledger exists).
2. Dispatch a **cold subagent** with read access **strictly limited to `spec/`** (never `src/`, `frontend/`, `scripts/`, or prior conversation context).
3. Ask the cold subagent to design a clean-room implementation and test plan from `spec/` alone, listing every ambiguity, missing invariant, implicit threshold, or UI framework assumption.
4. Resolve every gap inside `spec/` (never in chat-only prose) and re-compile the index.
