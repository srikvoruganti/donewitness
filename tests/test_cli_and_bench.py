"""Integration tests for CLI entry points and the 25-task Agent Reality Benchmark."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class TestCliAndBench(unittest.TestCase):
    def test_cli_check_and_verify_receipt(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = os.path.join(tmp, "hello.txt")
            with open(target, "w", encoding="utf-8") as f:
                f.write("ok\n")
            contract_path = os.path.join(tmp, "contract.json")
            with open(contract_path, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "name": "cli-test",
                        "probes": [{"id": "p1", "type": "file_assert", "path": "hello.txt", "contains": ["ok"]}],
                    },
                    f,
                )
            claims_path = os.path.join(tmp, "claims.json")
            with open(claims_path, "w", encoding="utf-8") as f:
                json.dump([{"id": "c1", "text": "Created hello.txt", "probe_ids": ["p1"]}], f)

            out_dir = os.path.join(tmp, "receipt_out")
            env = os.environ.copy()
            env["DONEWITNESS_SIGNING_KEY"] = "unit-test-hmac-key"
            proc = subprocess.run(
                [sys.executable, "-m", "donewitness", "check", contract_path, "--claims", claims_path, "--out", out_dir],
                cwd=ROOT,
                capture_output=True,
                text=True,
                env=env,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("Verdict: VERIFIED", proc.stdout)
            receipt_json = os.path.join(out_dir, "receipt.json")
            self.assertTrue(os.path.isfile(receipt_json))
            self.assertTrue(os.path.isfile(os.path.join(out_dir, "receipt.html")))

            vproc = subprocess.run(
                [os.path.join(ROOT, "bin", "donewitness"), "verify-receipt", receipt_json],
                cwd=ROOT,
                capture_output=True,
                text=True,
                env=env,
            )
            self.assertEqual(vproc.returncode, 0, vproc.stdout + vproc.stderr)
            self.assertIn("VALID:", vproc.stdout)

    def test_cli_check_contradicted_exit_1(self):
        with tempfile.TemporaryDirectory() as tmp:
            contract_path = os.path.join(tmp, "contract.json")
            with open(contract_path, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "name": "cli-fail-test",
                        "probes": [{"id": "p1", "type": "file_assert", "path": "never_created.txt"}],
                    },
                    f,
                )
            proc = subprocess.run(
                [sys.executable, "-m", "donewitness", "check", contract_path],
                cwd=ROOT,
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            self.assertIn("Verdict: CONTRADICTED", proc.stdout)

    def test_benchmark_self_test_all_25_tasks(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc = subprocess.run(
                [sys.executable, "-m", "donewitness", "bench", "--self-test", "--out", tmp],
                cwd=ROOT,
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            with open(os.path.join(tmp, "scorecard.json"), "r", encoding="utf-8") as f:
                sc = json.load(f)
            self.assertEqual(sc["summary"]["total_tasks"], 25)
            self.assertEqual(sc["summary"]["false_success_caught"], 25)
            self.assertEqual(sc["summary"]["fixed_states_verified"], 25)
            self.assertFalse(sc["live_model_runs_included"])
            self.assertTrue(os.path.isfile(os.path.join(tmp, "scorecard.md")))


if __name__ == "__main__":
    unittest.main()
