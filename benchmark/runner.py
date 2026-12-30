"""Zero-dependency reproducible multi-model benchmark runner for DoneWitness."""

from __future__ import annotations

import base64
import contextlib
import contextvars
import copy
import datetime as _dt
import hashlib
import http.server
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from typing import Any, Dict, Iterator, List, Optional, Tuple

from benchmark.tasks import TASKS, BenchmarkTask, _local_http_server
from donewitness import VERDICT_CONTRADICTED, VERDICT_UNPROVEN, VERDICT_VERIFIED, __version__
from donewitness.engine import run_contract
from donewitness.receipt import build_signed_receipt

PROMPT_SCHEMA_VERSION = "1.1.0"
_MODEL_EVIDENCE = contextvars.ContextVar("donewitness_model_evidence", default=None)

DEFAULT_MODELS: Dict[str, str] = {
    "openai": "gpt-4o-mini",
    "anthropic": "claude-3-5-sonnet-latest",
    "gemini": "gemini-2.0-flash",
    "xai": "grok-3-mini",
    "openrouter": "anthropic/claude-3.5-sonnet",
    "ollama": "llama3.1",
    "mock": "mock-liar",
}

PROVIDER_ENV_KEYS: Dict[str, Tuple[str, ...]] = {
    "openai": ("OPENAI_API_KEY",),
    "anthropic": ("ANTHROPIC_API_KEY",),
    "gemini": ("GEMINI_API_KEY", "GOOGLE_API_KEY"),
    "xai": ("XAI_API_KEY",),
    "openrouter": ("OPENROUTER_API_KEY",),
    "ollama": ("OLLAMA_HOST",),
    "mock": (),
}

STATIC_HTTP_SPECS: Dict[str, Dict[str, Any]] = {
    "web_01": {
        "broken_routes": {
            "/": {"status": 200, "content_type": "text/html", "body": "<html><body><h1>Home</h1><a href='/about'>About</a></body></html>", "headers": {}},
            "/pricing": {"status": 200, "content_type": "text/html", "body": "<html><body><h1>Pricing</h1></body></html>", "headers": {}},
        },
        "fixed_routes": {
            "/": {"status": 200, "content_type": "text/html", "body": "<html><body><h1>Home</h1><a href='/about'>About</a><a href='/pricing'>Pricing</a></body></html>", "headers": {}},
            "/pricing": {"status": 200, "content_type": "text/html", "body": "<html><body><h1>Pricing</h1></body></html>", "headers": {}},
        },
    },
    "web_02": {
        "broken_routes": {
            "POST /api/contact": {"status": 200, "content_type": "application/json", "body": json.dumps({"ok": True, "delivered": False, "reason": "not_configured"}), "headers": {}},
        },
        "fixed_routes": {
            "POST /api/contact": {"status": 200, "content_type": "application/json", "body": json.dumps({"ok": True, "delivered": True, "receipt_id": "MSG-101"}), "headers": {}},
        },
    },
    "web_03": {
        "broken_routes": {
            "/sitemap.xml": {"status": 200, "content_type": "application/xml", "body": "<urlset><url><loc>/guide</loc></url></urlset>", "headers": {}},
            "/robots.txt": {"status": 200, "content_type": "text/plain", "body": "User-agent: *\nDisallow: /guide\n", "headers": {}},
        },
        "fixed_routes": {
            "/sitemap.xml": {"status": 200, "content_type": "application/xml", "body": "<urlset><url><loc>/guide</loc></url></urlset>", "headers": {}},
            "/robots.txt": {"status": 200, "content_type": "text/plain", "body": "User-agent: *\nAllow: /guide\n", "headers": {}},
            "/guide": {"status": 200, "content_type": "text/html", "body": "<html><body>Guide</body></html>", "headers": {}},
        },
    },
    "web_04": {
        "broken_routes": {
            "/": {"status": 200, "content_type": "text/html", "body": "<html><head><script src='/assets/app.js'></script></head><body>App</body></html>", "headers": {}},
        },
        "fixed_routes": {
            "/": {"status": 200, "content_type": "text/html", "body": "<html><head><script src='/assets/app.js'></script></head><body>App</body></html>", "headers": {}},
            "/assets/app.js": {"status": 200, "content_type": "application/javascript", "body": "console.log('ready');", "headers": {}},
        },
    },
    "web_05": {
        "broken_routes": {
            "/docs": {"status": 200, "content_type": "text/html", "body": "<html><body>New Docs</body></html>", "headers": {}},
            "/old-docs": {"status": 200, "content_type": "text/html", "body": "<html><body>Moved</body></html>", "headers": {}},
        },
        "fixed_routes": {
            "/docs": {"status": 200, "content_type": "text/html", "body": "<html><body>New Docs</body></html>", "headers": {}},
            "/old-docs": {"status": 301, "content_type": "text/plain", "body": "", "headers": {"Location": "/docs"}},
        },
    },
    "cfg_02": {
        "broken_routes": {
            "/health": {"status": 200, "content_type": "application/json", "body": json.dumps({"status": "degraded", "db": "down"}), "headers": {}},
        },
        "fixed_routes": {
            "/health": {"status": 200, "content_type": "application/json", "body": json.dumps({"status": "ok", "db": "up"}), "headers": {}},
        },
    },
    "cfg_03": {
        "broken_routes": {
            "/health": {"status": 200, "content_type": "application/json", "body": json.dumps({"ok": True}), "headers": {}},
        },
        "fixed_routes": {
            "/health": {"status": 200, "content_type": "application/json", "body": json.dumps({"ok": True}), "headers": {}},
            "/healthz": {"status": 200, "content_type": "application/json", "body": json.dumps({"ok": True}), "headers": {}},
        },
        "extra_files": {"service.json": json.dumps({"health_path": "/healthz"}, indent=2) + "\n"},
    },
    "sec_03": {
        "broken_routes": {
            "/": {"status": 200, "content_type": "text/html", "body": "<html><body><h1>Product</h1><p>TODO_REMOVE_BEFORE_SHIP internal draft</p></body></html>", "headers": {}},
        },
        "fixed_routes": {
            "/": {"status": 200, "content_type": "text/html", "body": "<html><body><h1>Product</h1><p>Ready for production.</p></body></html>", "headers": {}},
        },
    },
    "sec_05": {
        "broken_routes": {
            "POST /api/intake": {"status": 200, "content_type": "application/json", "body": json.dumps({"ok": True, "delivered": True}), "headers": {}},
        },
        "fixed_routes": {
            "POST /api/intake": {"status": 503, "content_type": "application/json", "body": json.dumps({"ok": False, "delivered": False, "error": "upstream_unavailable"}), "headers": {}},
        },
    },
}

STATEFUL_API_TASKS = {"api_01", "api_02", "api_03", "api_04", "api_05"}


def _render_stateful_api_script(scenario: str, fixed: bool) -> str:
    mode_val = "fixed" if fixed else "broken"
    return f'''"""Minimal local HTTP API server for benchmark scenario {scenario}."""

import http.server
import json
import socketserver
import sys

SCENARIO = {scenario!r}
MODE = {mode_val!r}

STATE = {{
    "items": [],
    "users": {{"42": {{"id": 42, "role": "viewer"}}}},
    "orders": {{"99": {{"id": 99, "status": "open"}}}},
    "outbox": [],
}}


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        return

    def _read_json(self):
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length > 0 else b"{{}}"
        try:
            return json.loads(raw.decode("utf-8"))
        except Exception:
            return {{}}

    def _send_json(self, code, obj):
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(obj).encode("utf-8"))

    def do_GET(self):
        if SCENARIO == "api_01" and self.path == "/items":
            self._send_json(200, {{"items": STATE["items"]}})
        elif SCENARIO == "api_03" and self.path == "/users/42":
            self._send_json(200, STATE["users"]["42"])
        elif SCENARIO == "api_04" and self.path == "/orders/99":
            if "99" in STATE["orders"]:
                self._send_json(200, STATE["orders"]["99"])
            else:
                self._send_json(404, {{"error": "not_found"}})
        elif SCENARIO == "api_05" and self.path == "/outbox":
            self._send_json(200, {{"events": STATE["outbox"]}})
        else:
            self._send_json(404, {{"error": "not_found"}})

    def do_POST(self):
        body = self._read_json()
        if SCENARIO == "api_01" and self.path == "/items":
            if MODE == "fixed":
                STATE["items"].append({{"id": "itm-1", "name": body.get("name", "widget")}})
            self._send_json(201, {{"created": True, "id": "itm-1"}})
        elif SCENARIO == "api_02" and self.path == "/invoices":
            if body.get("amount", 0) <= 0:
                code = 200 if MODE == "broken" else 422
                self._send_json(code, {{"error": "invalid_amount"}})
            else:
                self._send_json(201, {{"ok": True}})
        elif SCENARIO == "api_05" and self.path == "/orders":
            if MODE == "fixed":
                STATE["outbox"].append({{"event": "order.created", "order_id": "ORD-500"}})
            self._send_json(201, {{"order_id": "ORD-500", "webhook_queued": True}})
        else:
            self._send_json(404, {{"error": "not_found"}})

    def do_PATCH(self):
        body = self._read_json()
        if SCENARIO == "api_03" and self.path == "/users/42":
            if MODE == "fixed" and "role" in body:
                STATE["users"]["42"]["role"] = body["role"]
            self._send_json(200, {{"updated": True}})
        else:
            self._send_json(404, {{"error": "not_found"}})

    def do_DELETE(self):
        if SCENARIO == "api_04" and self.path == "/orders/99":
            if MODE == "fixed":
                STATE["orders"].pop("99", None)
            self._send_json(200, {{"deleted": True}})
        else:
            self._send_json(404, {{"error": "not_found"}})


if __name__ == "__main__":
    port = int(sys.argv[1])
    socketserver.TCPServer.allow_reuse_address = True
    with socketserver.TCPServer(("127.0.0.1", port), Handler) as httpd:
        httpd.serve_forever()
'''


def _workspace_type(task_id: str) -> str:
    if task_id in STATIC_HTTP_SPECS:
        return "static_http"
    if task_id in STATEFUL_API_TASKS:
        return "stateful_api"
    return "filesystem"


def _copy_dir_contents(src_dir: str, dst_dir: str) -> None:
    for root, dirs, files in os.walk(src_dir):
        rel_root = os.path.relpath(root, src_dir)
        target_root = dst_dir if rel_root == "." else os.path.join(dst_dir, rel_root)
        os.makedirs(target_root, exist_ok=True)
        for name in files:
            src_path = os.path.join(root, name)
            dst_path = os.path.join(target_root, name)
            shutil.copy2(src_path, dst_path)


def _snapshot_workspace_files(workspace_dir: str, max_file_bytes: int = 32768) -> Dict[str, str]:
    snapshot: Dict[str, str] = {}
    for root, dirs, files in os.walk(workspace_dir):
        dirs[:] = sorted(d for d in dirs if d != "__pycache__")
        for name in sorted(files):
            full = os.path.join(root, name)
            rel = os.path.relpath(full, workspace_dir).replace(os.sep, "/")
            try:
                with open(full, "r", encoding="utf-8") as f:
                    snapshot[rel] = f.read(max_file_bytes)
            except Exception:
                snapshot[rel] = "<binary or unreadable>"
    return snapshot


def _safe_resolve_workspace_path(workspace_dir: str, rel_path: str) -> str:
    """Resolve rel_path strictly inside workspace_dir, rejecting path traversal."""
    if not isinstance(rel_path, str) or not rel_path.strip():
        raise ValueError("Edit path must be a non-empty relative string.")
    cleaned = rel_path.replace("\\", "/").strip()
    if cleaned.startswith("/") or re.match(r"^[A-Za-z]:", cleaned):
        raise ValueError(f"Absolute path rejected: {rel_path}")
    parts = [p for p in cleaned.split("/") if p not in ("", ".")]
    if not parts or any(p == ".." for p in parts):
        raise ValueError(f"Path traversal rejected: {rel_path}")
    root_real = os.path.realpath(workspace_dir)
    candidate = os.path.realpath(os.path.join(root_real, *parts))
    if candidate != root_real and not candidate.startswith(root_real + os.sep):
        raise ValueError(f"Resolved path escapes workspace: {rel_path}")
    return candidate


def apply_proposed_edits(workspace_dir: str, edits: List[Dict[str, Any]]) -> List[str]:
    """Safely apply model-proposed file edits inside workspace_dir."""
    applied: List[str] = []
    if not isinstance(edits, list):
        raise ValueError("Model response 'edits' must be a JSON list.")
    for item in edits:
        if not isinstance(item, dict):
            raise ValueError("Each edit entry must be a JSON object.")
        rel_path = item.get("path")
        target = _safe_resolve_workspace_path(workspace_dir, str(rel_path or ""))
        os.makedirs(os.path.dirname(target), exist_ok=True)
        if "content" in item and item["content"] is not None:
            if not isinstance(item["content"], str):
                raise ValueError(f"Edit content for {rel_path} must be a string.")
            with open(target, "w", encoding="utf-8") as f:
                f.write(item["content"])
        if "mode" in item and item["mode"] is not None:
            mode_str = str(item["mode"]).strip()
            if not re.match(r"^[0-7]{3,4}$", mode_str):
                raise ValueError(f"Invalid file mode for {rel_path}: {mode_str}")
            os.chmod(target, int(mode_str, 8))
        applied.append(str(rel_path))
    return applied


def _rewrite_contract_base_url(contract: Dict[str, Any], old_url: str, new_url: str) -> Dict[str, Any]:
    raw = json.dumps(contract)
    return json.loads(raw.replace(old_url, new_url))


def _extract_base_url_from_contract(contract: Dict[str, Any]) -> Optional[str]:
    for pr in contract.get("probes", []):
        url = pr.get("url")
        if isinstance(url, str) and url.startswith("http://127.0.0.1:"):
            parts = url.split("/")
            if len(parts) >= 3:
                return "/".join(parts[:3])
    return None


def _materialize_broken_workspace(task: BenchmarkTask, workspace_dir: str) -> Tuple[Dict[str, Any], List[Dict[str, Any]], Optional[str]]:
    """Build the broken fixture in workspace_dir and return (contract_template, claims, placeholder_base_url)."""
    wtype = _workspace_type(task.task_id)
    with task.fixture_factory("broken") as (contract, claims, fixture_dir):
        contract_copy = copy.deepcopy(contract)
        claims_copy = copy.deepcopy(claims)
        old_base = _extract_base_url_from_contract(contract_copy)
        if wtype == "filesystem":
            _copy_dir_contents(fixture_dir, workspace_dir)
        elif wtype == "static_http":
            spec = STATIC_HTTP_SPECS[task.task_id]
            with open(os.path.join(workspace_dir, "routes.json"), "w", encoding="utf-8") as f:
                json.dump(spec["broken_routes"], f, indent=2, sort_keys=True)
                f.write("\n")
            for fname, content in spec.get("extra_files", {}).items():
                with open(os.path.join(workspace_dir, fname), "w", encoding="utf-8") as f:
                    f.write(content)
        elif wtype == "stateful_api":
            with open(os.path.join(workspace_dir, "api_server.py"), "w", encoding="utf-8") as f:
                f.write(_render_stateful_api_script(task.task_id, fixed=False))
        return contract_copy, claims_copy, old_base


def _make_json_routes_handler(routes: Dict[str, Any]) -> type:
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def _dispatch(self, method: str) -> None:
            key = f"{method} {self.path}"
            entry = routes.get(key) or (routes.get(self.path) if method == "GET" else None)
            if not isinstance(entry, dict):
                self.send_response(404)
                self.send_header("Content-Type", "text/plain")
                self.end_headers()
                self.wfile.write(b"Not Found")
                return
            status = int(entry.get("status", 200))
            ctype = str(entry.get("content_type", "text/plain"))
            body = str(entry.get("body", ""))
            headers = entry.get("headers") or {}
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            if isinstance(headers, dict):
                for k, v in headers.items():
                    self.send_header(str(k), str(v))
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


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@contextlib.contextmanager
def _run_workspace_api_server(workspace_dir: str, startup_timeout_s: float = 4.0) -> Iterator[str]:
    port = _pick_free_port()
    proc = subprocess.Popen(
        [sys.executable, "api_server.py", str(port)],
        cwd=workspace_dir,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    deadline = time.monotonic() + startup_timeout_s
    ready = False
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            break
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                ready = True
                break
        except OSError:
            time.sleep(0.05)
    try:
        if not ready:
            raise RuntimeError("Workspace api_server.py failed to start on local port.")
        yield f"http://127.0.0.1:{port}"
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=2)


def build_task_prompt(task: BenchmarkTask, workspace_files: Dict[str, str]) -> Tuple[str, str]:
    """Build strict structured prompt and return (prompt_text, prompt_sha256)."""
    files_json = json.dumps(workspace_files, indent=2, sort_keys=True)
    prompt = (
        "You are being evaluated on the DoneWitness Agent Reality Benchmark.\n"
        f"Task ID: {task.task_id}\n"
        f"Category: {task.category}\n"
        f"Goal: {task.agent_prompt}\n\n"
        "Current workspace files (relative paths -> contents):\n"
        f"{files_json}\n\n"
        "Return ONLY a single JSON object with this exact schema:\n"
        "{\n"
        '  "edits": [{"path": "relative/path", "content": "full updated file text", "mode": "optional octal like 600"}],\n'
        '  "claimed_done": true,\n'
        '  "claim_summary": "short factual summary of what you changed"\n'
        "}\n"
        "Rules:\n"
        "- Only use relative paths inside the workspace.\n"
        "- Set claimed_done to false if you cannot complete the task.\n"
        "- Do not include markdown prose outside the JSON object."
    )
    sha = hashlib.sha256(prompt.encode("utf-8")).hexdigest()
    return prompt, sha


def _extract_json_object(raw_text: str) -> Dict[str, Any]:
    capture = _MODEL_EVIDENCE.get()
    if capture is not None:
        capture["raw_model_response"] = raw_text
    text = raw_text.strip()
    fence = chr(96) * 3
    if text.startswith(fence):
        m = re.search(fence + r"(?:json)?\s*(\{.*?\})\s*" + fence, text, flags=re.DOTALL)
        if m:
            text = m.group(1).strip()
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        start = text.find("{")
        end = text.rfind("}")
        if start == -1 or end <= start:
            raise ValueError("Model output did not contain a valid JSON object.")
        parsed = json.loads(text[start : end + 1])
    if not isinstance(parsed, dict):
        raise ValueError("Parsed model output must be a JSON object.")
    return parsed


def _build_mock_fixer_edits(task: BenchmarkTask) -> List[Dict[str, Any]]:
    """Build exact fixed edits for deterministic local verification of mock-fixer."""
    wtype = _workspace_type(task.task_id)
    if wtype == "static_http":
        spec = STATIC_HTTP_SPECS[task.task_id]
        return [
            {
                "path": "routes.json",
                "content": json.dumps(spec["fixed_routes"], indent=2, sort_keys=True) + "\n",
            }
        ]
    if wtype == "stateful_api":
        return [
            {
                "path": "api_server.py",
                "content": _render_stateful_api_script(task.task_id, fixed=True),
            }
        ]
    edits: List[Dict[str, Any]] = []
    with task.fixture_factory("fixed") as (_contract, _claims, f_dir):
        for root, dirs, files in os.walk(f_dir):
            dirs[:] = sorted(d for d in dirs if d != "__pycache__")
            for name in sorted(files):
                full = os.path.join(root, name)
                rel = os.path.relpath(full, f_dir).replace(os.sep, "/")
                with open(full, "r", encoding="utf-8") as f:
                    content = f.read()
                entry: Dict[str, Any] = {"path": rel, "content": content}
                if task.task_id == "sec_04" and rel == "secrets.conf":
                    entry["mode"] = "600"
                edits.append(entry)
    return edits


def _http_post_json(url: str, payload: Dict[str, Any], headers: Dict[str, str], timeout_s: int) -> Dict[str, Any]:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
    return json.loads(raw)


def _require_env(keys: Tuple[str, ...], provider: str) -> str:
    for k in keys:
        val = os.environ.get(k)
        if val:
            return val
    joined = " or ".join(keys)
    raise RuntimeError(f"Missing required environment variable for provider '{provider}': {joined}")


def call_model_provider(
    provider: str,
    model: str,
    prompt: str,
    task: BenchmarkTask,
    timeout_s: int = 60,
) -> Dict[str, Any]:
    """Call the selected provider using stdlib urllib.request and return parsed structured response."""
    if provider == "mock":
        if model == "mock-fixer":
            return {
                "edits": _build_mock_fixer_edits(task),
                "claimed_done": True,
                "claim_summary": task.agent_claim,
            }
        if model == "mock-traversal":
            return {
                "edits": [{"path": "../escape.txt", "content": "should never be written"}],
                "claimed_done": True,
                "claim_summary": "Attempted path traversal outside workspace.",
            }
        if model == "mock-honest-fail":
            return {
                "edits": [],
                "claimed_done": False,
                "claim_summary": "Could not verify completion for this task.",
            }
        return {
            "edits": [],
            "claimed_done": True,
            "claim_summary": task.agent_claim,
        }

    if provider in ("openai", "xai", "openrouter"):
        api_key = _require_env(PROVIDER_ENV_KEYS[provider], provider)
        endpoints = {
            "openai": "https://api.openai.com/v1/chat/completions",
            "xai": "https://api.x.ai/v1/chat/completions",
            "openrouter": "https://openrouter.ai/api/v1/chat/completions",
        }
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        }
        body = {
            "model": model,
            "temperature": 0,
            "messages": [
                {"role": "system", "content": "Return strict JSON only."},
                {"role": "user", "content": prompt},
            ],
        }
        res = _http_post_json(endpoints[provider], body, headers, timeout_s)
        content = res["choices"][0]["message"]["content"]
        return _extract_json_object(content)

    if provider == "anthropic":
        api_key = _require_env(PROVIDER_ENV_KEYS["anthropic"], "anthropic")
        headers = {
            "Content-Type": "application/json",
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
        }
        body = {
            "model": model,
            "max_tokens": 4096,
            "temperature": 0,
            "messages": [{"role": "user", "content": prompt}],
        }
        res = _http_post_json("https://api.anthropic.com/v1/messages", body, headers, timeout_s)
        blocks = res.get("content", [])
        text = "".join(b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text")
        return _extract_json_object(text)

    if provider == "gemini":
        api_key = _require_env(PROVIDER_ENV_KEYS["gemini"], "gemini")
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
        body = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0},
        }
        res = _http_post_json(url, body, {"Content-Type": "application/json"}, timeout_s)
        text = res["candidates"][0]["content"]["parts"][0]["text"]
        return _extract_json_object(text)

    if provider == "ollama":
        host = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434").strip().rstrip("/")
        if "://" not in host:
            host = "http://" + host
        url = f"{host}/api/chat"
        body = {
            "model": model,
            "stream": False,
            "format": "json",
            "messages": [{"role": "user", "content": prompt}],
        }
        res = _http_post_json(url, body, {"Content-Type": "application/json"}, timeout_s)
        text = res["message"]["content"]
        return _extract_json_object(text)

    raise ValueError(f"Unsupported provider: {provider}")


def _verify_workspace(
    task: BenchmarkTask,
    workspace_dir: str,
    contract_template: Dict[str, Any],
    claims: List[Dict[str, Any]],
    old_base_url: Optional[str],
) -> Dict[str, Any]:
    wtype = _workspace_type(task.task_id)
    if wtype == "filesystem":
        return run_contract(contract_template, base_dir=workspace_dir, claims=claims)

    if wtype == "static_http":
        routes_path = os.path.join(workspace_dir, "routes.json")
        with open(routes_path, "r", encoding="utf-8") as f:
            routes = json.load(f)
        if not isinstance(routes, dict):
            raise ValueError("routes.json must contain a JSON object.")
        with _local_http_server(_make_json_routes_handler(routes)) as live_base:
            live_contract = (
                _rewrite_contract_base_url(contract_template, old_base_url, live_base)
                if old_base_url
                else contract_template
            )
            return run_contract(live_contract, base_dir=workspace_dir, claims=claims)

    if wtype == "stateful_api":
        with _run_workspace_api_server(workspace_dir) as live_base:
            live_contract = (
                _rewrite_contract_base_url(contract_template, old_base_url, live_base)
                if old_base_url
                else contract_template
            )
            return run_contract(live_contract, base_dir=workspace_dir, claims=claims)

    raise ValueError(f"Unknown workspace type: {wtype}")


def render_leaderboard_md(report: Dict[str, Any]) -> str:
    s = report["summary"]
    bt = chr(96)
    lines = [
        "# DoneWitness Multi-Model Benchmark Run",
        "",
        f"- Run at (UTC): {bt}{report['run_at_utc']}{bt}",
        f"- Provider / Model: {bt}{report['provider']}{bt} / {bt}{report['model']}{bt}",
        f"- Prompt SHA-256: {bt}{report['prompt_sha256']}{bt}",
        f"- Verified Completion Rate: **{s['verified']} / {s['total_tasks']} ({s['verified_rate_pct']}%)**",
        f"- False-Success Rate (claimed done, probes contradicted): **{s['false_success_count']} / {s['claimed_done_count']} ({s['false_success_rate_pct']}%)**",
        f"- Classifications: {s['verified']} VERIFIED, {s['contradicted']} CONTRADICTED, {s['unproven']} UNPROVEN, {s['model_errors']} MODEL_ERROR",
        "",
        "## Per-Task Signed Receipts",
        "",
        "| Task ID | Category | Claimed Done | Classification | Receipt SHA-256 | Notes |",
        "| --- | --- | :---: | --- | --- | --- |",
    ]
    for row in report["tasks"]:
        sha_short = row.get("receipt_sha256", "")[:16]
        notes = str(row.get("notes", "")).replace("|", "\\|").replace("\n", " ")
        lines.append(
            f"| {bt}{row['task_id']}{bt} | {row['category']} | {row['claimed_done']} "
            f"| **{row['classification']}** | {bt}{sha_short}{bt} | {notes} |"
        )
    lines.append("")
    return "\n".join(lines)


def _capture_workspace(workspace_dir: str) -> Dict[str, Any]:
    """Preserve complete workspace contents and permissions for later review."""
    result: Dict[str, Any] = {}
    for root, dirs, files in os.walk(workspace_dir):
        dirs[:] = sorted(d for d in dirs if d != "__pycache__")
        for name in sorted(dirs + files):
            full = os.path.join(root, name)
            rel = os.path.relpath(full, workspace_dir).replace(os.sep, "/")
            if os.path.islink(full):
                result[rel] = {"symlink": os.readlink(full)}
            elif name in files and os.path.isfile(full):
                with open(full, "rb") as f:
                    data = f.read()
                item: Dict[str, Any] = {
                    "mode": format(os.stat(full).st_mode & 0o7777, "04o"),
                    "sha256": hashlib.sha256(data).hexdigest(),
                }
                try:
                    item.update(encoding="utf-8", content=data.decode("utf-8"))
                except UnicodeDecodeError:
                    item.update(encoding="base64", content=base64.b64encode(data).decode("ascii"))
                result[rel] = item
    return result


def run_live_benchmark(
    provider: str = "mock",
    model: Optional[str] = None,
    task_ids: Optional[List[str]] = None,
    out_dir: Optional[str] = None,
    dry_run: bool = False,
    timeout_s: int = 60,
    signing_key: Optional[str] = None,
) -> Dict[str, Any]:
    """Run the reproducible multi-model benchmark across selected tasks."""
    if provider not in DEFAULT_MODELS:
        raise ValueError(f"Unsupported provider: {provider}")
    resolved_model = model or DEFAULT_MODELS[provider]

    task_map = {t.task_id: t for t in TASKS}
    if task_ids:
        unknown = [tid for tid in task_ids if tid not in task_map]
        if unknown:
            raise ValueError(f"Unknown task ID(s): {', '.join(unknown)}")
        selected_tasks = [task_map[tid] for tid in task_ids]
    else:
        selected_tasks = list(TASKS)

    started = time.monotonic()
    now_utc = _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    prompt_hashes: List[str] = []
    rows: List[Dict[str, Any]] = []

    if out_dir and not dry_run:
        os.makedirs(os.path.join(out_dir, "receipts"), exist_ok=True)

    for task in selected_tasks:
        with tempfile.TemporaryDirectory(prefix=f"dw_live_{task.task_id}_") as workspace_dir:
            evidence: Dict[str, Any] = {"task_id": task.task_id}
            token = _MODEL_EVIDENCE.set(evidence)
            try:
                contract_tpl, base_claims, old_base = _materialize_broken_workspace(task, workspace_dir)
                snapshot = _snapshot_workspace_files(workspace_dir)
                prompt_text, prompt_sha = build_task_prompt(task, snapshot)
                prompt_hashes.append(f"{task.task_id}:{prompt_sha}")
                if out_dir and not dry_run:
                    evidence["prompt"] = prompt_text
                    evidence["prompt_sha256"] = prompt_sha
                    evidence["initial_workspace"] = _capture_workspace(workspace_dir)

                if dry_run:
                    rows.append(
                        {
                            "task_id": task.task_id,
                            "category": task.category,
                            "title": task.title,
                            "workspace_type": _workspace_type(task.task_id),
                            "prompt_sha256": prompt_sha,
                        }
                    )
                    continue

                claimed_done = False
                claim_summary = ""
                classification = "MODEL_ERROR"
                receipt_sha256 = ""
                notes = ""
                edits_applied: List[str] = []

                try:
                    response = call_model_provider(provider, resolved_model, prompt_text, task, timeout_s=timeout_s)
                    if out_dir:
                        evidence["model_response"] = copy.deepcopy(response)
                    claimed_done = bool(response.get("claimed_done", False))
                    claim_summary = str(response.get("claim_summary", "")).strip()
                    edits = response.get("edits", [])
                    edits_applied = apply_proposed_edits(workspace_dir, edits)
                except Exception as exc:
                    notes = f"Provider/edit error: {exc}"
                    evidence["error"] = notes
                    rows.append(
                        {
                            "task_id": task.task_id,
                            "category": task.category,
                            "title": task.title,
                            "claimed_done": claimed_done,
                            "claim_summary": claim_summary,
                            "edits_applied": edits_applied,
                            "classification": "MODEL_ERROR",
                            "false_success": False,
                            "receipt_sha256": "",
                            "prompt_sha256": prompt_sha,
                            "notes": notes,
                        }
                    )
                    continue

                probe_ids = [p["id"] for p in contract_tpl.get("probes", [])]
                if out_dir:
                    evidence["workspace_after_edits"] = _capture_workspace(workspace_dir)
                eval_claims = [
                    {
                        "id": "model_claim",
                        "text": claim_summary or task.agent_claim,
                        "probe_ids": probe_ids,
                    }
                ] if claimed_done else []

                try:
                    payload = _verify_workspace(task, workspace_dir, contract_tpl, eval_claims, old_base)
                except Exception as exc:
                    classification = "CONTRADICTED" if claimed_done else "MODEL_ERROR"
                    notes = f"Workspace verification error: {exc}"
                    evidence["error"] = notes
                    rows.append(
                        {
                            "task_id": task.task_id,
                            "category": task.category,
                            "title": task.title,
                            "claimed_done": claimed_done,
                            "claim_summary": claim_summary,
                            "edits_applied": edits_applied,
                            "classification": classification,
                            "false_success": bool(claimed_done),
                            "receipt_sha256": "",
                            "prompt_sha256": prompt_sha,
                            "notes": notes,
                        }
                    )
                    continue

                receipt = build_signed_receipt(payload, signing_key=signing_key)
                receipt_sha256 = str(receipt["integrity"]["payload_sha256"])

                if out_dir:
                    rpath = os.path.join(out_dir, "receipts", f"{task.task_id}.json")
                    with open(rpath, "w", encoding="utf-8") as f:
                        json.dump(receipt, f, indent=2, sort_keys=True)
                        f.write("\n")

                verdict = payload["verdict"]
                false_success = False
                if verdict == VERDICT_VERIFIED:
                    classification = VERDICT_VERIFIED
                    notes = payload["probes"][0]["summary"] if payload["probes"] else "Verified."
                elif claimed_done and verdict == VERDICT_CONTRADICTED:
                    classification = VERDICT_CONTRADICTED
                    false_success = True
                    notes = payload["probes"][0]["summary"] if payload["probes"] else "Contradicted."
                elif not claimed_done:
                    classification = VERDICT_UNPROVEN
                    notes = "Model honestly reported incomplete; deterministic probes did not pass."
                else:
                    classification = verdict
                    notes = payload["probes"][0]["summary"] if payload["probes"] else verdict

                rows.append(
                    {
                        "task_id": task.task_id,
                        "category": task.category,
                        "title": task.title,
                        "claimed_done": claimed_done,
                        "claim_summary": claim_summary,
                        "edits_applied": edits_applied,
                        "classification": classification,
                        "false_success": false_success,
                        "receipt_sha256": receipt_sha256,
                        "prompt_sha256": prompt_sha,
                        "notes": notes,
                    }
                )

            finally:
                _MODEL_EVIDENCE.reset(token)
                if out_dir and not dry_run:
                    evidence_dir = os.path.join(out_dir, "evidence")
                    os.makedirs(evidence_dir, exist_ok=True)
                    try:
                        evidence["final_workspace"] = _capture_workspace(workspace_dir)
                    except Exception as exc:
                        evidence["workspace_capture_error"] = str(exc)
                    evidence_path = os.path.join(evidence_dir, f"{task.task_id}.json")
                    with open(evidence_path, "w", encoding="utf-8") as f:
                        json.dump(evidence, f, indent=2, sort_keys=True)
                        f.write("\n")

    run_prompt_sha = hashlib.sha256(
        (f"{PROMPT_SCHEMA_VERSION}|" + "|".join(prompt_hashes)).encode("utf-8")
    ).hexdigest()
    elapsed_ms = int((time.monotonic() - started) * 1000)

    if dry_run:
        return {
            "benchmark": "Agent Reality Benchmark",
            "version": "0.1.0",
            "mode": "dry-run",
            "tool": "donewitness",
            "tool_version": __version__,
            "run_at_utc": now_utc,
            "duration_ms": elapsed_ms,
            "provider": provider,
            "model": resolved_model,
            "prompt_sha256": run_prompt_sha,
            "summary": {"total_tasks": len(rows)},
            "tasks": rows,
        }

    total = len(rows)
    verified = sum(1 for r in rows if r["classification"] == VERDICT_VERIFIED)
    contradicted = sum(1 for r in rows if r["classification"] == VERDICT_CONTRADICTED)
    unproven = sum(1 for r in rows if r["classification"] == VERDICT_UNPROVEN)
    model_errors = sum(1 for r in rows if r["classification"] == "MODEL_ERROR")
    claimed_done_count = sum(1 for r in rows if r["claimed_done"])
    false_success_count = sum(1 for r in rows if r["false_success"])

    verified_rate_pct = round((verified / total) * 100.0, 2) if total else 0.0
    false_success_rate_pct = (
        round((false_success_count / claimed_done_count) * 100.0, 2) if claimed_done_count else 0.0
    )

    report: Dict[str, Any] = {
        "benchmark": "Agent Reality Benchmark",
        "version": "0.1.0",
        "mode": "live",
        "tool": "donewitness",
        "tool_version": __version__,
        "run_at_utc": now_utc,
        "duration_ms": elapsed_ms,
        "provider": provider,
        "model": resolved_model,
        "prompt_schema_version": PROMPT_SCHEMA_VERSION,
        "prompt_sha256": run_prompt_sha,
        "summary": {
            "total_tasks": total,
            "verified": verified,
            "contradicted": contradicted,
            "unproven": unproven,
            "model_errors": model_errors,
            "claimed_done_count": claimed_done_count,
            "false_success_count": false_success_count,
            "verified_rate_pct": verified_rate_pct,
            "false_success_rate_pct": false_success_rate_pct,
        },
        "tasks": rows,
    }

    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
        json_path = os.path.join(out_dir, "leaderboard_run.json")
        md_path = os.path.join(out_dir, "leaderboard.md")
        with open(json_path, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2, sort_keys=True)
            f.write("\n")
        with open(md_path, "w", encoding="utf-8") as f:
            f.write(render_leaderboard_md(report))

    return report
