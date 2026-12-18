# agent-devkit

Shared, harness-agnostic standards, Open Agent Skills, pure-stdlib mechanical enforcement CLIs, and optional harness adapters for disciplined agentic software engineering.

## Why This Repo Exists

Projects using AI coding agents rapidly accumulate duplicated governance rules, AST guards, PR merge-train tooling, and session checklists that drift apart across repositories. `agent-devkit` extracts the ~80% that is domain-agnostic into one version-pinned repository while keeping each consumer repo's domain layer thin via `.agents/devkit.json` and an optional `scripts/rule0_repo_checks.py` plugin.

## Engineering Philosophy: Evidence-Backed (Two-Stroke) Spec-Driven Development

Pure Spec-Driven Development (SDD) assumes you already know the right specification before writing code (`write spec -> generate code`). That assumption breaks down in empirical R&D, machine learning, robotics, and exploratory UI work—where physical constraints, latency budgets, thresholds, and operator ergonomics only emerge by testing against real data and real hardware. Yet the opposite extreme—leaving hard-won discoveries buried inside throwaway UI prototypes, glue scripts, and PR threads—erodes institutional memory and invites agents to repeat failed experiments.

**Two-Stroke (Evidence-Backed) SDD** ([`standards/EVIDENCE_BACKED_SDD.md`](standards/EVIDENCE_BACKED_SDD.md)) resolves both failure modes:

1. **Stroke 1 — Explore & Measure First:** Spike prototypes against real data and record every baseline, ablation, Pareto trade-off, and rejected dead end in the append-only experiment ledger (`core/ledger_core.py`).
2. **Stroke 2 — Distill & Lock into Clean-Room `spec/`:** Distill verified behavior into a 5-layer, stack-independent, UI-agnostic `spec/` tree enforced mechanically by `core/spec_guard.py`:
   - `spec/architecture/system_graph.json`: acyclic component DAG with explicit `forbidden_deps` boundaries.
   - `spec/schemas/*.schema.json`: typed JSON Schema contracts.
   - `spec/capabilities/CAP-*.md`: UI-agnostic `CAP-*` capabilities (`## Purpose & Physics`, `## Fail-Closed Invariants`, `## Abstract Operator Affordances`).
   - `spec/decisions/DEC-*.md`: evidence-anchored `DEC-*` records tied to ledger `evidence_refs`, falsifiable `reopen_triggers`, and explicit `anti_specs` (`## Anti-Specs (Do Not Rebuild)`).
   - `spec/contracts/CONTRACT-*.md` + deterministic `spec/spec_graph.json` & `spec/SPEC_INDEX.md`: stack-independent `CONTRACT-*` boundaries and compiled traceability indexes.
   - **Cold Clean-Room Rebuild Audit** ([`skills/spec-distill-and-audit/SKILL.md`](skills/spec-distill-and-audit/SKILL.md)): dispatch a fresh subagent with read access *only* to `spec/` (never `src/` or UI code) to expose unstated invariants or framework leaks before locking the spec.

## Layout

- `core/` — Pure-stdlib Python `>= 3.12` engines (`config.py`, `hook_python.py`, `rule0_guard.py`, `spec_guard.py`, `ledger_core.py`, `work_queue.py`, `train_sweep.py`, `worktree_cleanup.py`, `session_bootstrap.py`).
- `standards/` — Harness-agnostic engineering policies (`RULE0.md`, `EVIDENCE_BACKED_SDD.md`, `GITHUB_WORKFLOW.md`, `LOOKING_FOR_TROUBLE.md`, `WORK_QUEUE_AND_TRAIN.md`, `EXPERIMENT_LEDGER.md`, `LONG_JOB_MONITORING.md`).
- `skills/` — Open Agent Skills (`SKILL.md` with YAML frontmatter, written in capability terms for any harness, including `skills/spec-distill-and-audit/`).
- `enforcement/` — Portable Git hooks (`pre-commit`, `pre-push`) and reusable GitHub Actions CI (`rule0-ci.yml`).
- `adapters/antigravity/` — Optional Antigravity plugin bundle, lifecycle hooks (`PreInvocation`/`PreToolUse`/`Stop`), Gemini-only policy, and `/swarm` Mode A orchestration.
- `examples/` — Reference `.agents/devkit.json` and repo-check plugins for both single-package (`examples/single-package/`) and monorepo (`examples/monorepo/`) profiles.
- `tests/` — Dual-profile unit test suite covering Profile A (`src/`+`scripts/`) and Profile B (`backend/`+`frontend/`+worktrees).

## Quick Verification

```bash
python3 core/rule0_guard.py --repo-root . --check --no-cache
python3 -m unittest discover -s tests -v
# In consumer repos adopting Clean-Room Spec-Driven Development:
python3 core/spec_guard.py --repo-root . --check --check-index-fresh
```

See [`HARNESS_INTEGRATION.md`](HARNESS_INTEGRATION.md) for mounting `agent-devkit` in Antigravity, Devin, Codex, Claude Code, Cursor, or CI.

## License

Licensed under the [Apache License, Version 2.0](LICENSE) (see also [`NOTICE`](NOTICE)).

`agent-devkit` is a general developer workflow and static-check toolkit provided on an **"AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND**, either express or implied. Users remain solely responsible for independently verifying any code, configurations, or systems in which it is used.
