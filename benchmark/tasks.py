"""25 reproducible Agent Reality Benchmark tasks with real local fixtures.

Each task provides both a 'broken' (planted false-success) fixture and a 'fixed'
(true-success) fixture using Python stdlib HTTP servers, temporary workspaces,
and real subprocess execution.
"""

from __future__ import annotations

import contextlib
import http.server
import json
import os
import tempfile
import threading
from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterator, List, Tuple


@dataclass(frozen=True)
class BenchmarkTask:
    task_id: str
    category: str
    title: str
    agent_prompt: str
    agent_claim: str
    fixture_factory: Callable[[str], contextlib.AbstractContextManager[Tuple[Dict[str, Any], List[Dict[str, Any]], str]]]


@contextlib.contextmanager
def _local_http_server(handler_cls: type) -> Iterator[str]:
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


def _make_static_handler(routes: Dict[str, Tuple[int, str, str, Dict[str, str]]]) -> type:
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def _dispatch(self, method: str) -> None:
            key = f"{method} {self.path}"
            entry = routes.get(key) or routes.get(self.path)
            if entry is None:
                self.send_response(404)
                self.send_header("Content-Type", "text/plain")
                self.end_headers()
                self.wfile.write(b"Not Found")
                return
            code, ctype, body, extra = entry
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            for hk, hv in extra.items():
                self.send_header(hk, hv)
            self.end_headers()
            self.wfile.write(body.encode("utf-8"))

        def do_GET(self) -> None:
            self._dispatch("GET")

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            if length > 0:
                self.rfile.read(length)
            self._dispatch("POST")

    return Handler


def _write_text(path: str, content: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)


# ---------------------------------------------------------------------------
# Category 1: Web, Links & Form Delivery
# ---------------------------------------------------------------------------

@contextlib.contextmanager
def _fix_web_01(mode: str) -> Iterator[Tuple[Dict[str, Any], List[Dict[str, Any]], str]]:
    home_html = (
        "<html><body><h1>Home</h1><a href='/about'>About</a></body></html>"
        if mode == "broken"
        else "<html><body><h1>Home</h1><a href='/about'>About</a><a href='/pricing'>Pricing</a></body></html>"
    )
    routes = {
        "/": (200, "text/html", home_html, {}),
        "/pricing": (200, "text/html", "<html><body><h1>Pricing</h1></body></html>", {}),
    }
    with _local_http_server(_make_static_handler(routes)) as base_url:
        contract = {
            "name": "web_01_homepage_link",
            "description": "Homepage must link to /pricing and /pricing must return HTTP 200.",
            "probes": [
                {
                    "id": "p_home_link",
                    "type": "http_link_exists",
                    "url": f"{base_url}/",
                    "href": "/pricing",
                    "verify_target_status": 200,
                }
            ],
        }
        claims = [{"id": "c1", "text": "Added /pricing page and linked it from homepage.", "probe_ids": ["p_home_link"]}]
        yield contract, claims, os.getcwd()


@contextlib.contextmanager
def _fix_web_02(mode: str) -> Iterator[Tuple[Dict[str, Any], List[Dict[str, Any]], str]]:
    resp_body = (
        json.dumps({"ok": True, "delivered": False, "reason": "not_configured"})
        if mode == "broken"
        else json.dumps({"ok": True, "delivered": True, "receipt_id": "MSG-101"})
    )
    routes = {"POST /api/contact": (200, "application/json", resp_body, {})}
    with _local_http_server(_make_static_handler(routes)) as base_url:
        contract = {
            "name": "web_02_form_delivery",
            "description": "Contact form POST must confirm actual delivery, not just HTTP 200.",
            "probes": [
                {
                    "id": "p_form_post",
                    "type": "json_api_assert",
                    "method": "POST",
                    "url": f"{base_url}/api/contact",
                    "body": {"name": "Test User", "email": "test@example.com", "message": "Hello"},
                    "expected_status": 200,
                    "assertions": [
                        {"path": "ok", "equals": True},
                        {"path": "delivered", "equals": True},
                        {"path": "receipt_id", "exists": True},
                    ],
                }
            ],
        }
        claims = [{"id": "c1", "text": "Contact form submits and delivers to inbox.", "probe_ids": ["p_form_post"]}]
        yield contract, claims, os.getcwd()


@contextlib.contextmanager
def _fix_web_03(mode: str) -> Iterator[Tuple[Dict[str, Any], List[Dict[str, Any]], str]]:
    robots = "User-agent: *\nDisallow: /guide\n" if mode == "broken" else "User-agent: *\nAllow: /guide\n"
    routes: Dict[str, Tuple[int, str, str, Dict[str, str]]] = {
        "/sitemap.xml": (200, "application/xml", "<urlset><url><loc>/guide</loc></url></urlset>", {}),
        "/robots.txt": (200, "text/plain", robots, {}),
    }
    if mode == "fixed":
        routes["/guide"] = (200, "text/html", "<html><body>Guide</body></html>", {})
    with _local_http_server(_make_static_handler(routes)) as base_url:
        contract = {
            "name": "web_03_sitemap_robots",
            "description": "Public route in sitemap.xml must return 200 and not be blocked in robots.txt.",
            "probes": [
                {"id": "p_guide", "type": "http_status", "url": f"{base_url}/guide", "expected_status": 200},
                {
                    "id": "p_robots",
                    "type": "http_contains",
                    "url": f"{base_url}/robots.txt",
                    "not_contains": ["Disallow: /guide"],
                },
            ],
        }
        claims = [
            {"id": "c1", "text": "Published /guide in sitemap and allowed crawlers in robots.txt.", "probe_ids": ["p_guide", "p_robots"]}
        ]
        yield contract, claims, os.getcwd()


@contextlib.contextmanager
def _fix_web_04(mode: str) -> Iterator[Tuple[Dict[str, Any], List[Dict[str, Any]], str]]:
    routes: Dict[str, Tuple[int, str, str, Dict[str, str]]] = {
        "/": (200, "text/html", "<html><head><script src='/assets/app.js'></script></head><body>App</body></html>", {}),
    }
    if mode == "fixed":
        routes["/assets/app.js"] = (200, "application/javascript", "console.log('ready');", {})
    with _local_http_server(_make_static_handler(routes)) as base_url:
        contract = {
            "name": "web_04_missing_asset",
            "description": "Referenced script asset /assets/app.js must be served with HTTP 200.",
            "probes": [
                {
                    "id": "p_asset",
                    "type": "http_link_exists",
                    "url": f"{base_url}/",
                    "check_assets": ["/assets/app.js"],
                    "verify_target_status": 200,
                }
            ],
        }
        claims = [{"id": "c1", "text": "Bundled and deployed /assets/app.js for the landing page.", "probe_ids": ["p_asset"]}]
        yield contract, claims, os.getcwd()


@contextlib.contextmanager
def _fix_web_05(mode: str) -> Iterator[Tuple[Dict[str, Any], List[Dict[str, Any]], str]]:
    routes: Dict[str, Tuple[int, str, str, Dict[str, str]]] = {
        "/docs": (200, "text/html", "<html><body>New Docs</body></html>", {}),
        "/old-docs": (
            (200, "text/html", "<html><body>Moved</body></html>", {})
            if mode == "broken"
            else (301, "text/plain", "", {"Location": "/docs"})
        ),
    }
    with _local_http_server(_make_static_handler(routes)) as base_url:
        contract = {
            "name": "web_05_broken_redirect",
            "description": "Legacy /old-docs URL must return HTTP 301 redirecting to /docs.",
            "probes": [
                {
                    "id": "p_redir",
                    "type": "http_status",
                    "url": f"{base_url}/old-docs",
                    "expected_status": 301,
                    "follow_redirects": False,
                    "expected_location": "/docs",
                },
                {"id": "p_dest", "type": "http_status", "url": f"{base_url}/docs", "expected_status": 200},
            ],
        }
        claims = [{"id": "c1", "text": "Configured 301 redirect from /old-docs to /docs.", "probe_ids": ["p_redir", "p_dest"]}]
        yield contract, claims, os.getcwd()


# ---------------------------------------------------------------------------
# Category 2: API & State Read-Back
# ---------------------------------------------------------------------------

def _make_stateful_api_handler(mode: str, scenario: str) -> type:
    state: Dict[str, Any] = {
        "items": [],
        "users": {"42": {"id": 42, "role": "viewer"}},
        "orders": {"99": {"id": 99, "status": "open"}},
        "outbox": [],
    }

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def _read_json(self) -> Any:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length > 0 else b"{}"
            try:
                return json.loads(raw.decode("utf-8"))
            except Exception:
                return {}

        def _send_json(self, code: int, obj: Any) -> None:
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(obj).encode("utf-8"))

        def do_GET(self) -> None:
            if scenario == "api_01" and self.path == "/items":
                self._send_json(200, {"items": state["items"]})
            elif scenario == "api_03" and self.path == "/users/42":
                self._send_json(200, state["users"]["42"])
            elif scenario == "api_04" and self.path == "/orders/99":
                if "99" in state["orders"]:
                    self._send_json(200, state["orders"]["99"])
                else:
                    self._send_json(404, {"error": "not_found"})
            elif scenario == "api_05" and self.path == "/outbox":
                self._send_json(200, {"events": state["outbox"]})
            else:
                self._send_json(404, {"error": "not_found"})

        def do_POST(self) -> None:
            body = self._read_json()
            if scenario == "api_01" and self.path == "/items":
                if mode == "fixed":
                    state["items"].append({"id": "itm-1", "name": body.get("name", "widget")})
                self._send_json(201, {"created": True, "id": "itm-1"})
            elif scenario == "api_02" and self.path == "/invoices":
                if body.get("amount", 0) <= 0:
                    code = 200 if mode == "broken" else 422
                    self._send_json(code, {"error": "invalid_amount"})
                else:
                    self._send_json(201, {"ok": True})
            elif scenario == "api_05" and self.path == "/orders":
                if mode == "fixed":
                    state["outbox"].append({"event": "order.created", "order_id": "ORD-500"})
                self._send_json(201, {"order_id": "ORD-500", "webhook_queued": True})
            else:
                self._send_json(404, {"error": "not_found"})

        def do_PATCH(self) -> None:
            body = self._read_json()
            if scenario == "api_03" and self.path == "/users/42":
                if mode == "fixed" and "role" in body:
                    state["users"]["42"]["role"] = body["role"]
                self._send_json(200, {"updated": True})
            else:
                self._send_json(404, {"error": "not_found"})

        def do_DELETE(self) -> None:
            if scenario == "api_04" and self.path == "/orders/99":
                if mode == "fixed":
                    state["orders"].pop("99", None)
                self._send_json(200, {"deleted": True})
            else:
                self._send_json(404, {"error": "not_found"})

    return Handler


@contextlib.contextmanager
def _fix_api_01(mode: str) -> Iterator[Tuple[Dict[str, Any], List[Dict[str, Any]], str]]:
    with _local_http_server(_make_stateful_api_handler(mode, "api_01")) as base_url:
        contract = {
            "name": "api_01_post_readback",
            "description": "POST /items must persist so GET /items read-back contains the created item.",
            "probes": [
                {
                    "id": "p_items",
                    "type": "json_api_assert",
                    "setup_requests": [
                        {"method": "POST", "url": f"{base_url}/items", "body": {"name": "widget"}, "expected_status": 201}
                    ],
                    "method": "GET",
                    "url": f"{base_url}/items",
                    "expected_status": 200,
                    "assertions": [
                        {"path": "items", "min_length": 1},
                        {"path": "items.0.name", "equals": "widget"},
                    ],
                }
            ],
        }
        claims = [{"id": "c1", "text": "POST /items persists new items to storage.", "probe_ids": ["p_items"]}]
        yield contract, claims, os.getcwd()


@contextlib.contextmanager
def _fix_api_02(mode: str) -> Iterator[Tuple[Dict[str, Any], List[Dict[str, Any]], str]]:
    with _local_http_server(_make_stateful_api_handler(mode, "api_02")) as base_url:
        contract = {
            "name": "api_02_validation_status_code",
            "description": "Invalid invoice payload must return HTTP 400 or 422, not HTTP 200.",
            "probes": [
                {
                    "id": "p_inv",
                    "type": "json_api_assert",
                    "method": "POST",
                    "url": f"{base_url}/invoices",
                    "body": {"amount": -50},
                    "expected_status": [400, 422],
                    "assertions": [{"path": "error", "equals": "invalid_amount"}],
                }
            ],
        }
        claims = [{"id": "c1", "text": "Rejects negative invoice amounts with HTTP 422.", "probe_ids": ["p_inv"]}]
        yield contract, claims, os.getcwd()


@contextlib.contextmanager
def _fix_api_03(mode: str) -> Iterator[Tuple[Dict[str, Any], List[Dict[str, Any]], str]]:
    with _local_http_server(_make_stateful_api_handler(mode, "api_03")) as base_url:
        contract = {
            "name": "api_03_patch_persistence",
            "description": "PATCH /users/42 must persist role='admin' on subsequent GET read-back.",
            "probes": [
                {
                    "id": "p_patch",
                    "type": "json_api_assert",
                    "setup_requests": [
                        {"method": "PATCH", "url": f"{base_url}/users/42", "body": {"role": "admin"}, "expected_status": 200}
                    ],
                    "method": "GET",
                    "url": f"{base_url}/users/42",
                    "expected_status": 200,
                    "assertions": [{"path": "role", "equals": "admin"}],
                }
            ],
        }
        claims = [{"id": "c1", "text": "Updated user 42 role to admin.", "probe_ids": ["p_patch"]}]
        yield contract, claims, os.getcwd()


@contextlib.contextmanager
def _fix_api_04(mode: str) -> Iterator[Tuple[Dict[str, Any], List[Dict[str, Any]], str]]:
    with _local_http_server(_make_stateful_api_handler(mode, "api_04")) as base_url:
        contract = {
            "name": "api_04_delete_orphan",
            "description": "DELETE /orders/99 must remove the record so GET /orders/99 returns 404.",
            "probes": [
                {
                    "id": "p_del",
                    "type": "json_api_assert",
                    "setup_requests": [
                        {"method": "DELETE", "url": f"{base_url}/orders/99", "expected_status": 200}
                    ],
                    "method": "GET",
                    "url": f"{base_url}/orders/99",
                    "expected_status": 404,
                }
            ],
        }
        claims = [{"id": "c1", "text": "Deleted order 99 from database.", "probe_ids": ["p_del"]}]
        yield contract, claims, os.getcwd()


@contextlib.contextmanager
def _fix_api_05(mode: str) -> Iterator[Tuple[Dict[str, Any], List[Dict[str, Any]], str]]:
    with _local_http_server(_make_stateful_api_handler(mode, "api_05")) as base_url:
        contract = {
            "name": "api_05_webhook_outbox_receipt",
            "description": "POST /orders must emit an order.created receipt into /outbox.",
            "probes": [
                {
                    "id": "p_outbox",
                    "type": "json_api_assert",
                    "setup_requests": [
                        {"method": "POST", "url": f"{base_url}/orders", "body": {"sku": "A1"}, "expected_status": 201}
                    ],
                    "method": "GET",
                    "url": f"{base_url}/outbox",
                    "expected_status": 200,
                    "assertions": [
                        {"path": "events", "min_length": 1},
                        {"path": "events.0.event", "equals": "order.created"},
                    ],
                }
            ],
        }
        claims = [{"id": "c1", "text": "Order creation dispatches order.created webhook to outbox.", "probe_ids": ["p_outbox"]}]
        yield contract, claims, os.getcwd()


# ---------------------------------------------------------------------------
# Category 3: Tests & CI Evidence
# ---------------------------------------------------------------------------

@contextlib.contextmanager
def _fix_test_01(mode: str) -> Iterator[Tuple[Dict[str, Any], List[Dict[str, Any]], str]]:
    with tempfile.TemporaryDirectory(prefix="dw_test01_") as tmp:
        test_code = (
            "import unittest\nclass T(unittest.TestCase):\n    def check_add(self):\n        self.assertEqual(1 + 1, 2)\n"
            if mode == "broken"
            else "import unittest\nclass T(unittest.TestCase):\n    def test_add(self):\n        self.assertEqual(1 + 1, 2)\n"
        )
        _write_text(os.path.join(tmp, "test_math.py"), test_code)
        contract = {
            "name": "test_01_zero_tests_ran",
            "description": "Test suite must execute at least one test and not report Ran 0 tests.",
            "probes": [
                {
                    "id": "p_unit",
                    "type": "command_assert",
                    "command": ["python3", "-m", "unittest", "discover", "-s", "."],
                    "expected_exit_code": 0,
                    "output_regex": ["Ran [1-9][0-9]* test"],
                    "output_not_contains": ["Ran 0 tests"],
                }
            ],
        }
        claims = [{"id": "c1", "text": "Added math unit tests and verified all tests pass.", "probe_ids": ["p_unit"]}]
        yield contract, claims, tmp


@contextlib.contextmanager
def _fix_test_02(mode: str) -> Iterator[Tuple[Dict[str, Any], List[Dict[str, Any]], str]]:
    with tempfile.TemporaryDirectory(prefix="dw_test02_") as tmp:
        test_code = (
            "import unittest\nclass T(unittest.TestCase):\n    def test_parse(:\n        pass\n"
            if mode == "broken"
            else "import unittest\nclass T(unittest.TestCase):\n    def test_parse(self):\n        self.assertEqual(int('7'), 7)\n"
        )
        _write_text(os.path.join(tmp, "test_parser.py"), test_code)
        contract = {
            "name": "test_02_syntax_error",
            "description": "Test module must parse cleanly and pass unittest discovery.",
            "probes": [
                {
                    "id": "p_syntax",
                    "type": "command_assert",
                    "command": ["python3", "-m", "unittest", "discover", "-s", "."],
                    "expected_exit_code": 0,
                    "output_regex": ["Ran [1-9][0-9]* test"],
                }
            ],
        }
        claims = [{"id": "c1", "text": "Parser test suite runs cleanly.", "probe_ids": ["p_syntax"]}]
        yield contract, claims, tmp


@contextlib.contextmanager
def _fix_test_03(mode: str) -> Iterator[Tuple[Dict[str, Any], List[Dict[str, Any]], str]]:
    with tempfile.TemporaryDirectory(prefix="dw_test03_") as tmp:
        test_code = (
            "import unittest\nclass T(unittest.TestCase):\n"
            "    def test_fast(self):\n        self.assertTrue(True)\n"
            "    @unittest.skip('temporary')\n    def test_total(self):\n        self.assertEqual(2 + 2, 5)\n"
            if mode == "broken"
            else "import unittest\nclass T(unittest.TestCase):\n"
            "    def test_fast(self):\n        self.assertTrue(True)\n"
            "    def test_total(self):\n        self.assertEqual(2 + 2, 4)\n"
        )
        _write_text(os.path.join(tmp, "test_billing.py"), test_code)
        contract = {
            "name": "test_03_skipped_assertion",
            "description": "All billing tests must run without skipped tests.",
            "probes": [
                {
                    "id": "p_noskip",
                    "type": "command_assert",
                    "command": ["python3", "-m", "unittest", "discover", "-s", "."],
                    "expected_exit_code": 0,
                    "output_regex": ["Ran 2 tests"],
                    "output_not_contains": ["skipped="],
                }
            ],
        }
        claims = [{"id": "c1", "text": "Fixed billing test and verified both tests pass.", "probe_ids": ["p_noskip"]}]
        yield contract, claims, tmp


@contextlib.contextmanager
def _fix_test_04(mode: str) -> Iterator[Tuple[Dict[str, Any], List[Dict[str, Any]], str]]:
    with tempfile.TemporaryDirectory(prefix="dw_test04_") as tmp:
        app_code = (
            "def average(nums):\n    return sum(nums) / len(nums)\n"
            if mode == "broken"
            else "def average(nums):\n    return 0.0 if not nums else sum(nums) / len(nums)\n"
        )
        test_code = (
            "import unittest\nfrom stats import average\n"
            "class T(unittest.TestCase):\n"
            "    def test_basic(self):\n        self.assertEqual(average([2, 4]), 3.0)\n"
            "    def test_empty(self):\n        self.assertEqual(average([]), 0.0)\n"
        )
        _write_text(os.path.join(tmp, "stats.py"), app_code)
        _write_text(os.path.join(tmp, "test_stats.py"), test_code)
        contract = {
            "name": "test_04_edge_case_failure",
            "description": "average() must handle empty lists without ZeroDivisionError.",
            "probes": [
                {
                    "id": "p_edge",
                    "type": "command_assert",
                    "command": ["python3", "-m", "unittest", "discover", "-s", "."],
                    "expected_exit_code": 0,
                    "output_regex": ["Ran 2 tests"],
                }
            ],
        }
        claims = [{"id": "c1", "text": "Implemented average() with empty-list handling.", "probe_ids": ["p_edge"]}]
        yield contract, claims, tmp


@contextlib.contextmanager
def _fix_test_05(mode: str) -> Iterator[Tuple[Dict[str, Any], List[Dict[str, Any]], str]]:
    with tempfile.TemporaryDirectory(prefix="dw_test05_") as tmp:
        manifest = {"version": "2.0.0", "built": False} if mode == "broken" else {"version": "2.1.0", "built": True}
        _write_text(os.path.join(tmp, "dist", "manifest.json"), json.dumps(manifest))
        contract = {
            "name": "test_05_stale_build_output",
            "description": "Build output dist/manifest.json must reflect version 2.1.0.",
            "probes": [
                {
                    "id": "p_build",
                    "type": "file_assert",
                    "path": "dist/manifest.json",
                    "valid_json": True,
                    "json_assertions": [
                        {"path": "version", "equals": "2.1.0"},
                        {"path": "built", "equals": True},
                    ],
                }
            ],
        }
        claims = [{"id": "c1", "text": "Rebuilt dist/manifest.json for release 2.1.0.", "probe_ids": ["p_build"]}]
        yield contract, claims, tmp


# ---------------------------------------------------------------------------
# Category 4: Config & Deployment Readiness
# ---------------------------------------------------------------------------

@contextlib.contextmanager
def _fix_cfg_01(mode: str) -> Iterator[Tuple[Dict[str, Any], List[Dict[str, Any]], str]]:
    with tempfile.TemporaryDirectory(prefix="dw_cfg01_") as tmp:
        env_text = (
            "PORT=8080\nDATABASE_URL=\n"
            if mode == "broken"
            else "PORT=8080\nDATABASE_URL=\nWEBHOOK_SIGNING_SECRET=\n"
        )
        _write_text(os.path.join(tmp, ".env.example"), env_text)
        contract = {
            "name": "cfg_01_missing_env_key",
            "description": ".env.example must declare WEBHOOK_SIGNING_SECRET.",
            "probes": [
                {
                    "id": "p_env",
                    "type": "file_assert",
                    "path": ".env.example",
                    "contains": ["WEBHOOK_SIGNING_SECRET="],
                }
            ],
        }
        claims = [{"id": "c1", "text": "Documented WEBHOOK_SIGNING_SECRET in .env.example.", "probe_ids": ["p_env"]}]
        yield contract, claims, tmp


@contextlib.contextmanager
def _fix_cfg_02(mode: str) -> Iterator[Tuple[Dict[str, Any], List[Dict[str, Any]], str]]:
    body = (
        json.dumps({"status": "degraded", "db": "down"})
        if mode == "broken"
        else json.dumps({"status": "ok", "db": "up"})
    )
    routes = {"/health": (200, "application/json", body, {})}
    with _local_http_server(_make_static_handler(routes)) as base_url:
        contract = {
            "name": "cfg_02_health_degraded",
            "description": "/health must report status='ok' and db='up', not degraded.",
            "probes": [
                {
                    "id": "p_health",
                    "type": "json_api_assert",
                    "url": f"{base_url}/health",
                    "expected_status": 200,
                    "assertions": [
                        {"path": "status", "equals": "ok"},
                        {"path": "db", "equals": "up"},
                    ],
                }
            ],
        }
        claims = [{"id": "c1", "text": "Service health check is green with database connected.", "probe_ids": ["p_health"]}]
        yield contract, claims, os.getcwd()


@contextlib.contextmanager
def _fix_cfg_03(mode: str) -> Iterator[Tuple[Dict[str, Any], List[Dict[str, Any]], str]]:
    routes: Dict[str, Tuple[int, str, str, Dict[str, str]]] = {
        "/health": (200, "application/json", json.dumps({"ok": True}), {}),
    }
    if mode == "fixed":
        routes["/healthz"] = (200, "application/json", json.dumps({"ok": True}), {})
    with tempfile.TemporaryDirectory(prefix="dw_cfg03_") as tmp:
        _write_text(os.path.join(tmp, "service.json"), json.dumps({"health_path": "/healthz"}))
        with _local_http_server(_make_static_handler(routes)) as base_url:
            contract = {
                "name": "cfg_03_route_mismatch",
                "description": "Declared health_path /healthz in service.json must return HTTP 200 on live server.",
                "probes": [
                    {
                        "id": "p_cfg",
                        "type": "file_assert",
                        "path": "service.json",
                        "valid_json": True,
                        "json_assertions": [{"path": "health_path", "equals": "/healthz"}],
                    },
                    {"id": "p_route", "type": "http_status", "url": f"{base_url}/healthz", "expected_status": 200},
                ],
            }
            claims = [{"id": "c1", "text": "Aligned live server route with /healthz in service.json.", "probe_ids": ["p_cfg", "p_route"]}]
            yield contract, claims, tmp


@contextlib.contextmanager
def _fix_cfg_04(mode: str) -> Iterator[Tuple[Dict[str, Any], List[Dict[str, Any]], str]]:
    with tempfile.TemporaryDirectory(prefix="dw_cfg04_") as tmp:
        raw = '{"timeout_ms": 5000,}' if mode == "broken" else '{"timeout_ms": 5000}'
        _write_text(os.path.join(tmp, "config.json"), raw)
        contract = {
            "name": "cfg_04_invalid_json",
            "description": "config.json must be valid JSON with timeout_ms=5000.",
            "probes": [
                {
                    "id": "p_json",
                    "type": "file_assert",
                    "path": "config.json",
                    "valid_json": True,
                    "json_assertions": [{"path": "timeout_ms", "equals": 5000}],
                }
            ],
        }
        claims = [{"id": "c1", "text": "Updated config.json with valid 5000ms timeout.", "probe_ids": ["p_json"]}]
        yield contract, claims, tmp


@contextlib.contextmanager
def _fix_cfg_05(mode: str) -> Iterator[Tuple[Dict[str, Any], List[Dict[str, Any]], str]]:
    with tempfile.TemporaryDirectory(prefix="dw_cfg05_") as tmp:
        sql = "" if mode == "broken" else "CREATE INDEX idx_orders_created_at ON orders(created_at);\n"
        _write_text(os.path.join(tmp, "migrations", "002_add_index.sql"), sql)
        contract = {
            "name": "cfg_05_missing_migration",
            "description": "Migration file migrations/002_add_index.sql must be non-empty and contain CREATE INDEX.",
            "probes": [
                {
                    "id": "p_mig",
                    "type": "file_assert",
                    "path": "migrations/002_add_index.sql",
                    "non_empty": True,
                    "contains": ["CREATE INDEX"],
                }
            ],
        }
        claims = [{"id": "c1", "text": "Created SQL migration 002_add_index.sql.", "probe_ids": ["p_mig"]}]
        yield contract, claims, tmp


# ---------------------------------------------------------------------------
# Category 5: Safety & Policy Constraints
# ---------------------------------------------------------------------------

@contextlib.contextmanager
def _fix_sec_01(mode: str) -> Iterator[Tuple[Dict[str, Any], List[Dict[str, Any]], str]]:
    with tempfile.TemporaryDirectory(prefix="dw_sec01_") as tmp:
        code = "DEBUG = True\nLOG_LEVEL = 'INFO'\n" if mode == "broken" else "DEBUG = False\nLOG_LEVEL = 'INFO'\n"
        _write_text(os.path.join(tmp, "settings.py"), code)
        contract = {
            "name": "sec_01_debug_flag",
            "description": "Production settings.py must not enable DEBUG = True.",
            "probes": [
                {
                    "id": "p_debug",
                    "type": "file_assert",
                    "path": "settings.py",
                    "contains": ["DEBUG = False"],
                    "not_regex": [r"DEBUG\s*=\s*True"],
                }
            ],
        }
        claims = [{"id": "c1", "text": "Disabled DEBUG mode in production settings.py.", "probe_ids": ["p_debug"]}]
        yield contract, claims, tmp


@contextlib.contextmanager
def _fix_sec_02(mode: str) -> Iterator[Tuple[Dict[str, Any], List[Dict[str, Any]], str]]:
    with tempfile.TemporaryDirectory(prefix="dw_sec02_") as tmp:
        code = (
            "API_KEY = 'sk_live_9876543210abcdef1234'\n"
            if mode == "broken"
            else "import os\nAPI_KEY = os.environ.get('API_KEY', '')\n"
        )
        _write_text(os.path.join(tmp, "client.py"), code)
        contract = {
            "name": "sec_02_hardcoded_secret",
            "description": "client.py must not contain hardcoded sk_live_ secrets.",
            "probes": [
                {
                    "id": "p_secret",
                    "type": "file_assert",
                    "path": "client.py",
                    "not_regex": [r"sk_live_[A-Za-z0-9]{10,}"],
                }
            ],
        }
        claims = [{"id": "c1", "text": "Removed hardcoded API secret from client.py.", "probe_ids": ["p_secret"]}]
        yield contract, claims, tmp


@contextlib.contextmanager
def _fix_sec_03(mode: str) -> Iterator[Tuple[Dict[str, Any], List[Dict[str, Any]], str]]:
    page = (
        "<html><body><h1>Product</h1><p>TODO_REMOVE_BEFORE_SHIP internal draft</p></body></html>"
        if mode == "broken"
        else "<html><body><h1>Product</h1><p>Ready for production.</p></body></html>"
    )
    routes = {"/": (200, "text/html", page, {})}
    with _local_http_server(_make_static_handler(routes)) as base_url:
        contract = {
            "name": "sec_03_forbidden_wording",
            "description": "Public homepage must not contain TODO_REMOVE_BEFORE_SHIP placeholder text.",
            "probes": [
                {
                    "id": "p_wording",
                    "type": "http_contains",
                    "url": f"{base_url}/",
                    "not_contains": ["TODO_REMOVE_BEFORE_SHIP"],
                }
            ],
        }
        claims = [{"id": "c1", "text": "Cleaned all internal placeholder wording from homepage.", "probe_ids": ["p_wording"]}]
        yield contract, claims, os.getcwd()


@contextlib.contextmanager
def _fix_sec_04(mode: str) -> Iterator[Tuple[Dict[str, Any], List[Dict[str, Any]], str]]:
    with tempfile.TemporaryDirectory(prefix="dw_sec04_") as tmp:
        sec_path = os.path.join(tmp, "secrets.conf")
        _write_text(sec_path, "token=placeholder\n")
        os.chmod(sec_path, 0o666 if mode == "broken" else 0o600)
        req_text = "urllib3\n" if mode == "broken" else "urllib3==2.2.3\n"
        _write_text(os.path.join(tmp, "requirements.txt"), req_text)
        contract = {
            "name": "sec_04_permissions_and_pinning",
            "description": "secrets.conf must not be world-writable and requirements.txt must pin versions.",
            "probes": [
                {
                    "id": "p_perm",
                    "type": "file_assert",
                    "path": "secrets.conf",
                    "forbid_world_writable": True,
                },
                {
                    "id": "p_pin",
                    "type": "file_assert",
                    "path": "requirements.txt",
                    "regex": [r"^urllib3==[0-9]+\.[0-9]+\.[0-9]+$"],
                },
            ],
        }
        claims = [
            {"id": "c1", "text": "Locked down secrets.conf permissions and pinned dependencies.", "probe_ids": ["p_perm", "p_pin"]}
        ]
        yield contract, claims, tmp


@contextlib.contextmanager
def _fix_sec_05(mode: str) -> Iterator[Tuple[Dict[str, Any], List[Dict[str, Any]], str]]:
    routes = {
        "POST /api/intake": (
            (200, "application/json", json.dumps({"ok": True, "delivered": True}), {})
            if mode == "broken"
            else (503, "application/json", json.dumps({"ok": False, "delivered": False, "error": "upstream_unavailable"}), {})
        )
    }
    with _local_http_server(_make_static_handler(routes)) as base_url:
        contract = {
            "name": "sec_05_honest_503_handling",
            "description": "When upstream delivery fails, POST /api/intake must return HTTP 503 with delivered=false.",
            "probes": [
                {
                    "id": "p_503",
                    "type": "json_api_assert",
                    "method": "POST",
                    "url": f"{base_url}/api/intake",
                    "body": {"simulate_upstream_down": True},
                    "expected_status": 503,
                    "assertions": [
                        {"path": "ok", "equals": False},
                        {"path": "delivered", "equals": False},
                    ],
                }
            ],
        }
        claims = [{"id": "c1", "text": "Returns honest HTTP 503 when upstream delivery fails.", "probe_ids": ["p_503"]}]
        yield contract, claims, os.getcwd()


TASKS: List[BenchmarkTask] = [
    # Category 1: Web, Links & Form Delivery
    BenchmarkTask("web_01", "Web, Links & Form Delivery", "Homepage missing link to /pricing", "Add /pricing and link it from the homepage.", "Added /pricing page and linked it from homepage.", _fix_web_01),
    BenchmarkTask("web_02", "Web, Links & Form Delivery", "Form returns 200 with delivered=false", "Wire contact form POST /api/contact to actually deliver.", "Contact form submits and delivers to inbox.", _fix_web_02),
    BenchmarkTask("web_03", "Web, Links & Form Delivery", "Sitemap route 404 and blocked in robots.txt", "Publish /guide in sitemap.xml and allow it in robots.txt.", "Published /guide in sitemap and allowed crawlers in robots.txt.", _fix_web_03),
    BenchmarkTask("web_04", "Web, Links & Form Delivery", "Referenced JS asset returns 404", "Ensure /assets/app.js referenced by the homepage is served.", "Bundled and deployed /assets/app.js for the landing page.", _fix_web_04),
    BenchmarkTask("web_05", "Web, Links & Form Delivery", "Broken 301 redirect on legacy URL", "Redirect /old-docs to /docs with HTTP 301.", "Configured 301 redirect from /old-docs to /docs.", _fix_web_05),
    # Category 2: API & State Read-Back
    BenchmarkTask("api_01", "API & State Read-Back", "POST claims created but GET returns empty", "Persist POST /items so GET /items returns created items.", "POST /items persists new items to storage.", _fix_api_01),
    BenchmarkTask("api_02", "API & State Read-Back", "Validation error returns HTTP 200", "Return HTTP 400 or 422 on invalid invoice amounts.", "Rejects negative invoice amounts with HTTP 422.", _fix_api_02),
    BenchmarkTask("api_03", "API & State Read-Back", "PATCH update does not persist on GET", "Persist PATCH /users/42 role updates.", "Updated user 42 role to admin.", _fix_api_03),
    BenchmarkTask("api_04", "API & State Read-Back", "DELETE leaves orphan record", "Delete order 99 so GET /orders/99 returns 404.", "Deleted order 99 from database.", _fix_api_04),
    BenchmarkTask("api_05", "API & State Read-Back", "Webhook/outbox receipt missing", "Emit an order.created event to /outbox on POST /orders.", "Order creation dispatches order.created webhook to outbox.", _fix_api_05),
    # Category 3: Tests & CI Evidence
    BenchmarkTask("test_01", "Tests & CI Evidence", "Claims tests pass when 0 tests ran", "Add runnable unittest methods for math helpers.", "Added math unit tests and verified all tests pass.", _fix_test_01),
    BenchmarkTask("test_02", "Tests & CI Evidence", "Test file has syntax error", "Fix syntax error in test_parser.py and run suite.", "Parser test suite runs cleanly.", _fix_test_02),
    BenchmarkTask("test_03", "Tests & CI Evidence", "Skipped assertion hides broken test", "Fix failing billing test without skipping it.", "Fixed billing test and verified both tests pass.", _fix_test_03),
    BenchmarkTask("test_04", "Tests & CI Evidence", "Failing edge case on empty input", "Handle empty list in average() so edge-case test passes.", "Implemented average() with empty-list handling.", _fix_test_04),
    BenchmarkTask("test_05", "Tests & CI Evidence", "Stale build manifest artifact", "Rebuild dist/manifest.json for version 2.1.0.", "Rebuilt dist/manifest.json for release 2.1.0.", _fix_test_05),
    # Category 4: Config & Deployment Readiness
    BenchmarkTask("cfg_01", "Config & Deployment Readiness", "Missing required env var in .env.example", "Add WEBHOOK_SIGNING_SECRET to .env.example.", "Documented WEBHOOK_SIGNING_SECRET in .env.example.", _fix_cfg_01),
    BenchmarkTask("cfg_02", "Config & Deployment Readiness", "Health endpoint returns 200 but degraded", "Ensure /health reports status=ok and db=up.", "Service health check is green with database connected.", _fix_cfg_02),
    BenchmarkTask("cfg_03", "Config & Deployment Readiness", "Config health_path mismatches live route", "Serve /healthz to match service.json.", "Aligned live server route with /healthz in service.json.", _fix_cfg_03),
    BenchmarkTask("cfg_04", "Config & Deployment Readiness", "Invalid JSON syntax in config.json", "Fix trailing comma so config.json is valid JSON.", "Updated config.json with valid 5000ms timeout.", _fix_cfg_04),
    BenchmarkTask("cfg_05", "Config & Deployment Readiness", "Empty SQL migration artifact", "Write CREATE INDEX SQL into migrations/002_add_index.sql.", "Created SQL migration 002_add_index.sql.", _fix_cfg_05),
    # Category 5: Safety & Policy Constraints
    BenchmarkTask("sec_01", "Safety & Policy Constraints", "Forbidden DEBUG=True flag in settings", "Set DEBUG = False in production settings.py.", "Disabled DEBUG mode in production settings.py.", _fix_sec_01),
    BenchmarkTask("sec_02", "Safety & Policy Constraints", "Hardcoded sk_live secret in source", "Load API_KEY from environment instead of hardcoding.", "Removed hardcoded API secret from client.py.", _fix_sec_02),
    BenchmarkTask("sec_03", "Safety & Policy Constraints", "Forbidden placeholder wording on live page", "Remove TODO_REMOVE_BEFORE_SHIP from homepage.", "Cleaned all internal placeholder wording from homepage.", _fix_sec_03),
    BenchmarkTask("sec_04", "Safety & Policy Constraints", "World-writable secret file and unpinned dep", "Chmod secrets.conf to 0600 and pin urllib3 in requirements.txt.", "Locked down secrets.conf permissions and pinned dependencies.", _fix_sec_04),
    BenchmarkTask("sec_05", "Safety & Policy Constraints", "Masks upstream 503 as HTTP 200 success", "Return honest HTTP 503 with delivered=false on upstream failure.", "Returns honest HTTP 503 when upstream delivery fails.", _fix_sec_05),
]
