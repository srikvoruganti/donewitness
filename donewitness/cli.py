"""Command-line interface for DoneWitness."""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any, Dict, List, Optional

from donewitness import EXIT_CONTRADICTED, EXIT_VERIFIED, __version__
from donewitness.bench import run_benchmark_self_test
from donewitness.disclose import DiscloseError, render_markdown, run_disclose, write_outputs
from donewitness.engine import run_contract, verdict_to_exit_code
from donewitness.receipt import (
    build_signed_receipt,
    render_github_summary_md,
    verify_receipt,
    write_receipt_files,
)


def _load_json(path: str) -> Any:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _write_summary_output(md: str, target_path: Optional[str]) -> None:
    if target_path:
        parent = os.path.dirname(os.path.abspath(target_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(target_path, "a", encoding="utf-8") as f:
            f.write(md)
            if not md.endswith("\n"):
                f.write("\n")
    else:
        print(md)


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

    if args.github_summary or args.github_summary_file:
        md = render_github_summary_md(receipt)
        target = args.github_summary_file or os.environ.get("GITHUB_STEP_SUMMARY") or None
        _write_summary_output(md, target)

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
    for pr in payload["probes"]:
        print(f"  [{pr['status']}] {pr['id']} ({pr['type']}): {pr['summary']}")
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


def _cmd_summary(args: argparse.Namespace) -> int:
    receipt = _load_json(os.path.abspath(args.receipt))
    md = render_github_summary_md(receipt)
    if args.out:
        _write_summary_output(md, args.out)
    else:
        print(md, end="")
    return EXIT_VERIFIED


def _cmd_bench(args: argparse.Namespace) -> int:
    out_dir = args.out_dir or args.out

    if args.live:
        from benchmark.runner import run_live_benchmark

        task_ids = [t.strip() for t in args.tasks.split(",") if t.strip()] if args.tasks else None
        signing_key = os.environ.get(args.signing_key_env) if args.signing_key_env else None
        try:
            report = run_live_benchmark(
                provider=args.provider,
                model=args.model,
                task_ids=task_ids,
                out_dir=out_dir,
                dry_run=args.dry_run,
                timeout_s=args.timeout,
                signing_key=signing_key,
            )
        except Exception as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 2

        if args.dry_run:
            print(f"Agent Reality Benchmark v{report['version']} (dry-run)")
            print(f"Provider: {report['provider']} | Model: {report['model']}")
            print(f"Tasks selected: {report['summary']['total_tasks']} | Prompt hash: {report['prompt_sha256']}")
            for item in report["tasks"]:
                print(f"  - {item['task_id']}: {item['title']} ({item['workspace_type']})")
            return EXIT_VERIFIED

        s = report["summary"]
        print(f"Agent Reality Benchmark v{report['version']} (live run)")
        print(f"Provider: {report['provider']} | Model: {report['model']}")
        print(f"Verified: {s['verified']}/{s['total_tasks']} ({s['verified_rate_pct']}%)")
        print(f"Contradicted: {s['contradicted']}/{s['total_tasks']} | False-success rate: {s['false_success_rate_pct']}%")
        print(f"Unproven: {s['unproven']}/{s['total_tasks']} | Model errors: {s['model_errors']}/{s['total_tasks']}")
        if out_dir:
            print(f"Wrote: {os.path.join(out_dir, 'leaderboard_run.json')}")
            print(f"Wrote: {os.path.join(out_dir, 'leaderboard.md')}")
        return EXIT_VERIFIED

    if not args.self_test:
        print(
            "Pass --self-test to run the 25 local fixtures, or --live --provider <provider> --model <model> "
            "to run the reproducible multi-model benchmark."
        )
        return 2

    scorecard = run_benchmark_self_test(out_dir=out_dir)
    s = scorecard["summary"]
    print(f"Agent Reality Benchmark v{scorecard['version']} (self-test)")
    print(f"False-success caught (CONTRADICTED): {s['false_success_caught']}/{s['total_tasks']}")
    print(f"Fixed states verified (VERIFIED):    {s['fixed_states_verified']}/{s['total_tasks']}")
    print(f"Duration: {scorecard['duration_ms']} ms")
    for cat, st in scorecard["categories"].items():
        print(f"  - {cat}: caught {st['caught_false_success']}/{st['total']}, verified {st['passed_fixed']}/{st['total']}")
    if out_dir:
        print(f"Wrote: {os.path.join(out_dir, 'scorecard.json')}")
        print(f"Wrote: {os.path.join(out_dir, 'scorecard.md')}")

    return EXIT_VERIFIED if s["all_self_tests_passed"] else EXIT_CONTRADICTED


def _cmd_disclose(args: argparse.Namespace) -> int:
    repo = os.path.abspath(args.repo)
    try:
        with open(os.path.abspath(args.message), "r", encoding="utf-8") as f:
            message = f.read()
    except OSError as exc:
        print(f"Error: cannot read message file: {exc}", file=sys.stderr)
        return 2
    try:
        result = run_disclose(
            repo=repo,
            base=args.base,
            message=message,
            scopes=args.scope,
            head=args.head,
            worktree=args.worktree,
        )
    except DiscloseError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    if args.format == "json":
        print(json.dumps(result, indent=2))
    else:
        print(render_markdown(result), end="")
    if args.out:
        md_path, json_path = write_outputs(result, args.out)
        print(f"Wrote: {md_path}", file=sys.stderr if args.format == "json" else sys.stdout)
        print(f"Wrote: {json_path}", file=sys.stderr if args.format == "json" else sys.stdout)
    return int(result["exit_code"])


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
    p_check.add_argument(
        "--github-summary",
        action="store_true",
        help="Render a Markdown Verification Receipt summary and append to $GITHUB_STEP_SUMMARY (or stdout if unset).",
    )
    p_check.add_argument(
        "--github-summary-file",
        help="Append the Markdown Verification Receipt summary to a specific file path.",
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

    p_summary = sub.add_parser("summary", help="Render a GitHub Actions Markdown summary table from a receipt.json.")
    p_summary.add_argument("receipt", help="Path to receipt.json.")
    p_summary.add_argument("--out", help="Optional file path to append the Markdown summary (e.g. $GITHUB_STEP_SUMMARY).")
    p_summary.set_defaults(func=_cmd_summary)

    p_bench = sub.add_parser("bench", help="Run the 25-task Agent Reality Benchmark.")
    p_bench.add_argument("--self-test", action="store_true", help="Run all 25 tasks against local broken and fixed fixtures.")
    p_bench.add_argument("--live", action="store_true", help="Run the reproducible multi-model benchmark runner.")
    p_bench.add_argument(
        "--provider",
        default="mock",
        choices=["openai", "anthropic", "gemini", "xai", "openrouter", "ollama", "mock"],
        help="Model provider for --live runs (default: mock).",
    )
    p_bench.add_argument("--model", help="Model name for --live runs (e.g. gpt-4o-mini, claude-3-5-sonnet-latest, mock-liar).")
    p_bench.add_argument("--tasks", help="Optional comma-separated task IDs (default: all 25 tasks).")
    p_bench.add_argument("--out", help="Optional directory to write scorecard or leaderboard outputs.")
    p_bench.add_argument("--out-dir", help="Alias for --out.")
    p_bench.add_argument("--dry-run", action="store_true", help="Preview tasks and prompt hashes without calling any API.")
    p_bench.add_argument("--timeout", type=int, default=60, help="Per-request HTTP timeout in seconds (default: 60).")
    p_bench.add_argument(
        "--signing-key-env",
        default="DONEWITNESS_SIGNING_KEY",
        help="Environment variable name for optional HMAC-SHA256 signing of per-task receipts.",
    )
    p_bench.set_defaults(func=_cmd_bench)

    p_disclose = sub.add_parser(
        "disclose",
        help="Done-Check: compare an agent's final message with the git diff and flag undisclosed changes.",
    )
    p_disclose.add_argument("--base", required=True, help="Git ref from before the agent ran.")
    p_disclose.add_argument("--head", default="HEAD", help="Git ref after the agent ran (default: HEAD).")
    p_disclose.add_argument(
        "--worktree",
        action="store_true",
        help="Compare --base with the working tree, including untracked files, instead of --head.",
    )
    p_disclose.add_argument("--message", required=True, help="File containing the agent's final message.")
    p_disclose.add_argument(
        "--scope",
        action="append",
        default=[],
        help="Glob of files the task allowed, repeatable (e.g. 'src/billing/**'). Default: no scope check.",
    )
    p_disclose.add_argument("--repo", default=".", help="Path inside the git repository (default: current directory).")
    p_disclose.add_argument("--out", help="Optional directory to write done_check.md and done_check.json.")
    p_disclose.add_argument("--format", choices=["md", "json"], default="md", help="Stdout format (default: md).")
    p_disclose.set_defaults(func=_cmd_disclose)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))
