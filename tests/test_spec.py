"""Unit tests for rule0.spec (5-layer Spec-Driven Iterative Development / SDID validator & index compiler)."""

from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest

from rule0.ledger import upsert_experiment_run
from rule0.spec import (
    SpecGuardError,
    check_index_fresh,
    compile_index,
    main as spec_guard_main,
    parse_yaml_subset_frontmatter,
    validate_spec,
)


def _write_valid_spec_fixture(root: Path, *, with_ledger: bool = True) -> Path:
    """Create a complete, valid 5-layer spec/ tree (plus optional JSONL ledger) under root."""
    spec = root / "spec"
    (spec / "architecture").mkdir(parents=True)
    (spec / "schemas").mkdir(parents=True)
    (spec / "capabilities").mkdir(parents=True)
    (spec / "decisions").mkdir(parents=True)
    (spec / "contracts").mkdir(parents=True)

    (spec / "architecture" / "system_graph.json").write_text(
        json.dumps(
            {
                "nodes": [
                    {
                        "id": "core_kernel",
                        "name": "Core Kernel",
                        "tier": "core",
                        "purpose": "Deterministic core state machine",
                        "depends_on": [],
                        "forbidden_deps": ["edge_adapter"],
                        "capabilities": ["CAP-001"],
                    },
                    {
                        "id": "edge_adapter",
                        "name": "Edge Adapter",
                        "tier": "adapter",
                        "purpose": "External transport adapter",
                        "depends_on": ["core_kernel"],
                        "forbidden_deps": [],
                        "capabilities": [],
                    },
                ]
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    (spec / "schemas" / "telemetry.schema.json").write_text(
        json.dumps(
            {
                "title": "TelemetryPayload",
                "type": "object",
                "properties": {
                    "timestamp_ms": {"type": "integer"},
                    "healthy": {"type": "boolean"},
                },
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    (spec / "contracts" / "CONTRACT-001.md").write_text(
        "# Watchdog Timing Contract\n\nFail closed after 500 ms stale telemetry.\n",
        encoding="utf-8",
    )

    (spec / "capabilities" / "CAP-001.md").write_text(
        "---\n"
        "id: CAP-001\n"
        'title: "Fail-Closed Watchdog Supervisor"\n'
        "status: active\n"
        "owner_node: core_kernel\n"
        "tier: core\n"
        "schemas: [spec/schemas/telemetry.schema.json]\n"
        "decisions:\n"
        "  - DEC-001\n"
        "  - DEC-002\n"
        "contracts:\n"
        "  - spec/contracts/CONTRACT-001.md\n"
        "source_issues: [12, '#15']\n"
        "source_prs: [21]\n"
        "---\n\n"
        "## Purpose & Physics\n\n"
        "Enforce deterministic hold when telemetry age exceeds 500 ms.\n\n"
        "## Fail-Closed Invariants\n\n"
        "Missing or corrupt telemetry triggers safe hold immediately.\n\n"
        "## Abstract Operator Affordances\n\n"
        "Expose active state, age_ms, and override reset intent.\n",
        encoding="utf-8",
    )

    (spec / "decisions" / "DEC-001.md").write_text(
        "---\n"
        "id: DEC-001\n"
        "title: Fixed 500ms Watchdog Timeout\n"
        "status: accepted\n"
        "evidence_refs: [run-watchdog-01]\n"
        "reopen_triggers:\n"
        '  - "Link jitter P99 exceeds 420 ms in field logs"\n'
        "anti_specs:\n"
        '  - "Do not auto-extend timeout dynamically under packet loss"\n'
        "capabilities: [CAP-001]\n"
        "source_issues: ['#12', 18]\n"
        "source_prs: [21, 25]\n"
        "---\n\n"
        "## Context & Evidence\n\n"
        "Measured across `run-watchdog-01`.\n\n"
        "## Decision\n\n"
        "Lock watchdog threshold at 500 ms.\n\n"
        "## Anti-Specs (Do Not Rebuild)\n\n"
        "- Adaptive timeout scaling on dropped packets.\n",
        encoding="utf-8",
    )

    (spec / "decisions" / "DEC-002.md").write_text(
        "---\n"
        "id: DEC-002\n"
        "title: Reject Median Smoothing on Watchdog Timestamp\n"
        "status: rejected\n"
        "evidence_refs:\n"
        "  - run-median-deadend\n"
        "reopen_triggers:\n"
        '  - "Hardware clock skew exceeds 50 ms"\n'
        "anti_specs:\n"
        '  - "Median-filtered telemetry timestamps hide stall onset by 300 ms"\n'
        "capabilities: [CAP-001]\n"
        "source_issues: [18]\n"
        "source_prs: [25]\n"
        "---\n\n"
        "## Context & Evidence\n\n"
        "Rejected after `run-median-deadend`.\n\n"
        "## Decision\n\n"
        "Rejected; use raw monotonic delta.\n\n"
        "## Anti-Specs (Do Not Rebuild)\n\n"
        "- Do not smooth telemetry age timestamps.\n",
        encoding="utf-8",
    )

    ledger = root / "experiments" / "ledger.jsonl"
    if with_ledger:
        upsert_experiment_run(
            {"run_id": "run-watchdog-01", "status": "promoted", "metrics": {"false_trip": 0.0}},
            ledger_path=ledger,
        )
        upsert_experiment_run(
            {"run_id": "run-median-deadend", "status": "rejected_dead_end", "metrics": {"delay_ms": 300}},
            ledger_path=ledger,
        )
    return ledger


def _run_cli(argv: list[str]) -> tuple[int, str]:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = spec_guard_main(argv)
    return rc, buf.getvalue()


class TestSpecGuard(unittest.TestCase):
    def test_valid_spec_compile_freshness_ledger_and_coverage_pass(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ledger = _write_valid_spec_fixture(root, with_ledger=True)

            rc_check, out_check = _run_cli(
                [
                    "--repo-root",
                    str(root),
                    "--check",
                    "--ledger-path",
                    str(ledger),
                    "--json",
                ]
            )
            self.assertEqual(rc_check, 0, out_check)
            payload = json.loads(out_check)
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["check"]["counts"]["capabilities"], 1)
            self.assertEqual(payload["check"]["counts"]["decisions"], 2)

            rc_comp, out_comp = _run_cli(["--repo-root", str(root), "--compile-index", "--json"])
            self.assertEqual(rc_comp, 0, out_comp)
            self.assertTrue((root / "spec" / "spec_graph.json").is_file())
            self.assertTrue((root / "spec" / "SPEC_INDEX.md").is_file())

            rc_fresh, out_fresh = _run_cli(
                [
                    "--repo-root",
                    str(root),
                    "--check-index-fresh",
                    "--ledger-path",
                    str(ledger),
                    "--json",
                ]
            )
            self.assertEqual(rc_fresh, 0, out_fresh)
            self.assertTrue(json.loads(out_fresh)["check_index_fresh"]["ok"])

            rc_cov, out_cov = _run_cli(["--repo-root", str(root), "--coverage-report", "--json"])
            self.assertEqual(rc_cov, 0, out_cov)
            cov = json.loads(out_cov)["coverage_report"]
            self.assertEqual(cov["source_issues"], ["12", "15", "18"])
            self.assertEqual(cov["source_prs"], ["21", "25"])
            self.assertEqual(cov["issue_count"], 3)
            self.assertEqual(cov["pr_count"], 2)

    def test_stale_or_missing_index_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_valid_spec_fixture(root)

            # Missing index fails closed
            missing_res = check_index_fresh(root)
            self.assertFalse(missing_res["ok"])
            self.assertEqual(len(missing_res["stale_files"]), 2)

            # Compile then tamper with SPEC_INDEX.md
            self.assertTrue(compile_index(root)["ok"])
            self.assertTrue(check_index_fresh(root)["ok"])

            index_md = root / "spec" / "SPEC_INDEX.md"
            index_md.write_text(index_md.read_text(encoding="utf-8") + "\n<!-- stale -->\n", encoding="utf-8")
            rc, out = _run_cli(["--repo-root", str(root), "--check-index-fresh", "--json"])
            self.assertEqual(rc, 1)
            self.assertIn("spec/SPEC_INDEX.md", json.loads(out)["check_index_fresh"]["stale_files"])

    def test_dangling_refs_and_path_traversal_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_valid_spec_fixture(root)
            outside = root.parent / f"{root.name}_outside.schema.json"
            outside.write_text('{"title":"X","type":"object","properties":{}}', encoding="utf-8")
            try:
                cap_path = root / "spec" / "capabilities" / "CAP-001.md"
                cap_text = cap_path.read_text(encoding="utf-8")
                bad_cap = (
                    cap_text.replace("owner_node: core_kernel", "owner_node: ghost_node")
                    .replace("spec/schemas/telemetry.schema.json", f"../{outside.name}")
                    .replace("spec/contracts/CONTRACT-001.md", "spec/contracts/MISSING.md")
                    .replace("  - DEC-002\n", "  - DEC-002\n  - DEC-999\n")
                )
                cap_path.write_text(bad_cap, encoding="utf-8")

                res = validate_spec(root)
                self.assertFalse(res["ok"])
                joined = "\n".join(res["errors"])
                self.assertIn("ghost_node", joined)
                self.assertIn("escapes repo_root", joined)
                self.assertIn("MISSING.md", joined)
                self.assertIn("DEC-999", joined)
            finally:
                if outside.exists():
                    outside.unlink()

    def test_asymmetric_graph_links_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_valid_spec_fixture(root)
            dec_path = root / "spec" / "decisions" / "DEC-002.md"
            dec_path.write_text(
                dec_path.read_text(encoding="utf-8").replace("capabilities: [CAP-001]", "capabilities: []"),
                encoding="utf-8",
            )
            res = validate_spec(root)
            self.assertFalse(res["ok"])
            self.assertIn("omits 'CAP-001'", "\n".join(res["errors"]))

    def test_empty_reopen_triggers_and_empty_evidence_refs_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_valid_spec_fixture(root)
            dec_path = root / "spec" / "decisions" / "DEC-001.md"
            dec_path.write_text(
                "---\n"
                "id: DEC-001\n"
                "title: Empty Triggers\n"
                "status: accepted\n"
                "evidence_refs: []\n"
                "reopen_triggers: []\n"
                "anti_specs: []\n"
                "capabilities: [CAP-001]\n"
                "source_issues: []\n"
                "source_prs: []\n"
                "---\n\n"
                "## Context & Evidence\n\nText\n\n"
                "## Decision\n\nText\n\n"
                "## Anti-Specs (Do Not Rebuild)\n\nNone\n",
                encoding="utf-8",
            )
            res = validate_spec(root)
            self.assertFalse(res["ok"])
            joined = "\n".join(res["errors"])
            self.assertIn("evidence_refs", joined)
            self.assertIn("reopen_triggers", joined)

    def test_ledger_verification_missing_ref_and_corrupt_nan_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ledger = _write_valid_spec_fixture(root, with_ledger=False)
            upsert_experiment_run(
                {"run_id": "run-watchdog-01", "status": "promoted", "metrics": {"false_trip": 0.0}},
                ledger_path=ledger,
            )
            # DEC-002 references run-median-deadend which is absent from ledger
            res = validate_spec(root, ledger_path=ledger)
            self.assertFalse(res["ok"])
            self.assertIn("run-median-deadend", "\n".join(res["errors"]))

            # NaN corrupt ledger row fails closed
            ledger.write_text('{"run_id": "run-watchdog-01", "metrics": {"x": NaN}}\n', encoding="utf-8")
            res_nan = validate_spec(root, ledger_path=ledger)
            self.assertFalse(res_nan["ok"])
            self.assertIn("Ledger", "\n".join(res_nan["errors"]))

    def test_system_graph_cycle_and_forbidden_dep_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_valid_spec_fixture(root)
            graph_file = root / "spec" / "architecture" / "system_graph.json"
            graph_file.write_text(
                json.dumps(
                    {
                        "nodes": [
                            {
                                "id": "core_kernel",
                                "name": "Core",
                                "tier": "core",
                                "purpose": "Core",
                                "depends_on": ["mid_service"],
                                "forbidden_deps": ["edge_adapter"],
                                "capabilities": ["CAP-001"],
                            },
                            {
                                "id": "mid_service",
                                "name": "Mid",
                                "tier": "service",
                                "purpose": "Mid",
                                "depends_on": ["edge_adapter"],
                                "forbidden_deps": [],
                                "capabilities": [],
                            },
                            {
                                "id": "edge_adapter",
                                "name": "Edge",
                                "tier": "adapter",
                                "purpose": "Edge",
                                "depends_on": ["core_kernel"],
                                "forbidden_deps": [],
                                "capabilities": [],
                            },
                        ]
                    }
                ),
                encoding="utf-8",
            )
            res = validate_spec(root)
            self.assertFalse(res["ok"])
            joined = "\n".join(res["errors"])
            self.assertIn("Dependency cycle detected", joined)
            self.assertIn("transitively depends on forbidden node 'edge_adapter'", joined)

    def test_missing_required_body_section_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_valid_spec_fixture(root)
            cap_path = root / "spec" / "capabilities" / "CAP-001.md"
            # Put heading only inside a fenced code block to ensure code blocks do not satisfy headings
            cap_text = cap_path.read_text(encoding="utf-8").replace(
                "## Abstract Operator Affordances",
                "```markdown\n## Abstract Operator Affordances\n```",
            )
            cap_path.write_text(cap_text, encoding="utf-8")

            res = validate_spec(root)
            self.assertFalse(res["ok"])
            self.assertIn("missing required body heading '## Abstract Operator Affordances'", "\n".join(res["errors"]))

    def test_yaml_subset_parser_rejects_malformed_frontmatter(self) -> None:
        for bad in (
            "no opening fence\n---\n",
            "---\nid: CAP-001\n",
            "---\n\tid: CAP-001\n---\n",
            "---\nid: CAP-001\nid: CAP-002\n---\n",
            "---\nnested:\n  child: true\n---\n",
        ):
            with self.assertRaises(SpecGuardError):
                parse_yaml_subset_frontmatter(bad, source="bad.md")

    def test_symlink_escapes_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            root = base / "repo"
            outside = base / "outside"
            outside.mkdir()
            _write_valid_spec_fixture(root)

            ext_graph = outside / "graph.json"
            ext_graph.write_text((root / "spec" / "architecture" / "system_graph.json").read_text(encoding="utf-8"), encoding="utf-8")
            ext_schema = outside / "leak.schema.json"
            ext_schema.write_text((root / "spec" / "schemas" / "telemetry.schema.json").read_text(encoding="utf-8"), encoding="utf-8")
            ext_cap = outside / "CAP-002.md"
            ext_cap.write_text((root / "spec" / "capabilities" / "CAP-001.md").read_text(encoding="utf-8"), encoding="utf-8")
            ext_dec = outside / "DEC-003.md"
            ext_dec.write_text((root / "spec" / "decisions" / "DEC-001.md").read_text(encoding="utf-8"), encoding="utf-8")
            ext_contract = outside / "CONTRACT-002.md"
            ext_contract.write_text("# External", encoding="utf-8")
            ext_index = outside / "SPEC_INDEX.md"
            ext_index.write_text("sentinel", encoding="utf-8")

            # Replace system_graph, schema, add escaping cap/dec/contract symlinks
            (root / "spec" / "architecture" / "system_graph.json").unlink()
            (root / "spec" / "architecture" / "system_graph.json").symlink_to(ext_graph)
            (root / "spec" / "schemas" / "telemetry.schema.json").unlink()
            (root / "spec" / "schemas" / "telemetry.schema.json").symlink_to(ext_schema)
            (root / "spec" / "capabilities" / "CAP-002.md").symlink_to(ext_cap)
            (root / "spec" / "decisions" / "DEC-003.md").symlink_to(ext_dec)
            (root / "spec" / "contracts" / "CONTRACT-002.md").symlink_to(ext_contract)

            res = validate_spec(root)
            self.assertFalse(res["ok"])
            joined = "\n".join(res["errors"])
            self.assertIn("escapes repo_root", joined)
            self.assertIn("[Architecture]", joined)
            self.assertIn("[Schemas]", joined)
            self.assertIn("[Capabilities]", joined)
            self.assertIn("[Decisions]", joined)
            self.assertIn("[Contracts]", joined)

            # Reset valid spec tree and test compiled index symlink escape
            root2 = base / "repo2"
            _write_valid_spec_fixture(root2)
            (root2 / "spec" / "SPEC_INDEX.md").symlink_to(ext_index)
            comp_res = compile_index(root2)
            self.assertFalse(comp_res["ok"])
            self.assertIn("escapes repo_root", "\n".join(comp_res["errors"]))
            self.assertEqual(ext_index.read_text(encoding="utf-8"), "sentinel")

            fresh_res = check_index_fresh(root2)
            self.assertFalse(fresh_res["ok"])
            self.assertIn("escapes repo_root", "\n".join(fresh_res["errors"]))

    def test_json_float_overflow_1e999_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_valid_spec_fixture(root)
            schema_file = root / "spec" / "schemas" / "telemetry.schema.json"
            schema_file.write_text(
                '{"title": "Telemetry", "type": "object", "properties": {"x": {"default": 1e999}}}',
                encoding="utf-8",
            )
            res = validate_spec(root)
            self.assertFalse(res["ok"])
            self.assertIn("Non-finite JSON float overflow is forbidden", "\n".join(res["errors"]))

    def test_append_only_ledger_duplicate_run_ids_pass(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ledger = _write_valid_spec_fixture(root, with_ledger=False)
            ledger.parent.mkdir(parents=True, exist_ok=True)
            rows = [
                {"run_id": "run-watchdog-01", "status": "ablation", "timestamp_utc": "2026-01-01T00:00:00Z"},
                {"run_id": "run-watchdog-01", "status": "promoted", "timestamp_utc": "2026-01-02T00:00:00Z"},
                {"run_id": "run-median-deadend", "status": "rejected_dead_end", "timestamp_utc": "2026-01-03T00:00:00Z"},
            ]
            ledger.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")

            rc, out = _run_cli(["--repo-root", str(root), "--check", "--ledger-path", str(ledger), "--json"])
            self.assertEqual(rc, 0, out)
            self.assertTrue(json.loads(out)["ok"])


if __name__ == "__main__":
    unittest.main()
