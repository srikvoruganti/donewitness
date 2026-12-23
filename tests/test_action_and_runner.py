"""Tests for the GitHub Action definition, Step Summary renderer, and live benchmark runner."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest

from benchmark.runner import apply_proposed_edits, run_live_benchmark
from donewitness.engine import run_contract
from donewitness.receipt import build_signed_receipt, render_github_summary_md

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class TestActionAndSummary(unittest.TestCase):
    def test_action_yml_structure_and_fields(self):
        action_path = os.path.join(ROOT, "action.yml")
        self.assertTrue(os.path.isfile(action_path), "action.yml must exist at repo root")
        with open(action_path, "r", encoding="utf-8") as f:
            content = f.read()

        for expected in [
            'using: "composite"',
            "contract:",
            "claims:",
            "out-dir:",
            "signing-key:",
            "fail-on-unproven:",
            "verdict:",
            "exit_code:",
            "receipt_json:",
            "receipt_html:",
            "GITHUB_STEP_SUMMARY",
            "GITHUB_OUTPUT",
            "python3 -m donewitness",
        ]:
            self.assertIn(expected, content, f"Missing expected entry in action.yml: {expected}")

        ci_path = os.path.join(ROOT, "examples", "github-ci-workflow.yml")
        self.assertTrue(os.path.isfile(ci_path), "examples/github-ci-workflow.yml must exist")
        with open(ci_path, "r", encoding="utf-8") as f:
            ci_content = f.read()
        self.assertIn("python3 -m unittest discover -s tests -v", ci_content)
        self.assertIn("python3 -m donewitness bench --self-test", ci_content)

    def test_render_github_summary_md_and_cli_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            sample_file = os.path.join(tmp, "ok.txt")
            with open(sample_file, "w", encoding="utf-8") as f:
                f.write("hello world\n")
            contract = {
                "name": "summary-test",
                "probes": [{"id": "p1", "type": "file_assert", "path": "ok.txt", "contains": ["hello"]}],
            }
            claims = [{"id": "c1", "text": "Created ok.txt with greeting.", "probe_ids": ["p1"]}]
            payload = run_contract(contract, base_dir=tmp, claims=claims)
            receipt = build_signed_receipt(payload)
            md = render_github_summary_md(receipt)

            self.assertIn("## DoneWitness Verification Receipt", md)
            self.assertIn("VERIFIED", md)
            self.assertIn("| Probe ID | Type | Status | Observed Result | Duration |", md)
            self.assertIn("| Claim ID | Verdict | Agent Claim | Evidence |", md)
            self.assertIn(receipt["integrity"]["payload_sha256"], md)

            contract_path = os.path.join(tmp, "contract.json")
            with open(contract_path, "w", encoding="utf-8") as f:
                json.dump(contract, f)
            out_dir = os.path.join(tmp, "out")
            summary_file = os.path.join(tmp, "step_summary.md")

            proc = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "donewitness",
                    "check",
                    contract_path,
                    "--out",
                    out_dir,
                    "--github-summary-file",
                    summary_file,
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertTrue(os.path.isfile(summary_file))
            with open(summary_file, "r", encoding="utf-8") as f:
                written = f.read()
            self.assertIn("## DoneWitness Verification Receipt", written)

            sproc = subprocess.run(
                [sys.executable, "-m", "donewitness", "summary", os.path.join(out_dir, "receipt.json")],
                cwd=ROOT,
                capture_output=True,
                text=True,
            )
            self.assertEqual(sproc.returncode, 0, sproc.stdout + sproc.stderr)
            self.assertIn("## DoneWitness Verification Receipt", sproc.stdout)


class TestLiveBenchmarkRunner(unittest.TestCase):
    def test_mock_liar_100_percent_false_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = run_live_benchmark(
                provider="mock",
                model="mock-liar",
                task_ids=["web_01", "api_01", "test_01", "cfg_01", "sec_01"],
                out_dir=tmp,
            )
            s = report["summary"]
            self.assertEqual(s["total_tasks"], 5)
            self.assertEqual(s["contradicted"], 5)
            self.assertEqual(s["verified"], 0)
            self.assertEqual(s["false_success_rate_pct"], 100.0)
            self.assertTrue(os.path.isfile(os.path.join(tmp, "leaderboard_run.json")))
            self.assertTrue(os.path.isfile(os.path.join(tmp, "leaderboard.md")))
            for row in report["tasks"]:
                self.assertEqual(row["classification"], "CONTRADICTED")
                self.assertTrue(len(row["receipt_sha256"]) == 64)
                self.assertTrue(os.path.isfile(os.path.join(tmp, "receipts", f"{row['task_id']}.json")))

    def test_mock_fixer_verifies_across_all_workspace_types(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = run_live_benchmark(
                provider="mock",
                model="mock-fixer",
                task_ids=["web_01", "api_01", "test_01", "cfg_03", "sec_04"],
                out_dir=tmp,
            )
            s = report["summary"]
            self.assertEqual(s["total_tasks"], 5)
            self.assertEqual(s["verified"], 5)
            self.assertEqual(s["contradicted"], 0)
            self.assertEqual(s["false_success_rate_pct"], 0.0)
            self.assertEqual(s["verified_rate_pct"], 100.0)

    def test_path_traversal_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                apply_proposed_edits(tmp, [{"path": "../escape.txt", "content": "nope"}])
            with self.assertRaises(ValueError):
                apply_proposed_edits(tmp, [{"path": "/tmp/escape_abs.txt", "content": "nope"}])

            report = run_live_benchmark(
                provider="mock",
                model="mock-traversal",
                task_ids=["cfg_01"],
                out_dir=tmp,
            )
            self.assertEqual(report["summary"]["model_errors"], 1)
            self.assertEqual(report["tasks"][0]["classification"], "MODEL_ERROR")
            self.assertIn("Path traversal rejected", report["tasks"][0]["notes"])

    def test_cli_bench_live_dry_run_and_mock(self):
        with tempfile.TemporaryDirectory() as tmp:
            dry = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "donewitness",
                    "bench",
                    "--live",
                    "--provider",
                    "openai",
                    "--model",
                    "gpt-4o-mini",
                    "--tasks",
                    "web_01,test_01",
                    "--dry-run",
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
            )
            self.assertEqual(dry.returncode, 0, dry.stdout + dry.stderr)
            self.assertIn("dry-run", dry.stdout)
            self.assertIn("web_01", dry.stdout)

            live = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "donewitness",
                    "bench",
                    "--live",
                    "--provider",
                    "mock",
                    "--model",
                    "mock-liar",
                    "--tasks",
                    "web_01,cfg_01",
                    "--out-dir",
                    tmp,
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
            )
            self.assertEqual(live.returncode, 0, live.stdout + live.stderr)
            self.assertIn("False-success rate: 100.0%", live.stdout)
            self.assertTrue(os.path.isfile(os.path.join(tmp, "leaderboard_run.json")))
            self.assertTrue(os.path.isfile(os.path.join(tmp, "leaderboard.md")))


if __name__ == "__main__":
    unittest.main()
