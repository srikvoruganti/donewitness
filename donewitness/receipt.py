"""Signed JSON receipts and standalone HTML report rendering."""

from __future__ import annotations

import hashlib
import hmac
import html
import json
import os
from typing import Any, Dict, Optional, Tuple


def canonical_json_bytes(payload: Dict[str, Any]) -> bytes:
    """Serialize a dict deterministically for hashing and signing."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


def build_signed_receipt(
    payload: Dict[str, Any],
    signing_key: Optional[str] = None,
) -> Dict[str, Any]:
    """Wrap a verification payload with a SHA-256 digest and optional HMAC-SHA256 signature."""
    raw = canonical_json_bytes(payload)
    digest = hashlib.sha256(raw).hexdigest()
    integrity: Dict[str, Any] = {
        "algorithm": "sha256",
        "payload_sha256": digest,
        "signed_with_hmac": False,
    }
    if signing_key:
        sig = hmac.new(signing_key.encode("utf-8"), raw, hashlib.sha256).hexdigest()
        integrity["hmac_sha256"] = sig
        integrity["signed_with_hmac"] = True

    return {
        "payload": payload,
        "integrity": integrity,
    }


def verify_receipt(
    receipt: Dict[str, Any],
    signing_key: Optional[str] = None,
) -> Tuple[bool, str]:
    """Verify SHA-256 integrity and optional HMAC-SHA256 signature of a receipt."""
    if not isinstance(receipt, dict) or "payload" not in receipt or "integrity" not in receipt:
        return False, "Receipt missing required 'payload' or 'integrity' fields"

    payload = receipt["payload"]
    integrity = receipt["integrity"]
    raw = canonical_json_bytes(payload)
    computed_sha = hashlib.sha256(raw).hexdigest()
    recorded_sha = integrity.get("payload_sha256")

    if not recorded_sha or not hmac.compare_digest(str(computed_sha), str(recorded_sha)):
        return False, f"SHA-256 mismatch: expected {recorded_sha}, computed {computed_sha}"

    if integrity.get("signed_with_hmac"):
        recorded_hmac = integrity.get("hmac_sha256")
        if signing_key:
            computed_hmac = hmac.new(signing_key.encode("utf-8"), raw, hashlib.sha256).hexdigest()
            if not recorded_hmac or not hmac.compare_digest(str(computed_hmac), str(recorded_hmac)):
                return False, "HMAC-SHA256 signature mismatch"
            return True, f"SHA-256 and HMAC-SHA256 verified ({computed_sha[:16]}...)"
        return True, f"SHA-256 verified ({computed_sha[:16]}...); HMAC present (provide signing key to verify HMAC)"

    return True, f"SHA-256 verified ({computed_sha[:16]}...)"


def render_receipt_html(receipt: Dict[str, Any]) -> str:
    """Render a clean, standalone HTML report for a signed receipt."""
    p = receipt["payload"]
    integrity = receipt["integrity"]
    verdict = str(p.get("verdict", "UNPROVEN"))
    badge_color = {
        "VERIFIED": "#15803d",
        "CONTRADICTED": "#b91c1c",
        "UNPROVEN": "#b45309",
    }.get(verdict, "#374151")

    counts = p.get("counts", {})
    claims = p.get("claims", [])
    probes = p.get("probes", [])

    claim_rows = []
    for c in claims:
        cv = str(c.get("verdict", "UNPROVEN"))
        cc = {"VERIFIED": "#15803d", "CONTRADICTED": "#b91c1c", "UNPROVEN": "#b45309"}.get(cv, "#374151")
        claim_rows.append(
            "<tr>"
            f"<td><code>{html.escape(str(c.get('id', '')))}</code></td>"
            f"<td>{html.escape(str(c.get('claim', '')))}</td>"
            f"<td><span class='pill' style='background:{cc}'>{html.escape(cv)}</span></td>"
            f"<td>{html.escape(str(c.get('reason', '')))}</td>"
            "</tr>"
        )

    probe_rows = []
    for r in probes:
        st = str(r.get("status", "UNPROVEN"))
        sc = {"PASS": "#15803d", "FAIL": "#b91c1c", "UNPROVEN": "#b45309"}.get(st, "#374151")
        ev_json = json.dumps(r.get("evidence", {}), indent=2, sort_keys=True)
        probe_rows.append(
            "<tr>"
            f"<td><code>{html.escape(str(r.get('id', '')))}</code></td>"
            f"<td><code>{html.escape(str(r.get('type', '')))}</code></td>"
            f"<td><span class='pill' style='background:{sc}'>{html.escape(st)}</span></td>"
            f"<td>{html.escape(str(r.get('summary', '')))}<details><summary>Evidence</summary>"
            f"<pre>{html.escape(ev_json)}</pre></details></td>"
            f"<td>{int(r.get('duration_ms', 0))} ms</td>"
            "</tr>"
        )

    claims_section = ""
    if claim_rows:
        claims_section = (
            "<h2>Agent Claims vs. Observed Reality</h2>"
            "<table><thead><tr><th>ID</th><th>Agent Claim</th><th>Verdict</th><th>Evidence Summary</th></tr></thead>"
            f"<tbody>{''.join(claim_rows)}</tbody></table>"
        )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>DoneWitness Receipt: {html.escape(str(p.get('contract_name', '')))}</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; margin: 0; padding: 24px; background: #f8fafc; color: #0f172a; }}
  .wrap {{ max-width: 980px; margin: 0 auto; background: #ffffff; border: 1px solid #e2e8f0; border-radius: 10px; padding: 28px; box-shadow: 0 1px 3px rgba(0,0,0,0.06); }}
  .head {{ display: flex; justify-content: space-between; align-items: flex-start; gap: 16px; border-bottom: 1px solid #e2e8f0; padding-bottom: 16px; margin-bottom: 20px; }}
  h1 {{ margin: 0 0 6px 0; font-size: 22px; }}
  h2 {{ margin: 24px 0 10px 0; font-size: 16px; color: #1e293b; }}
  .meta {{ color: #475569; font-size: 13px; }}
  .badge {{ color: #ffffff; font-weight: 700; padding: 8px 14px; border-radius: 8px; font-size: 14px; letter-spacing: 0.04em; background: {badge_color}; }}
  .stats {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(140px, 1fr)); gap: 10px; margin-bottom: 20px; }}
  .stat {{ background: #f1f5f9; border-radius: 8px; padding: 12px; }}
  .stat .k {{ font-size: 12px; color: #475569; }}
  .stat .v {{ font-size: 20px; font-weight: 700; margin-top: 2px; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 13px; margin-bottom: 16px; }}
  th, td {{ text-align: left; padding: 10px; border-bottom: 1px solid #e2e8f0; vertical-align: top; }}
  th {{ background: #f8fafc; color: #334155; font-weight: 600; }}
  .pill {{ color: #fff; padding: 2px 8px; border-radius: 999px; font-size: 11px; font-weight: 700; display: inline-block; }}
  code {{ background: #f1f5f9; padding: 1px 5px; border-radius: 4px; font-size: 12px; }}
  details {{ margin-top: 6px; }}
  summary {{ cursor: pointer; color: #2563eb; font-size: 12px; }}
  pre {{ background: #0f172a; color: #e2e8f0; padding: 10px; border-radius: 6px; overflow-x: auto; font-size: 11px; margin: 6px 0 0 0; }}
  .foot {{ margin-top: 24px; padding-top: 14px; border-top: 1px solid #e2e8f0; font-size: 12px; color: #475569; word-break: break-all; }}
</style>
</head>
<body>
<div class="wrap">
  <div class="head">
    <div>
      <h1>DoneWitness Verification Receipt</h1>
      <div class="meta">Contract: <strong>{html.escape(str(p.get('contract_name', '')))}</strong> | Verified at: {html.escape(str(p.get('verified_at_utc', '')))}</div>
      <div class="meta">{html.escape(str(p.get('contract_description', '')))}</div>
    </div>
    <div class="badge">{html.escape(verdict)}</div>
  </div>
  <div class="stats">
    <div class="stat"><div class="k">Probes Passed</div><div class="v">{int(counts.get('probes_pass', 0))} / {int(counts.get('probes_total', 0))}</div></div>
    <div class="stat"><div class="k">Probes Failed</div><div class="v">{int(counts.get('probes_fail', 0))}</div></div>
    <div class="stat"><div class="k">Probes Unproven</div><div class="v">{int(counts.get('probes_unproven', 0))}</div></div>
    <div class="stat"><div class="k">Claims Contradicted</div><div class="v">{int(counts.get('claims_contradicted', 0))} / {int(counts.get('claims_total', 0))}</div></div>
  </div>
  {claims_section}
  <h2>Deterministic Probes</h2>
  <table>
    <thead><tr><th>ID</th><th>Type</th><th>Status</th><th>Observed Result</th><th>Time</th></tr></thead>
    <tbody>{''.join(probe_rows)}</tbody>
  </table>
  <div class="foot">
    <div><strong>SHA-256 Digest:</strong> <code>{html.escape(str(integrity.get('payload_sha256', '')))}</code></div>
    <div><strong>HMAC Signed:</strong> {html.escape(str(integrity.get('signed_with_hmac', False)))} | <strong>Tool:</strong> donewitness v{html.escape(str(p.get('tool_version', '')))}</div>
  </div>
</div>
</body>
</html>
"""


def write_receipt_files(
    receipt: Dict[str, Any],
    out_dir: str,
) -> Tuple[str, str]:
    """Write receipt.json and receipt.html to out_dir and return their paths."""
    os.makedirs(out_dir, exist_ok=True)
    json_path = os.path.join(out_dir, "receipt.json")
    html_path = os.path.join(out_dir, "receipt.html")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(receipt, f, indent=2, sort_keys=True)
        f.write("\n")
    with open(html_path, "w", encoding="utf-8") as f:
        f.write(render_receipt_html(receipt))
    return json_path, html_path


def _md_escape(value: Any) -> str:
    return str(value).replace("|", "\\|").replace("\r", " ").replace("\n", " ").strip()


def render_github_summary_md(receipt: Dict[str, Any]) -> str:
    """Render a crisp Markdown Verification Receipt table for GitHub Actions $GITHUB_STEP_SUMMARY."""
    p = receipt.get("payload", {})
    integrity = receipt.get("integrity", {})
    counts = p.get("counts", {})
    verdict = str(p.get("verdict", "UNPROVEN"))
    bt = chr(96)

    lines = [
        "## DoneWitness Verification Receipt",
        "",
        f"- **Verdict:** {bt}{verdict}{bt} (exit code {bt}{p.get('exit_code', '')}{bt})",
        f"- **Contract:** {bt}{_md_escape(p.get('contract_name', ''))}{bt}",
        f"- **Verified at (UTC):** {bt}{_md_escape(p.get('verified_at_utc', ''))}{bt}",
        (
            f"- **Probes:** {int(counts.get('probes_pass', 0))} pass, "
            f"{int(counts.get('probes_fail', 0))} fail, "
            f"{int(counts.get('probes_unproven', 0))} unproven "
            f"(total {int(counts.get('probes_total', 0))})"
        ),
    ]

    if int(counts.get("claims_total", 0)) > 0:
        lines.append(
            f"- **Claims:** {int(counts.get('claims_verified', 0))} verified, "
            f"{int(counts.get('claims_contradicted', 0))} contradicted, "
            f"{int(counts.get('claims_unproven', 0))} unproven "
            f"(total {int(counts.get('claims_total', 0))})"
        )

    sha = str(integrity.get("payload_sha256", ""))
    hmac_signed = bool(integrity.get("signed_with_hmac", False))
    lines.append(f"- **Receipt SHA-256:** {bt}{sha}{bt} (HMAC signed: {bt}{hmac_signed}{bt})")
    lines.append("")

    probes = p.get("probes", [])
    if probes:
        lines.extend(
            [
                "### Deterministic Probes",
                "",
                "| Probe ID | Type | Status | Observed Result | Duration |",
                "| --- | --- | --- | --- | ---: |",
            ]
        )
        for pr in probes:
            lines.append(
                f"| {bt}{_md_escape(pr.get('id', ''))}{bt} "
                f"| {bt}{_md_escape(pr.get('type', ''))}{bt} "
                f"| **{ _md_escape(pr.get('status', '')) }** "
                f"| {_md_escape(pr.get('summary', ''))} "
                f"| {int(pr.get('duration_ms', 0))} ms |"
            )
        lines.append("")

    claims = p.get("claims", [])
    if claims:
        lines.extend(
            [
                "### Agent Claims vs. Reality",
                "",
                "| Claim ID | Verdict | Agent Claim | Evidence |",
                "| --- | --- | --- | --- |",
            ]
        )
        for cl in claims:
            lines.append(
                f"| {bt}{_md_escape(cl.get('id', ''))}{bt} "
                f"| **{_md_escape(cl.get('verdict', ''))}** "
                f"| {_md_escape(cl.get('claim', ''))} "
                f"| {_md_escape(cl.get('reason', ''))} |"
            )
        lines.append("")

    return "\n".join(lines)
