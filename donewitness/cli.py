"""Command-line interface for DoneWitness."""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any, Dict, List, Optional

from donewitness import EXIT_CONTRADICTED, EXIT_VERIFIED, __version__
from donewitness.bench import run_benchmark_self_test
from donewitness.engine import run_contract, verdict_to_exit_code
from donewitness.receipt import build_signed_receipt, verify_receipt, write_receipt_files


def _load_json(path: str) -> Any:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _cmd_check(args: argparse.Namespace) -> int:
    contract_path = os.path.abspath(args.contract)
    contract = _load_json(contract_path)
    base_dir = os.path.abspath(args.base_dir) if args.base_dir else os.path.dirname(contract_path)

    claims: Optional[List[Dict[str, Any]]] = None
    if args.claims:
        raw_claims = _load_json(os.path.abspath(args.claims))
        if isinstance(raw_claims, dict) and isinstance(raw_claims.get("claims"), list):
            claims = raw_claims["claims"]
        elif isinstance(raw_claims, list):
            claims = raw_claims
        else:
            print("Error: claims file must be a JSON array or an object with a 'claims' list.", file=sys.stderr)
            return 2

    payload = run_contract(contract, base_dir=base_dir, claims=claims)
    signing_key = os.environ.get(args.signing_key_env) if args.signing_key_env else None
    receipt = build_signed_receipt(payload, signing_key=signing_key)

    out_dir = args.out
    json_path = None
    html_path = None
    if out_dir:
        json_path, html_path = write_receipt_files(receipt, out_dir)

    verdict = payload["verdict"]
    counts = payload["counts"]
    print(f"DoneWitness v{__version__} | Contract: {payload['contract_name']}")
    print(f"Verdict: {verdict} (exit {payload['exit_code']})")
    print(
        f"Probes: {counts['probes_pass']} pass, {counts['probes_fail']} fail, "
        f"{counts['probes_unproven']} unproven (total {counts['probes_total']})"
    )
    if counts["claims_total"] > 0:
        print(
            f"Claims: {counts['claims_verified']} verified, {counts['claims_contradicted']} contradicted, "
            f"{counts['claims_unproven']} unproven (total {counts['claims_total']})"
        )
    for r in payload["probes"]:
        print(f"  [{r['status']}] {r['id']} ({r['type']}): {r['summary']}")
    for c in payload["claims"]:
        print(f"  [CLAIM {c['verdict']}] {c['id']}: {c['claim']} -> {c['reason']}")
    print(f"Receipt SHA-256: {receipt['integrity']['payload_sha256']}")
    if json_path and html_path:
        print(f"Wrote: {json_path}")
        print(f"Wrote: {html_path}")

    return verdict_to_exit_code(verdict)


def _cmd_verify_receipt(args: argparse.Namespace) -> int:
    receipt = _load_json(os.path.abspath(args.receipt))
    signing_key = os.environ.get(args.signing_key_env) if args.signing_key_env else None
    ok, msg = verify_receipt(receipt, signing_key=signing_key)
    print(f"{'VALID' if ok else 'INVALID'}: {msg}")
    return EXIT_VERIFIED if ok else EXIT_CONTRADICTED


def _cmd_bench(args: argparse.Namespace) -> int:
    if not args.self_test:
        print("Live third-party model runs are not executed automatically. Pass --self-test to run the 25 local fixtures.")
        return 2

    scorecard = run_benchmark_self_test(out_dir=args.out)
    s = scorecard["summary"]
    print(f"Agent Reality Benchmark v{scorecard['version']} (self-test)")
    print(f"False-success caught (CONTRADICTED): {s['false_success_caught']}/{s['total_tasks']}")
    print(f"Fixed states verified (VERIFIED):    {s['fixed_states_verified']}/{s['total_tasks']}")
    print(f"Duration: {scorecard['duration_ms']} ms")
    for cat, st in scorecard["categories"].items():
        print(f"  - {cat}: caught {st['caught_false_success']}/{st['total']}, verified {st['passed_fixed']}/{st['total']}")
    if args.out:
        print(f"Wrote: {os.path.join(args.out, 'scorecard.json')}")
        print(f"Wrote: {os.path.join(args.out, 'scorecard.md')}")

    return EXIT_VERIFIED if s["all_self_tests_passed"] else EXIT_CONTRADICTED


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="donewitness",
        description="Independent deterministic verification for AI agent work.",
    )
    parser.add_argument("--version", action="version", version=f"donewitness {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_check = sub.add_parser("check", help="Run deterministic probes for a contract and emit signed receipts.")
    p_check.add_argument("contract", help="Path to contract JSON file.")
    p_check.add_argument("--claims", help="Optional path to agent claims JSON file.")
    p_check.add_argument("--out", help="Optional directory to write receipt.json and receipt.html.")
    p_check.add_argument("--base-dir", help="Base directory for relative file/command paths (default: contract dir).")
    p_check.add_argument(
        "--signing-key-env",
        default="DONEWITNESS_SIGNING_KEY",
        help="Environment variable name for optional HMAC-SHA256 signing (default: DONEWITNESS_SIGNING_KEY).",
    )
    p_check.set_defaults(func=_cmd_check)

    p_verify = sub.add_parser("verify-receipt", help="Verify SHA-256 digest and optional HMAC signature of a receipt.json.")
    p_verify.add_argument("receipt", help="Path to receipt.json.")
    p_verify.add_argument(
        "--signing-key-env",
        default="DONEWITNESS_SIGNING_KEY",
        help="Environment variable name for optional HMAC-SHA256 verification.",
    )
    p_verify.set_defaults(func=_cmd_verify_receipt)

    p_bench = sub.add_parser("bench", help="Run the 25-task Agent Reality Benchmark.")
    p_bench.add_argument("--self-test", action="store_true", help="Run all 25 tasks against local broken and fixed fixtures.")
    p_bench.add_argument("--out", help="Optional directory to write scorecard.json and scorecard.md.")
    p_bench.set_defaults(func=_cmd_bench)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))
