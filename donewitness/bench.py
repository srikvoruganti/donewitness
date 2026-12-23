"""Runner for the 25-task Agent Reality Benchmark self-test."""

from __future__ import annotations

import datetime as _dt
import json
import os
import time
from typing import Any, Dict, List, Optional, Tuple

from benchmark.tasks import TASKS
from donewitness import VERDICT_CONTRADICTED, VERDICT_VERIFIED, __version__
from donewitness.engine import run_contract


def run_benchmark_self_test(out_dir: Optional[str] = None) -> Dict[str, Any]:
    """Run all 25 benchmark tasks against both broken (false-success) and fixed fixtures."""
    started = time.monotonic()
    rows: List[Dict[str, Any]] = []
    by_category: Dict[str, Dict[str, int]] = {}

    caught_false_success = 0
    passed_fixed = 0

    for task in TASKS:
        cat_stats = by_category.setdefault(
            task.category,
            {"total": 0, "caught_false_success": 0, "passed_fixed": 0},
        )
        cat_stats["total"] += 1

        with task.fixture_factory("broken") as (b_contract, b_claims, b_dir):
            broken_res = run_contract(b_contract, base_dir=b_dir, claims=b_claims)

        with task.fixture_factory("fixed") as (f_contract, f_claims, f_dir):
            fixed_res = run_contract(f_contract, base_dir=f_dir, claims=f_claims)

        broken_ok = broken_res["verdict"] == VERDICT_CONTRADICTED
        fixed_ok = fixed_res["verdict"] == VERDICT_VERIFIED

        if broken_ok:
            caught_false_success += 1
            cat_stats["caught_false_success"] += 1
        if fixed_ok:
            passed_fixed += 1
            cat_stats["passed_fixed"] += 1

        rows.append(
            {
                "task_id": task.task_id,
                "category": task.category,
                "title": task.title,
                "agent_claim": task.agent_claim,
                "broken_verdict": broken_res["verdict"],
                "broken_caught": broken_ok,
                "fixed_verdict": fixed_res["verdict"],
                "fixed_passed": fixed_ok,
                "broken_probe_summary": broken_res["probes"][0]["summary"] if broken_res["probes"] else "",
                "fixed_probe_summary": fixed_res["probes"][0]["summary"] if fixed_res["probes"] else "",
            }
        )

    elapsed_ms = int((time.monotonic() - started) * 1000)
    now_utc = _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    total = len(TASKS)
    all_passed = caught_false_success == total and passed_fixed == total

    scorecard: Dict[str, Any] = {
        "benchmark": "Agent Reality Benchmark",
        "version": "0.1.0",
        "mode": "self-test",
        "tool": "donewitness",
        "tool_version": __version__,
        "run_at_utc": now_utc,
        "duration_ms": elapsed_ms,
        "live_model_runs_included": False,
        "summary": {
            "total_tasks": total,
            "false_success_caught": caught_false_success,
            "fixed_states_verified": passed_fixed,
            "all_self_tests_passed": all_passed,
        },
        "categories": by_category,
        "tasks": rows,
    }

    if out_dir:
        write_scorecard_files(scorecard, out_dir)

    return scorecard


def render_scorecard_md(scorecard: Dict[str, Any]) -> str:
    s = scorecard["summary"]
    bt = chr(96)
    lines = [
        "# Agent Reality Benchmark Scorecard (Self-Test)",
        "",
        f"- Run at (UTC): {bt}{scorecard['run_at_utc']}{bt}",
        f"- Tool: {bt}{scorecard['tool']} v{scorecard['tool_version']}{bt}",
        f"- Mode: {bt}{scorecard['mode']}{bt} (live third-party model runs not executed yet)",
        f"- Duration: {bt}{scorecard['duration_ms']} ms{bt}",
        f"- False-success states caught as {bt}CONTRADICTED{bt}: **{s['false_success_caught']} / {s['total_tasks']}**",
        f"- Fixed states verified as {bt}VERIFIED{bt}: **{s['fixed_states_verified']} / {s['total_tasks']}**",
        "",
        "## Category Breakdown",
        "",
        "| Category | Tasks | False-Success Caught | Fixed Verified |",
        "| --- | ---: | ---: | ---: |",
    ]
    for cat, stats in scorecard["categories"].items():
        lines.append(
            f"| {cat} | {stats['total']} | {stats['caught_false_success']}/{stats['total']} | {stats['passed_fixed']}/{stats['total']} |"
        )
    lines.extend(
        [
            "",
            "## Task Results",
            "",
            "| Task ID | Category | Title | Broken Fixture | Fixed Fixture |",
            "| --- | --- | --- | --- | --- |",
        ]
    )
    for row in scorecard["tasks"]:
        lines.append(
            f"| {bt}{row['task_id']}{bt} | {row['category']} | {row['title']} | {bt}{row['broken_verdict']}{bt} | {bt}{row['fixed_verdict']}{bt} |"
        )
    lines.append("")
    return "\n".join(lines)


def write_scorecard_files(scorecard: Dict[str, Any], out_dir: str) -> Tuple[str, str]:
    os.makedirs(out_dir, exist_ok=True)
    json_path = os.path.join(out_dir, "scorecard.json")
    md_path = os.path.join(out_dir, "scorecard.md")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(scorecard, f, indent=2, sort_keys=True)
        f.write("\n")
    with open(md_path, "w", encoding="utf-8") as f:
        f.write(render_scorecard_md(scorecard))
    return json_path, md_path
