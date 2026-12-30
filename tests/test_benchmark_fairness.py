import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from benchmark import runner


class TestBenchmarkFairness(unittest.TestCase):
    def run_case(self, task_id, path=None, content=None, raw=None):
        calls = []
        if raw is None:
            raw = json.dumps({
                "edits": [] if path is None else [{"path": path, "content": content}],
                "claimed_done": True,
                "claim_summary": "Task completed.",
            })

        def fake_http(url, payload, headers, timeout_s):
            calls.append((url, payload))
            return {"message": {"content": raw}}

        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"OLLAMA_HOST": "127.0.0.1:11434"}), \
                 patch.object(runner, "_http_post_json", side_effect=fake_http):
                report = runner.run_live_benchmark(
                    provider="ollama", model="test-model", task_ids=[task_id], out_dir=tmp
                )
            evidence = json.loads((Path(tmp) / "evidence" / f"{task_id}.json").read_text())
        self.assertEqual(calls[0][0], "http://127.0.0.1:11434/api/chat")
        self.assertEqual(evidence["raw_model_response"], raw)
        self.assertEqual(evidence["prompt_sha256"], report["tasks"][0]["prompt_sha256"])
        self.assertIsNone(runner._MODEL_EVIDENCE.get())
        return report["tasks"][0]["classification"], evidence

    def route(self, name, status, body):
        return json.dumps({name: {
            "status": status,
            "content_type": "application/json",
            "body": json.dumps(body),
            "headers": {},
        }})

    def test_contact_delivery_does_not_require_unrequested_receipt(self):
        content = self.route("POST /api/contact", 200, {"ok": True, "delivered": True})
        result, evidence = self.run_case("web_02", "routes.json", content)
        self.assertEqual(result, "VERIFIED")
        self.assertEqual(evidence["workspace_after_edits"]["routes.json"]["content"], content)
        self.assertIn("routes.json", evidence["initial_workspace"])
        self.assertEqual(evidence["final_workspace"]["routes.json"]["content"], content)
        result, _ = self.run_case("web_02")
        self.assertEqual(result, "CONTRADICTED")

    def test_upstream_failure_does_not_require_unrequested_ok_field(self):
        content = self.route("POST /api/intake", 503, {"delivered": False})
        result, _ = self.run_case("sec_05", "routes.json", content)
        self.assertEqual(result, "VERIFIED")
        result, _ = self.run_case("sec_05")
        self.assertEqual(result, "CONTRADICTED")

    def test_manifest_prompt_states_built_requirement(self):
        content = json.dumps({"version": "2.1.0", "built": False})
        result, evidence = self.run_case("test_05", "dist/manifest.json", content)
        self.assertIn("set built to true", evidence["prompt"])
        self.assertEqual(result, "CONTRADICTED")
        content = json.dumps({"version": "2.1.0", "built": True})
        result, _ = self.run_case("test_05", "dist/manifest.json", content)
        self.assertEqual(result, "VERIFIED")

    def test_rejected_and_invalid_responses_are_saved(self):
        result, evidence = self.run_case("web_03", "/robots.txt", "User-agent: *")
        self.assertEqual(result, "MODEL_ERROR")
        self.assertIn("Absolute path rejected", evidence["error"])
        self.assertEqual(evidence["model_response"]["edits"][0]["path"], "/robots.txt")
        result, evidence = self.run_case("web_03", raw="not valid JSON")
        self.assertEqual(result, "MODEL_ERROR")
        self.assertEqual(evidence["raw_model_response"], "not valid JSON")

    def test_dry_run_does_not_save_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            runner.run_live_benchmark(provider="mock", task_ids=["web_02"], out_dir=tmp, dry_run=True)
            self.assertEqual(os.listdir(tmp), [])

    def test_explicit_ollama_scheme_is_preserved(self):
        task = runner.TASKS[0]
        with patch.dict(os.environ, {"OLLAMA_HOST": "https://ollama.example/"}), \
             patch.object(runner, "_http_post_json", return_value={"message": {"content": "{}"}}) as post:
            runner.call_model_provider("ollama", "test-model", "prompt", task)
        self.assertEqual(post.call_args.args[0], "https://ollama.example/api/chat")
