# Agent Operational Guide (`agent-devkit`)

This repository is the shared, harness-agnostic foundation for agentic development across multiple projects. Keep this root guide crisp (`< 24,000` bytes).

## Core Standards

- **Rule 0 (Zero Hacks, Fail-Closed Defaults, Zero Shims):** [`standards/RULE0.md`](standards/RULE0.md) — enforced mechanically on this repo via `python3 core/rule0_guard.py --repo-root . --check --no-cache`.
- **Evidence-Backed (Two-Stroke) SDD:** [`standards/EVIDENCE_BACKED_SDD.md`](standards/EVIDENCE_BACKED_SDD.md) — validated via `core/spec_guard.py` and audited via `skills/spec-distill-and-audit/SKILL.md`.
- **GitHub Workflow, Clickable Links & Human Gates:** [`standards/GITHUB_WORKFLOW.md`](standards/GITHUB_WORKFLOW.md).
- **Proactive Audits ("Looking for Trouble"):** [`standards/LOOKING_FOR_TROUBLE.md`](standards/LOOKING_FOR_TROUBLE.md).
- **Parallel Work Queue & Rolling Integration Train:** [`standards/WORK_QUEUE_AND_TRAIN.md`](standards/WORK_QUEUE_AND_TRAIN.md).
- **Experiment Ledger & Golden Checkpoint Vault:** [`standards/EXPERIMENT_LEDGER.md`](standards/EXPERIMENT_LEDGER.md).
- **Long-Job Active Monitoring:** [`standards/LONG_JOB_MONITORING.md`](standards/LONG_JOB_MONITORING.md).

## Maintainer Invariants

1. **Pure Python Standard Library in `core/`:** Never introduce third-party runtime dependencies into `core/` so every CLI and hook starts in `0s` inside Git hooks, CI, and remote sandboxes.
2. **Zero Consumer-Repo Hardcoding:** Never branch on a specific consumer repository name inside `core/`, `standards/`, or `skills/`. Put legitimate behavioral differences behind typed fields in `.agents/devkit.json` (`core/config.py`) or per-repo extension plugins (`rule0.extra_checks_module`).
3. **Dual-Profile Regression Tests Required:** Every change to `core/` MUST pass both Profile A (single-package `src/`+`scripts/`) and Profile B (monorepo `backend/`+`frontend/` + worktree + Dependabot train) tests in `tests/`.
4. **Keep Root & Adapter `AGENTS.md` Under `24,000` Bytes:** Enforced by `core/rule0_guard.py`.
