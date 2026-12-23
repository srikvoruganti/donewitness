"""Core verification engine and claim-versus-reality differ."""

from __future__ import annotations

import datetime as _dt
import os
from typing import Any, Dict, List, Optional

from donewitness import (
    EXIT_CONTRADICTED,
    EXIT_UNPROVEN,
    EXIT_VERIFIED,
    VERDICT_CONTRADICTED,
    VERDICT_UNPROVEN,
    VERDICT_VERIFIED,
    __version__,
)
from donewitness.probes import run_probe


def evaluate_claim_diff(
    claims: List[Dict[str, Any]],
    probe_results: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Compare explicit agent claims against deterministic probe results."""
    by_id = {r["id"]: r for r in probe_results}
    diffs: List[Dict[str, Any]] = []

    for idx, claim in enumerate(claims):
        claim_id = str(claim.get("id", f"claim_{idx + 1}"))
        claim_text = str(claim.get("text", "")).strip()
        probe_ids = [str(pid) for pid in claim.get("probe_ids", [])]

        if not probe_ids:
            diffs.append(
                {
                    "id": claim_id,
                    "claim": claim_text,
                    "probe_ids": [],
                    "verdict": VERDICT_UNPROVEN,
                    "reason": "Claim has no backing deterministic probe",
                    "observed": [],
                }
            )
            continue

        missing = [pid for pid in probe_ids if pid not in by_id]
        linked = [by_id[pid] for pid in probe_ids if pid in by_id]
        observed = [
            {"probe_id": r["id"], "status": r["status"], "summary": r["summary"]}
            for r in linked
        ]

        failed = [r for r in linked if r["status"] == "FAIL"]
        unproven = [r for r in linked if r["status"] == "UNPROVEN"]

        if failed:
            reason = "; ".join(f"{r['id']}: {r['summary']}" for r in failed)
            verdict = VERDICT_CONTRADICTED
        elif missing or unproven:
            parts = []
            if missing:
                parts.append(f"Missing probe(s): {', '.join(missing)}")
            if unproven:
                parts.append("; ".join(f"{r['id']}: {r['summary']}" for r in unproven))
            reason = "; ".join(parts)
            verdict = VERDICT_UNPROVEN
        else:
            reason = "; ".join(f"{r['id']}: {r['summary']}" for r in linked)
            verdict = VERDICT_VERIFIED

        diffs.append(
            {
                "id": claim_id,
                "claim": claim_text,
                "probe_ids": probe_ids,
                "verdict": verdict,
                "reason": reason,
                "observed": observed,
            }
        )
    return diffs


def compute_verdict(
    probe_results: List[Dict[str, Any]],
    claim_diffs: List[Dict[str, Any]],
) -> str:
    """Compute overall receipt verdict: CONTRADICTED > UNPROVEN > VERIFIED."""
    if not probe_results:
        return VERDICT_UNPROVEN
    if any(r["status"] == "FAIL" for r in probe_results):
        return VERDICT_CONTRADICTED
    if any(c["verdict"] == VERDICT_CONTRADICTED for c in claim_diffs):
        return VERDICT_CONTRADICTED
    if any(r["status"] == "UNPROVEN" for r in probe_results):
        return VERDICT_UNPROVEN
    if any(c["verdict"] == VERDICT_UNPROVEN for c in claim_diffs):
        return VERDICT_UNPROVEN
    return VERDICT_VERIFIED


def verdict_to_exit_code(verdict: str) -> int:
    if verdict == VERDICT_VERIFIED:
        return EXIT_VERIFIED
    if verdict == VERDICT_CONTRADICTED:
        return EXIT_CONTRADICTED
    return EXIT_UNPROVEN


def run_contract(
    contract: Dict[str, Any],
    base_dir: Optional[str] = None,
    claims: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Execute all probes in a contract, run claim_diff, and return an unsigned receipt payload."""
    resolved_base = os.path.abspath(base_dir or os.getcwd())
    probes = list(contract.get("probes", []))
    probe_results: List[Dict[str, Any]] = []
    inline_claim_probes: List[Dict[str, Any]] = []

    for p in probes:
        if p.get("type") == "claim_diff":
            inline_claim_probes.append(p)
        else:
            probe_results.append(run_probe(p, resolved_base))

    effective_claims: List[Dict[str, Any]] = []
    if claims is not None:
        effective_claims.extend(claims)
    elif isinstance(contract.get("claims"), list):
        effective_claims.extend(contract["claims"])

    for cp in inline_claim_probes:
        if isinstance(cp.get("claims"), list):
            effective_claims.extend(cp["claims"])

    claim_diffs = evaluate_claim_diff(effective_claims, probe_results)

    for cp in inline_claim_probes:
        sub_claims = cp.get("claims") if isinstance(cp.get("claims"), list) else effective_claims
        sub_diffs = evaluate_claim_diff(sub_claims, probe_results)
        contradicted = [c for c in sub_diffs if c["verdict"] == VERDICT_CONTRADICTED]
        unproven = [c for c in sub_diffs if c["verdict"] == VERDICT_UNPROVEN]
        if contradicted:
            st = "FAIL"
            sm = f"{len(contradicted)} of {len(sub_diffs)} agent claim(s) contradicted"
        elif unproven or not sub_diffs:
            st = "UNPROVEN"
            sm = f"{len(unproven)} of {len(sub_diffs)} agent claim(s) unproven"
        else:
            st = "PASS"
            sm = f"All {len(sub_diffs)} agent claim(s) verified"
        probe_results.append(
            {
                "id": str(cp.get("id", "claim_diff")),
                "type": "claim_diff",
                "description": str(cp.get("description", "Compare agent claims against observed evidence")),
                "status": st,
                "duration_ms": 0,
                "summary": sm,
                "evidence": {"claim_diffs": sub_diffs},
            }
        )

    verdict = compute_verdict(probe_results, claim_diffs)
    counts = {
        "probes_total": len(probe_results),
        "probes_pass": sum(1 for r in probe_results if r["status"] == "PASS"),
        "probes_fail": sum(1 for r in probe_results if r["status"] == "FAIL"),
        "probes_unproven": sum(1 for r in probe_results if r["status"] == "UNPROVEN"),
        "claims_total": len(claim_diffs),
        "claims_verified": sum(1 for c in claim_diffs if c["verdict"] == VERDICT_VERIFIED),
        "claims_contradicted": sum(1 for c in claim_diffs if c["verdict"] == VERDICT_CONTRADICTED),
        "claims_unproven": sum(1 for c in claim_diffs if c["verdict"] == VERDICT_UNPROVEN),
    }

    now_utc = _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    return {
        "schema_version": "0.1.0",
        "tool": "donewitness",
        "tool_version": __version__,
        "verified_at_utc": now_utc,
        "contract_name": str(contract.get("name", "unnamed-contract")),
        "contract_description": str(contract.get("description", "")),
        "verdict": verdict,
        "exit_code": verdict_to_exit_code(verdict),
        "counts": counts,
        "claims": claim_diffs,
        "probes": probe_results,
    }
