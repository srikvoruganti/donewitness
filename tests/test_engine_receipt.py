"""Unit tests for engine claim_diff, verdicts, signed receipts, and HTML output."""

from __future__ import annotations

import os
import tempfile
import unittest

from donewitness import EXIT_CONTRADICTED, EXIT_UNPROVEN, EXIT_VERIFIED
from donewitness.engine import run_contract
from donewitness.receipt import build_signed_receipt, render_receipt_html, verify_receipt, write_receipt_files


class TestEngineAndReceipt(unittest.TestCase):
    def test_claim_diff_verified_contradicted_unproven(self):
        with tempfile.TemporaryDirectory() as tmp:
            good = os.path.join(tmp, "app.txt")
            with open(good, "w", encoding="utf-8") as f:
                f.write("hello world\n")

            contract = {
                "name": "claim-diff-test",
                "probes": [
                    {"id": "p_exists", "type": "file_assert", "path": "app.txt", "contains": ["hello"]},
                    {"id": "p_missing", "type": "file_assert", "path": "missing.txt"},
                ],
            }
            claims = [
                {"id": "c1", "text": "Created app.txt", "probe_ids": ["p_exists"]},
                {"id": "c2", "text": "Created missing.txt", "probe_ids": ["p_missing"]},
                {"id": "c3", "text": "Unchecked claim", "probe_ids": []},
            ]
            payload = run_contract(contract, base_dir=tmp, claims=claims)
            self.assertEqual(payload["verdict"], "CONTRADICTED")
            self.assertEqual(payload["exit_code"], EXIT_CONTRADICTED)
            by_cid = {c["id"]: c["verdict"] for c in payload["claims"]}
            self.assertEqual(by_cid["c1"], "VERIFIED")
            self.assertEqual(by_cid["c2"], "CONTRADICTED")
            self.assertEqual(by_cid["c3"], "UNPROVEN")

    def test_unproven_exit_code(self):
        contract = {
            "name": "unproven-test",
            "probes": [{"id": "p1", "type": "unknown_probe_kind"}],
        }
        payload = run_contract(contract, base_dir=os.getcwd())
        self.assertEqual(payload["verdict"], "UNPROVEN")
        self.assertEqual(payload["exit_code"], EXIT_UNPROVEN)

    def test_signed_receipt_sha256_and_hmac_and_tamper_detection(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "ok.txt")
            with open(p, "w", encoding="utf-8") as f:
                f.write("ready\n")
            contract = {
                "name": "signed-demo",
                "probes": [{"id": "p1", "type": "file_assert", "path": "ok.txt", "contains": ["ready"]}],
            }
            payload = run_contract(contract, base_dir=tmp)
            self.assertEqual(payload["exit_code"], EXIT_VERIFIED)

            receipt = build_signed_receipt(payload, signing_key="test-secret-key")
            ok, msg = verify_receipt(receipt, signing_key="test-secret-key")
            self.assertTrue(ok, msg)

            ok_wrong, _ = verify_receipt(receipt, signing_key="wrong-key")
            self.assertFalse(ok_wrong)

            # Tamper with payload after signing
            receipt["payload"]["verdict"] = "CONTRADICTED"
            ok_tampered, _ = verify_receipt(receipt, signing_key="test-secret-key")
            self.assertFalse(ok_tampered)

    def test_html_report_renders_and_writes(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "ok.txt")
            with open(p, "w", encoding="utf-8") as f:
                f.write("ready\n")
            payload = run_contract(
                {"name": "html-demo", "probes": [{"id": "p1", "type": "file_assert", "path": "ok.txt"}]},
                base_dir=tmp,
                claims=[{"id": "c1", "text": "File ok.txt exists", "probe_ids": ["p1"]}],
            )
            receipt = build_signed_receipt(payload)
            html_out = render_receipt_html(receipt)
            self.assertIn("DoneWitness Verification Receipt", html_out)
            self.assertIn("VERIFIED", html_out)
            self.assertIn(receipt["integrity"]["payload_sha256"], html_out)

            jp, hp = write_receipt_files(receipt, os.path.join(tmp, "out"))
            self.assertTrue(os.path.isfile(jp))
            self.assertTrue(os.path.isfile(hp))


if __name__ == "__main__":
    unittest.main()
