"""Unit tests for all deterministic probes."""

from __future__ import annotations

import http.server
import json
import os
import tempfile
import threading
import unittest

from donewitness.probes import run_probe


class _DemoHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        return

    def do_GET(self):
        if self.path == "/":
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(
                b"<html><head><link rel='stylesheet' href='/app.css'></head>"
                b"<body><h1>Hello Witness</h1><a href='/docs'>Docs</a></body></html>"
            )
        elif self.path == "/docs":
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(b"<html><body>Docs Page</body></html>")
        elif self.path == "/app.css":
            self.send_response(200)
            self.send_header("Content-Type", "text/css")
            self.end_headers()
            self.wfile.write(b"body { color: #111; }")
        elif self.path == "/old":
            self.send_response(301)
            self.send_header("Location", "/docs")
            self.end_headers()
        elif self.path == "/api/state":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"ok": True, "items": [{"id": 1, "name": "alpha"}]}).encode("utf-8"))
        else:
            self.send_response(404)
            self.end_headers()


class TestProbes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _DemoHandler)
        cls.port = cls.server.server_address[1]
        cls.base_url = f"http://127.0.0.1:{cls.port}"
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=2.0)

    def test_http_status_pass_and_fail(self):
        r_ok = run_probe({"id": "p1", "type": "http_status", "url": f"{self.base_url}/docs", "expected_status": 200}, os.getcwd())
        self.assertEqual(r_ok["status"], "PASS")
        r_fail = run_probe({"id": "p2", "type": "http_status", "url": f"{self.base_url}/missing", "expected_status": 200}, os.getcwd())
        self.assertEqual(r_fail["status"], "FAIL")

    def test_http_status_redirect_location(self):
        r_ok = run_probe(
            {
                "id": "p3",
                "type": "http_status",
                "url": f"{self.base_url}/old",
                "expected_status": 301,
                "follow_redirects": False,
                "expected_location": "/docs",
            },
            os.getcwd(),
        )
        self.assertEqual(r_ok["status"], "PASS")

    def test_http_status_unreachable_is_unproven(self):
        r_unp = run_probe({"id": "p4", "type": "http_status", "url": "http://127.0.0.1:1/nope", "timeout": 0.5}, os.getcwd())
        self.assertEqual(r_unp["status"], "UNPROVEN")

    def test_http_contains(self):
        r_ok = run_probe(
            {
                "id": "p5",
                "type": "http_contains",
                "url": f"{self.base_url}/",
                "contains": ["Hello Witness"],
                "not_contains": ["BROKEN_TOKEN"],
            },
            os.getcwd(),
        )
        self.assertEqual(r_ok["status"], "PASS")
        r_fail = run_probe(
            {
                "id": "p6",
                "type": "http_contains",
                "url": f"{self.base_url}/",
                "not_contains": ["Hello Witness"],
            },
            os.getcwd(),
        )
        self.assertEqual(r_fail["status"], "FAIL")

    def test_http_link_exists_and_assets(self):
        r_ok = run_probe(
            {
                "id": "p7",
                "type": "http_link_exists",
                "url": f"{self.base_url}/",
                "href": "/docs",
                "check_assets": ["/app.css"],
                "verify_target_status": 200,
            },
            os.getcwd(),
        )
        self.assertEqual(r_ok["status"], "PASS")
        r_fail = run_probe(
            {
                "id": "p8",
                "type": "http_link_exists",
                "url": f"{self.base_url}/",
                "href": "/pricing",
            },
            os.getcwd(),
        )
        self.assertEqual(r_fail["status"], "FAIL")

    def test_json_api_assert(self):
        r_ok = run_probe(
            {
                "id": "p9",
                "type": "json_api_assert",
                "url": f"{self.base_url}/api/state",
                "expected_status": 200,
                "assertions": [
                    {"path": "ok", "equals": True},
                    {"path": "items", "min_length": 1},
                    {"path": "items.0.name", "equals": "alpha"},
                ],
            },
            os.getcwd(),
        )
        self.assertEqual(r_ok["status"], "PASS")
        r_fail = run_probe(
            {
                "id": "p10",
                "type": "json_api_assert",
                "url": f"{self.base_url}/api/state",
                "expected_status": 200,
                "assertions": [{"path": "items.0.name", "equals": "beta"}],
            },
            os.getcwd(),
        )
        self.assertEqual(r_fail["status"], "FAIL")

    def test_command_assert(self):
        r_ok = run_probe(
            {
                "id": "p11",
                "type": "command_assert",
                "command": ["python3", "-c", "print('Ran 3 tests OK')"],
                "expected_exit_code": 0,
                "stdout_regex": [r"Ran [1-9][0-9]* tests"],
            },
            os.getcwd(),
        )
        self.assertEqual(r_ok["status"], "PASS")
        r_fail = run_probe(
            {
                "id": "p12",
                "type": "command_assert",
                "command": ["python3", "-c", "print('Ran 0 tests')"],
                "expected_exit_code": 0,
                "stdout_not_contains": ["Ran 0 tests"],
            },
            os.getcwd(),
        )
        self.assertEqual(r_fail["status"], "FAIL")

    def test_file_assert(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "cfg.json")
            with open(p, "w", encoding="utf-8") as f:
                json.dump({"debug": False, "version": "1.2.3"}, f)
            os.chmod(p, 0o600)
            r_ok = run_probe(
                {
                    "id": "p13",
                    "type": "file_assert",
                    "path": "cfg.json",
                    "valid_json": True,
                    "forbid_world_writable": True,
                    "json_assertions": [{"path": "debug", "equals": False}],
                },
                tmp,
            )
            self.assertEqual(r_ok["status"], "PASS")

            os.chmod(p, 0o666)
            r_fail = run_probe(
                {"id": "p14", "type": "file_assert", "path": "cfg.json", "forbid_world_writable": True},
                tmp,
            )
            self.assertEqual(r_fail["status"], "FAIL")

    def test_unknown_probe_is_unproven(self):
        r = run_probe({"id": "p15", "type": "does_not_exist"}, os.getcwd())
        self.assertEqual(r["status"], "UNPROVEN")


if __name__ == "__main__":
    unittest.main()
