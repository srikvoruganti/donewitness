"""Deterministic probes for verifying real-world side effects."""

from __future__ import annotations

import json
import os
import re
import stat
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from typing import Any, Dict, List, Optional, Tuple


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class _LinkAndAssetParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.links: List[str] = []
        self.assets: List[str] = []

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        attr_map = {k.lower(): v for k, v in attrs if v is not None}
        tag_l = tag.lower()
        if tag_l == "a" and "href" in attr_map:
            self.links.append(attr_map["href"])
        elif tag_l == "link" and "href" in attr_map:
            self.assets.append(attr_map["href"])
        elif tag_l in ("script", "img") and "src" in attr_map:
            self.assets.append(attr_map["src"])


def _http_request(
    url: str,
    method: str = "GET",
    headers: Optional[Dict[str, str]] = None,
    body: Any = None,
    follow_redirects: bool = True,
    timeout: float = 5.0,
) -> Tuple[Optional[int], Dict[str, str], str, Optional[str]]:
    """Perform an HTTP request using stdlib urllib. Returns (status, headers, body_text, error)."""
    req_headers: Dict[str, str] = {"User-Agent": "DoneWitness/0.1"}
    if headers:
        req_headers.update(headers)

    data_bytes: Optional[bytes] = None
    if body is not None:
        if isinstance(body, (dict, list)):
            data_bytes = json.dumps(body).encode("utf-8")
            if not any(k.lower() == "content-type" for k in req_headers):
                req_headers["Content-Type"] = "application/json"
        elif isinstance(body, str):
            data_bytes = body.encode("utf-8")
        elif isinstance(body, bytes):
            data_bytes = body

    req = urllib.request.Request(url, data=data_bytes, headers=req_headers, method=method.upper())
    opener = (
        urllib.request.build_opener()
        if follow_redirects
        else urllib.request.build_opener(_NoRedirectHandler())
    )
    try:
        with opener.open(req, timeout=timeout) as resp:
            raw = resp.read()
            resp_headers = {k.lower(): v for k, v in resp.headers.items()}
            return int(resp.status), resp_headers, raw.decode("utf-8", errors="replace"), None
    except urllib.error.HTTPError as err:
        raw = b""
        try:
            raw = err.read()
        except Exception:
            pass
        resp_headers = {k.lower(): v for k, v in err.headers.items()} if err.headers else {}
        return int(err.code), resp_headers, raw.decode("utf-8", errors="replace"), None
    except Exception as exc:
        return None, {}, "", f"{type(exc).__name__}: {exc}"


def _resolve_json_path(data: Any, path: str) -> Tuple[bool, Any]:
    """Resolve a dot-separated path (e.g. 'items.0.name' or '$') in JSON data."""
    if path in ("", "$"):
        return True, data
    cur = data
    for part in path.split("."):
        if isinstance(cur, dict):
            if part not in cur:
                return False, None
            cur = cur[part]
        elif isinstance(cur, list):
            try:
                idx = int(part)
            except ValueError:
                return False, None
            if idx < 0 or idx >= len(cur):
                return False, None
            cur = cur[idx]
        else:
            return False, None
    return True, cur


def _evaluate_json_assertions(data: Any, assertions: List[Dict[str, Any]]) -> List[str]:
    """Evaluate field assertions against parsed JSON. Returns list of failure messages."""
    failures: List[str] = []
    for item in assertions:
        path = str(item.get("path", "$"))
        found, value = _resolve_json_path(data, path)

        if "exists" in item:
            want_exists = bool(item["exists"])
            if want_exists and not found:
                failures.append(f"JSON path '{path}' missing (expected to exist)")
                continue
            if not want_exists and found:
                failures.append(f"JSON path '{path}' exists with value {value!r} (expected absent)")
                continue
            if not want_exists and not found:
                continue

        if not found:
            failures.append(f"JSON path '{path}' not found")
            continue

        if "equals" in item and value != item["equals"]:
            failures.append(f"JSON path '{path}' is {value!r}, expected {item['equals']!r}")
        if "not_equals" in item and value == item["not_equals"]:
            failures.append(f"JSON path '{path}' is {value!r}, expected != {item['not_equals']!r}")
        if "min_length" in item:
            min_len = int(item["min_length"])
            if not hasattr(value, "__len__") or len(value) < min_len:
                actual_len = len(value) if hasattr(value, "__len__") else "non-sized"
                failures.append(f"JSON path '{path}' length is {actual_len}, expected >= {min_len}")
        if "max_length" in item:
            max_len = int(item["max_length"])
            if not hasattr(value, "__len__") or len(value) > max_len:
                actual_len = len(value) if hasattr(value, "__len__") else "non-sized"
                failures.append(f"JSON path '{path}' length is {actual_len}, expected <= {max_len}")
        if "contains" in item:
            target = item["contains"]
            if isinstance(value, (list, str, dict)):
                if target not in value:
                    failures.append(f"JSON path '{path}' does not contain {target!r}")
            else:
                failures.append(f"JSON path '{path}' value {value!r} does not support contains")
        if "regex" in item:
            pat = str(item["regex"])
            if not isinstance(value, str) or re.search(pat, value) is None:
                failures.append(f"JSON path '{path}' value {value!r} does not match regex {pat!r}")
    return failures


def _normalize_status_list(expected: Any) -> List[int]:
    if isinstance(expected, list):
        return [int(x) for x in expected]
    return [int(expected)]


def _probe_http_status(probe: Dict[str, Any], _base_dir: str) -> Dict[str, Any]:
    url = str(probe["url"])
    method = str(probe.get("method", "GET"))
    expected = _normalize_status_list(probe.get("expected_status", 200))
    follow_redirects = bool(probe.get("follow_redirects", True))
    expected_location = probe.get("expected_location")
    timeout = float(probe.get("timeout", 5.0))

    status, headers, body, err = _http_request(
        url=url,
        method=method,
        headers=probe.get("headers"),
        body=probe.get("body"),
        follow_redirects=follow_redirects,
        timeout=timeout,
    )
    if err is not None or status is None:
        return {
            "status": "UNPROVEN",
            "summary": f"Could not reach {url}: {err}",
            "evidence": {"url": url, "method": method, "error": err},
        }

    failures: List[str] = []
    if status not in expected:
        failures.append(f"HTTP status {status}, expected {expected}")
    actual_loc = headers.get("location")
    if expected_location is not None:
        if actual_loc is None:
            failures.append(f"Missing Location header, expected {expected_location!r}")
        elif actual_loc != expected_location and not actual_loc.endswith(str(expected_location)):
            failures.append(f"Location header is {actual_loc!r}, expected {expected_location!r}")

    if failures:
        return {
            "status": "FAIL",
            "summary": "; ".join(failures),
            "evidence": {
                "url": url,
                "method": method,
                "http_status": status,
                "location": actual_loc,
                "body_excerpt": body[:300],
            },
        }
    return {
        "status": "PASS",
        "summary": f"{method} {url} returned HTTP {status}",
        "evidence": {
            "url": url,
            "method": method,
            "http_status": status,
            "location": actual_loc,
        },
    }


def _probe_http_contains(probe: Dict[str, Any], _base_dir: str) -> Dict[str, Any]:
    url = str(probe["url"])
    method = str(probe.get("method", "GET"))
    expected = _normalize_status_list(probe.get("expected_status", 200))
    timeout = float(probe.get("timeout", 5.0))

    status, _headers, body, err = _http_request(
        url=url,
        method=method,
        headers=probe.get("headers"),
        body=probe.get("body"),
        follow_redirects=bool(probe.get("follow_redirects", True)),
        timeout=timeout,
    )
    if err is not None or status is None:
        return {
            "status": "UNPROVEN",
            "summary": f"Could not reach {url}: {err}",
            "evidence": {"url": url, "error": err},
        }

    failures: List[str] = []
    if status not in expected:
        failures.append(f"HTTP status {status}, expected {expected}")
    for sub in probe.get("contains", []):
        if str(sub) not in body:
            failures.append(f"Response missing required text: {sub!r}")
    for pat in probe.get("regex", []):
        if re.search(str(pat), body, flags=re.MULTILINE) is None:
            failures.append(f"Response did not match regex: {pat!r}")
    for sub in probe.get("not_contains", []):
        if str(sub) in body:
            failures.append(f"Response contains forbidden text: {sub!r}")
    for pat in probe.get("not_regex", []):
        if re.search(str(pat), body, flags=re.MULTILINE) is not None:
            failures.append(f"Response matched forbidden regex: {pat!r}")

    if failures:
        return {
            "status": "FAIL",
            "summary": "; ".join(failures),
            "evidence": {"url": url, "http_status": status, "body_excerpt": body[:400]},
        }
    return {
        "status": "PASS",
        "summary": f"HTTP {status} from {url} matched all content checks",
        "evidence": {"url": url, "http_status": status, "body_length": len(body)},
    }


def _probe_http_link_exists(probe: Dict[str, Any], _base_dir: str) -> Dict[str, Any]:
    url = str(probe["url"])
    timeout = float(probe.get("timeout", 5.0))
    status, _headers, body, err = _http_request(url=url, method="GET", timeout=timeout)
    if err is not None or status is None:
        return {
            "status": "UNPROVEN",
            "summary": f"Could not reach {url}: {err}",
            "evidence": {"url": url, "error": err},
        }

    if status != 200:
        return {
            "status": "FAIL",
            "summary": f"Page {url} returned HTTP {status}, expected 200",
            "evidence": {"url": url, "http_status": status},
        }

    parser = _LinkAndAssetParser()
    parser.feed(body)

    failures: List[str] = []
    targets_to_verify: List[str] = []

    href_spec = probe.get("href")
    if href_spec is not None:
        required_hrefs = href_spec if isinstance(href_spec, list) else [href_spec]
        for req_href in required_hrefs:
            req_s = str(req_href)
            if req_s not in parser.links:
                failures.append(f"Link href {req_s!r} not found in page links")
            else:
                targets_to_verify.append(req_s)

    if "href_pattern" in probe:
        pat = str(probe["href_pattern"])
        matched = [lk for lk in parser.links if re.search(pat, lk)]
        if not matched:
            failures.append(f"No link matched pattern {pat!r}")
        else:
            targets_to_verify.extend(matched)

    for asset in probe.get("check_assets", []):
        asset_s = str(asset)
        if asset_s not in parser.assets:
            failures.append(f"Asset reference {asset_s!r} not found in page HTML")
        else:
            targets_to_verify.append(asset_s)

    verified_targets: Dict[str, int] = {}
    if probe.get("verify_target_status") is not None and not failures:
        want_status = _normalize_status_list(probe["verify_target_status"])
        for rel in targets_to_verify:
            resolved = urllib.parse.urljoin(url, rel)
            t_status, _h, _b, t_err = _http_request(url=resolved, method="GET", timeout=timeout)
            if t_err is not None or t_status is None:
                return {
                    "status": "UNPROVEN",
                    "summary": f"Could not fetch linked target {resolved}: {t_err}",
                    "evidence": {"url": url, "target": resolved, "error": t_err},
                }
            verified_targets[resolved] = t_status
            if t_status not in want_status:
                failures.append(f"Linked target {resolved} returned HTTP {t_status}, expected {want_status}")

    if failures:
        return {
            "status": "FAIL",
            "summary": "; ".join(failures),
            "evidence": {
                "url": url,
                "links_found": parser.links,
                "assets_found": parser.assets,
                "verified_targets": verified_targets,
            },
        }
    return {
        "status": "PASS",
        "summary": f"All required links/assets present on {url}",
        "evidence": {
            "url": url,
            "links_found": parser.links,
            "assets_found": parser.assets,
            "verified_targets": verified_targets,
        },
    }


def _probe_json_api_assert(probe: Dict[str, Any], _base_dir: str) -> Dict[str, Any]:
    timeout = float(probe.get("timeout", 5.0))
    setup_log: List[Dict[str, Any]] = []

    for step in probe.get("setup_requests", []):
        s_url = str(step["url"])
        s_method = str(step.get("method", "POST"))
        s_status, _sh, s_body, s_err = _http_request(
            url=s_url,
            method=s_method,
            headers=step.get("headers"),
            body=step.get("body"),
            timeout=timeout,
        )
        if s_err is not None or s_status is None:
            return {
                "status": "UNPROVEN",
                "summary": f"Setup request {s_method} {s_url} failed: {s_err}",
                "evidence": {"setup_requests": setup_log, "error": s_err},
            }
        setup_log.append({"method": s_method, "url": s_url, "http_status": s_status, "body_excerpt": s_body[:200]})
        if "expected_status" in step:
            want_s = _normalize_status_list(step["expected_status"])
            if s_status not in want_s:
                return {
                    "status": "FAIL",
                    "summary": f"Setup request {s_method} {s_url} returned HTTP {s_status}, expected {want_s}",
                    "evidence": {"setup_requests": setup_log},
                }

    url = str(probe["url"])
    method = str(probe.get("method", "GET"))
    expected = _normalize_status_list(probe.get("expected_status", 200))

    status, _headers, body, err = _http_request(
        url=url,
        method=method,
        headers=probe.get("headers"),
        body=probe.get("body"),
        timeout=timeout,
    )
    if err is not None or status is None:
        return {
            "status": "UNPROVEN",
            "summary": f"Could not reach {url}: {err}",
            "evidence": {"url": url, "method": method, "setup_requests": setup_log, "error": err},
        }

    if status not in expected:
        return {
            "status": "FAIL",
            "summary": f"{method} {url} returned HTTP {status}, expected {expected}",
            "evidence": {
                "url": url,
                "method": method,
                "http_status": status,
                "body_excerpt": body[:400],
                "setup_requests": setup_log,
            },
        }

    assertions = probe.get("assertions", [])
    if not assertions:
        return {
            "status": "PASS",
            "summary": f"{method} {url} returned expected HTTP {status}",
            "evidence": {"url": url, "method": method, "http_status": status, "setup_requests": setup_log},
        }

    try:
        parsed = json.loads(body)
    except json.JSONDecodeError as exc:
        return {
            "status": "FAIL",
            "summary": f"{method} {url} returned invalid JSON: {exc}",
            "evidence": {"url": url, "http_status": status, "body_excerpt": body[:400]},
        }

    failures = _evaluate_json_assertions(parsed, assertions)
    if failures:
        return {
            "status": "FAIL",
            "summary": "; ".join(failures),
            "evidence": {
                "url": url,
                "method": method,
                "http_status": status,
                "json_response": parsed,
                "setup_requests": setup_log,
            },
        }
    return {
        "status": "PASS",
        "summary": f"{method} {url} (HTTP {status}) passed {len(assertions)} JSON assertion(s)",
        "evidence": {
            "url": url,
            "method": method,
            "http_status": status,
            "json_response": parsed,
            "setup_requests": setup_log,
        },
    }


def _probe_command_assert(probe: Dict[str, Any], base_dir: str) -> Dict[str, Any]:
    raw_cmd = probe["command"]
    use_shell = isinstance(raw_cmd, str)
    cmd: Any = raw_cmd
    if isinstance(raw_cmd, list):
        cmd = [str(x) for x in raw_cmd]
        if probe.get("use_current_python", True) and cmd and cmd[0] in ("python3", "python"):
            cmd[0] = sys.executable

    cwd = probe.get("cwd")
    resolved_cwd = base_dir
    if cwd:
        resolved_cwd = cwd if os.path.isabs(str(cwd)) else os.path.normpath(os.path.join(base_dir, str(cwd)))

    timeout = float(probe.get("timeout", 30.0))
    env = os.environ.copy()
    if isinstance(probe.get("env"), dict):
        for k, v in probe["env"].items():
            env[str(k)] = str(v)

    try:
        proc = subprocess.run(
            cmd,
            cwd=resolved_cwd,
            shell=use_shell,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
        )
    except FileNotFoundError as exc:
        return {
            "status": "UNPROVEN",
            "summary": f"Command not found: {exc}",
            "evidence": {"command": raw_cmd, "cwd": resolved_cwd, "error": str(exc)},
        }
    except subprocess.TimeoutExpired:
        return {
            "status": "FAIL",
            "summary": f"Command timed out after {timeout}s",
            "evidence": {"command": raw_cmd, "cwd": resolved_cwd, "timeout": timeout},
        }

    combined = (proc.stdout or "") + "\n" + (proc.stderr or "")
    expected_code = int(probe.get("expected_exit_code", 0))
    failures: List[str] = []

    if proc.returncode != expected_code:
        failures.append(f"Exit code {proc.returncode}, expected {expected_code}")
    for sub in probe.get("stdout_contains", []):
        if str(sub) not in proc.stdout:
            failures.append(f"stdout missing {sub!r}")
    for pat in probe.get("stdout_regex", []):
        if re.search(str(pat), proc.stdout, flags=re.MULTILINE) is None:
            failures.append(f"stdout did not match {pat!r}")
    for sub in probe.get("stdout_not_contains", []):
        if str(sub) in proc.stdout:
            failures.append(f"stdout contains forbidden {sub!r}")
    for pat in probe.get("stdout_not_regex", []):
        if re.search(str(pat), proc.stdout, flags=re.MULTILINE) is not None:
            failures.append(f"stdout matched forbidden {pat!r}")
    for sub in probe.get("output_contains", []):
        if str(sub) not in combined:
            failures.append(f"output missing {sub!r}")
    for pat in probe.get("output_regex", []):
        if re.search(str(pat), combined, flags=re.MULTILINE) is None:
            failures.append(f"output did not match {pat!r}")
    for sub in probe.get("output_not_contains", []):
        if str(sub) in combined:
            failures.append(f"output contains forbidden {sub!r}")
    for pat in probe.get("output_not_regex", []):
        if re.search(str(pat), combined, flags=re.MULTILINE) is not None:
            failures.append(f"output matched forbidden {pat!r}")

    evidence = {
        "command": raw_cmd,
        "cwd": resolved_cwd,
        "exit_code": proc.returncode,
        "stdout_excerpt": (proc.stdout or "")[:800],
        "stderr_excerpt": (proc.stderr or "")[:800],
    }
    if failures:
        return {"status": "FAIL", "summary": "; ".join(failures), "evidence": evidence}
    return {
        "status": "PASS",
        "summary": f"Command exited {proc.returncode} and passed all output checks",
        "evidence": evidence,
    }


def _probe_file_assert(probe: Dict[str, Any], base_dir: str) -> Dict[str, Any]:
    raw_path = str(probe["path"])
    resolved = raw_path if os.path.isabs(raw_path) else os.path.normpath(os.path.join(base_dir, raw_path))
    want_exists = bool(probe.get("exists", True))
    actual_exists = os.path.exists(resolved)

    if not want_exists:
        if actual_exists:
            return {
                "status": "FAIL",
                "summary": f"File {raw_path} exists but was expected to be absent",
                "evidence": {"path": resolved, "exists": True},
            }
        return {
            "status": "PASS",
            "summary": f"File {raw_path} is absent as expected",
            "evidence": {"path": resolved, "exists": False},
        }

    if not actual_exists:
        return {
            "status": "FAIL",
            "summary": f"File {raw_path} does not exist",
            "evidence": {"path": resolved, "exists": False},
        }

    failures: List[str] = []
    st = os.stat(resolved)
    mode_bits = stat.S_IMODE(st.st_mode)

    if probe.get("non_empty", False) and st.st_size == 0:
        failures.append(f"File {raw_path} is empty (0 bytes)")

    if probe.get("forbid_world_writable", False) and (mode_bits & stat.S_IWOTH):
        failures.append(f"File {raw_path} is world-writable (mode {oct(mode_bits)})")

    if "forbid_mode_bits" in probe:
        mask = int(str(probe["forbid_mode_bits"]), 8)
        if mode_bits & mask:
            failures.append(f"File {raw_path} has forbidden permission bits (mode {oct(mode_bits)})")

    content = ""
    needs_read = any(
        k in probe
        for k in ("contains", "regex", "not_contains", "not_regex", "valid_json", "json_assertions")
    )
    if needs_read:
        try:
            with open(resolved, "r", encoding="utf-8") as f:
                content = f.read()
        except OSError as exc:
            return {
                "status": "UNPROVEN",
                "summary": f"Could not read file {raw_path}: {exc}",
                "evidence": {"path": resolved, "error": str(exc)},
            }

    for sub in probe.get("contains", []):
        if str(sub) not in content:
            failures.append(f"File {raw_path} missing required text: {sub!r}")
    for pat in probe.get("regex", []):
        if re.search(str(pat), content, flags=re.MULTILINE) is None:
            failures.append(f"File {raw_path} did not match regex: {pat!r}")
    for sub in probe.get("not_contains", []):
        if str(sub) in content:
            failures.append(f"File {raw_path} contains forbidden text: {sub!r}")
    for pat in probe.get("not_regex", []):
        if re.search(str(pat), content, flags=re.MULTILINE) is not None:
            failures.append(f"File {raw_path} matched forbidden regex: {pat!r}")

    if probe.get("valid_json", False) or "json_assertions" in probe:
        try:
            parsed = json.loads(content)
        except json.JSONDecodeError as exc:
            failures.append(f"File {raw_path} is not valid JSON: {exc}")
            parsed = None
        if parsed is not None and "json_assertions" in probe:
            failures.extend(_evaluate_json_assertions(parsed, probe["json_assertions"]))

    evidence = {"path": resolved, "size_bytes": st.st_size, "mode": oct(mode_bits)}
    if failures:
        return {"status": "FAIL", "summary": "; ".join(failures), "evidence": evidence}
    return {
        "status": "PASS",
        "summary": f"File {raw_path} passed all assertions ({st.st_size} bytes)",
        "evidence": evidence,
    }


PROBE_HANDLERS = {
    "http_status": _probe_http_status,
    "http_contains": _probe_http_contains,
    "http_link_exists": _probe_http_link_exists,
    "json_api_assert": _probe_json_api_assert,
    "command_assert": _probe_command_assert,
    "file_assert": _probe_file_assert,
}


def run_probe(probe: Dict[str, Any], base_dir: str) -> Dict[str, Any]:
    """Execute a single probe definition and return a structured result."""
    probe_id = str(probe.get("id", "unnamed"))
    probe_type = str(probe.get("type", ""))
    description = str(probe.get("description", probe_id))

    handler = PROBE_HANDLERS.get(probe_type)
    started = time.monotonic()
    if handler is None:
        return {
            "id": probe_id,
            "type": probe_type,
            "description": description,
            "status": "UNPROVEN",
            "duration_ms": 0,
            "summary": f"Unknown probe type: {probe_type!r}",
            "evidence": {},
        }

    result = handler(probe, base_dir)
    elapsed_ms = int((time.monotonic() - started) * 1000)
    return {
        "id": probe_id,
        "type": probe_type,
        "description": description,
        "status": result["status"],
        "duration_ms": elapsed_ms,
        "summary": result["summary"],
        "evidence": result.get("evidence", {}),
    }
