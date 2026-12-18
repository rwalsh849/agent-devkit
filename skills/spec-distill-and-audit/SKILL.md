---
name: spec-distill-and-audit
description: Distill empirical code spikes, UI prototypes, experiment ledger runs, and historical PRs/issues into a clean-room spec/ architecture, maintain anti_specs and reopen_triggers, and execute the Cold Clean-Room Rebuild Audit.
---

# Evidence-Backed Spec Distillation & Clean-Room Audit (`spec-distill-and-audit`)

Execute the Two-Stroke SDD methodology defined in `standards/EVIDENCE_BACKED_SDD.md` using `core/spec_guard.py`.

---

## Step 1 — Gather Empirical Evidence & Historical Provenance (Stroke 1)

1. Inspect the repository's experiment ledger (`core/ledger_core.py`) to collect exact `run_id`s for promoted baselines, Pareto trade-offs, and `rejected_dead_end` experiments.
2. When distilling existing features retroactively, pull closed/merged GitHub issues and PRs (`gh issue list --state all`, `gh pr list --state merged`) so every capability and decision records `source_issues` and `source_prs`.
3. Never invent thresholds, tolerances, or evidence references from memory; anchor every claim to real measured runs or verified commits.

---

## Step 2 — Distill into the 5-Layer Clean-Room `spec/` (Stroke 2)

1. **Architecture (`spec/architecture/system_graph.json`):** Register nodes (`id`, `name`, `tier`, `purpose`, `depends_on`, `forbidden_deps`, `capabilities`) as an acyclic dependency DAG. Enforce architectural boundaries via `forbidden_deps`.
2. **Schemas (`spec/schemas/*.schema.json`):** Define strict JSON Schemas (`title`, `type`, `properties`) for all cross-node payloads.
3. **Capabilities (`spec/capabilities/CAP-*.md`):**
   - Separate physics, fail-closed invariants, and **Abstract Operator Affordances** from any concrete UI framework (React, DOM, CLI flags, Godot nodes).
   - Required frontmatter: `id`, `title`, `status`, `owner_node`, `tier`, `schemas`, `decisions`, `contracts`, `source_issues`, `source_prs`.
   - Required headings: `## Purpose & Physics`, `## Fail-Closed Invariants`, `## Abstract Operator Affordances`.
4. **Decisions & Anti-Specs (`spec/decisions/DEC-*.md`):**
   - Set `status` to one of `accepted`, `provisional_pending_field_test`, `superseded`, or `rejected`.
   - Populate non-empty `evidence_refs` (ledger `run_id`s) and falsifiable `reopen_triggers`.
   - Maintain explicit `anti_specs` for every rejected dead end or superseded heuristic (both in frontmatter and under `## Anti-Specs (Do Not Rebuild)`) so future agents never re-attempt failed experiments.
   - Required headings: `## Context & Evidence`, `## Decision`, `## Anti-Specs (Do Not Rebuild)`.
5. **Contracts (`spec/contracts/CONTRACT-*.md`):** Document stack-independent wire, safety, timing, and CLI invariants referenced by `CAP-*.md`.

---

## Step 3 — Validate & Compile Deterministic Indexes

Run `core/spec_guard.py` against the repository root:

```bash
python3 <devkit>/core/spec_guard.py --repo-root . --check --ledger-path <ledger.jsonl>
python3 <devkit>/core/spec_guard.py --repo-root . --compile-index
python3 <devkit>/core/spec_guard.py --repo-root . --check --check-index-fresh --ledger-path <ledger.jsonl>
python3 <devkit>/core/spec_guard.py --repo-root . --coverage-report --json
```

*(Omit `--ledger-path` only if the repository has no experiment ledger yet.)* Fix all validation errors fail-closed before proceeding.

---

## Step 4 — Cold Clean-Room Rebuild Audit

Because the authoring session already knows how `src/` and UI components work, it overlooks missing details in `spec/`. Run a **Cold Clean-Room Rebuild Audit**:

1. Spawn a fresh, read-only subagent with **strictly isolated context**:
   - **Allow reading ONLY `spec/`** (`spec/SPEC_INDEX.md`, `spec/architecture/`, `spec/schemas/`, `spec/capabilities/`, `spec/decisions/`, `spec/contracts/`).
   - **Forbid reading `src/`, `backend/`, `frontend/`, `scripts/`, `sim/`, or PR/git history.**
2. Prompt the cold subagent to produce:
   - A clean-room module design and edge-case test plan derived exclusively from `spec/`.
   - A numbered list of **every ambiguity, missing threshold, unstated fail-closed error condition, missing schema field, or leaked UI/framework assumption** that would block an engineer from rebuilding the subsystem cleanly.
3. Patch every discovered gap directly in `spec/` (never as a verbal caveat), re-run `--compile-index`, and verify `--check --check-index-fresh` exits `0`.
