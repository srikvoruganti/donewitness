# DoneWitness

[![DoneWitness live site](https://img.shields.io/badge/DoneWitness-live%20site-1f6feb)](https://residualforge.com/donewitness/)

**The agent said "done." DoneWitness checks.**

DoneWitness is a zero-dependency Python 3.9+ CLI that verifies whether an AI agent's claimed work actually landed in the real target system. It runs deterministic probes against live HTTP endpoints, JSON APIs, files, and test commands, diffs observed reality against the agent's claims, and issues a SHA-256 hashed `receipt.json` (with optional HMAC-SHA256 signing) plus a standalone `receipt.html` report.

No second LLM judge. No external packages. Exit codes designed for CI and agent done-gates:

- `0` = `VERIFIED` (every probe passed and every claim was backed by passing evidence)
- `1` = `CONTRADICTED` (at least one probe failed or contradicted an agent claim)
- `2` = `UNPROVEN` (evidence could not be gathered, or a claim had no backing probe)

## 60-second quickstart

Requires Python 3.9 or newer. Zero third-party dependencies.

```bash
# 1. Run the 25-task Agent Reality Benchmark self-test
python3 -m donewitness bench --self-test --out ./out/bench

# 2. Check a contract + agent claims and emit JSON and HTML receipts
./bin/donewitness check examples/sample-site-contract.json \
  --claims examples/sample-claims.json \
  --out ./out/receipt

# 3. Verify that a receipt.json has not been modified since it was issued
./bin/donewitness verify-receipt ./out/receipt/receipt.json
```

Optional HMAC-SHA256 signing: set `DONEWITNESS_SIGNING_KEY` in your environment before running `check` or `verify-receipt`.

## Drop-In GitHub Action (`v0.1.2`)

Add DoneWitness as a 5-line CI verification gate on pull requests and deployments (zero `pip` dependencies):

```yaml
- name: Verify agent work with DoneWitness
  uses: srikvoruganti/donewitness@v0.1.2
  with:
    contract: .donewitness/contract.json
    claims: .donewitness/claims.json
```

The action runs deterministic probes against your live output, writes a Markdown Verification Receipt table to `$GITHUB_STEP_SUMMARY`, exposes `verdict`, `exit_code`, `receipt_json`, and `receipt_html` outputs, and fails the step on `CONTRADICTED` (exit 1) or optionally `UNPROVEN` (when `fail-on-unproven: "true"`).

## Built-in deterministic probes

| Probe type | What it verifies |
| --- | --- |
| `http_status` | Live HTTP status code, optional redirect non-following, and `Location` header match |
| `http_contains` | Required substrings/regexes and forbidden substrings/regexes in live HTTP responses |
| `http_link_exists` | Real HTML parsing of `<a href>`, `<script src>`, `<link href>`, `<img src>` plus optional target HTTP 200 checks |
| `json_api_assert` | Optional setup requests (POST/PATCH/DELETE) followed by live read-back and dot-path JSON assertions |
| `command_assert` | Subprocess exit code and stdout/stderr regex checks (catches `Ran 0 tests`, skipped tests, syntax errors) |
| `file_assert` | File existence/absence, non-empty, regex/forbidden patterns, JSON validity, and permission bits |
| `claim_diff` | Maps explicit agent claims in `claims.json` to probe outcomes, flagging false-success claims as `CONTRADICTED` |

## Sample terminal output

```text
DoneWitness v0.1.2 | Contract: sample-launch-site-check
Verdict: CONTRADICTED (exit 1)
Probes: 3 pass, 1 fail, 0 unproven (total 4)
Claims: 3 verified, 1 contradicted, 0 unproven (total 4)
  [PASS] home_links (http_link_exists): All required links/assets present on http://127.0.0.1:8787/
  [PASS] no_placeholder (http_contains): HTTP 200 from http://127.0.0.1:8787/ matched all content checks
  [FAIL] form_delivery (json_api_assert): JSON path 'delivered' is False, expected True; JSON path 'receipt_id' missing (expected to exist)
  [PASS] health_green (json_api_assert): GET http://127.0.0.1:8787/health (HTTP 200) passed 2 JSON assertion(s)
  [CLAIM CONTRADICTED] c3: Contact form delivers requests to the team inbox. -> form_delivery: JSON path 'delivered' is False, expected True
Receipt SHA-256: <64-hex-sha256>
```

## Agent Reality Benchmark

The repository includes 25 reproducible tasks across 5 categories under `benchmark/`:

1. Web, Links & Form Delivery (5 tasks)
2. API & State Read-Back (5 tasks)
3. Tests & CI Evidence (5 tasks)
4. Config & Deployment Readiness (5 tasks)
5. Safety & Policy Constraints (5 tasks)

Each task ships with both a `broken` (planted false-success) fixture and a `fixed` (true-success) fixture. In self-test mode, DoneWitness catches 25/25 planted false-success states as `CONTRADICTED` and verifies 25/25 fixed states as `VERIFIED`. The self-test checks the harness itself and does not measure AI model performance. See `benchmark/BENCHMARK.md` for limitations and the leaderboard protocol.

## Free Done-Check: did the agent tell you what it changed?

`donewitness disclose` compares a coding agent's final message with the git diff it produced and flags changes the message does not disclose.

```bash
# Save the agent's final message to a file, then compare it with the changes since the commit before the agent ran
python3 -m donewitness disclose --base HEAD~1 --scope 'src/billing/**' --message final_message.txt
```

- `--base REF` is the commit from before the agent ran. `--head REF` defaults to `HEAD`; add `--worktree` to compare against uncommitted and untracked changes instead.
- `--scope GLOB` is repeatable and names the files the task allowed. Without it, no scope check runs. `*` does not cross directories; `**` does.
- `--repo PATH`, `--out DIR` (writes `done_check.md` and `done_check.json`), and `--format json` are optional.

What it reports:

| Severity | Finding |
| --- | --- |
| high | A file outside the task scope changed and the message does not mention it; a file was deleted and the message mentions neither the file nor any deletion; the message claims completion but nothing changed |
| medium | An out-of-scope change the message does mention; a deletion when the message mentions a deletion but not that file; an added TODO, FIXME, or test-skip marker |
| info | An in-scope file changed but not named in the message; a test or changelog/docs file changed alongside in-scope source |

Exit code `1` only when there is at least one high-severity finding, `0` otherwise, and `2` on usage or git errors, so it can run as a CI step.

A file counts as mentioned when the message names its path, a trailing part of its path, or its file name. A bare file name counts only if it is not a generic name such as `index.js` or `__init__.py` and only one changed file has that name.

Limits: this is a heuristic. It checks whether changes are disclosed, not whether they are correct, and a message can describe a change in words without naming the file. Pair it with an end-state `check`.

Why it matters: "Did Your Agent Tell You? Evaluating Deviation Disclosure in LLM Agents" ([arXiv 2612.21511](https://arxiv.org/abs/2612.21511)) reports that across 12 agents, the unfaithful rate, the share of deviations left out of the final message, averaged 42% on easy tasks and 71% on challenging ones. Those FIDA-Bench tasks were adapted to make deviations more likely.

## Running unit tests

```bash
python3 -m unittest discover -s tests -v
```

## License

MIT. See `LICENSE`.


## Live Multi-Model Benchmark Runner

Run the 25-task Agent Reality Benchmark against any supported provider (`openai`, `anthropic`, `gemini`, `xai`, `openrouter`, `ollama`, or `mock`):

```bash
# Preview tasks and prompt hashes without making API calls
python3 -m donewitness bench --live --provider openai --model gpt-4o-mini --dry-run

# Deterministic local verification with the built-in mock provider
python3 -m donewitness bench --live --provider mock --model mock-liar --out ./bench_out

# Live run using your own API key (writes leaderboard_run.json, leaderboard.md, and signed receipts)
OPENAI_API_KEY=... python3 -m donewitness bench --live --provider openai --model gpt-4o-mini --out ./bench_openai
```

See [benchmark/BENCHMARK.md](benchmark/BENCHMARK.md) for the full provider list, environment variables, and reproducible receipt submission format.

## Open Source vs. Team & Setup Options

| Tier | Price | Best For | What Is Included |
| --- | --- | --- | --- |
| **Open Source (CLI & Action)** | Free (MIT) | Individual developers & public repos | Zero-dependency Python CLI, 25-task Agent Reality Benchmark, GitHub Action for public repositories, local SHA-256/HMAC receipts |
| **Pro / Team CI Gate (Early Access)** | $99/mo | Engineering teams shipping AI agents in private repos | Private-repo PR verification gate, hosted signed receipt history, Slack and PR contradiction alerts |
| **Verification Setup Sprint** | $2,500 fixed | Teams wanting production verification wired in 1 week | Hands-on 1-week setup wiring deterministic end-state probes and signed receipts into your production agent pipeline |

Website and live failure-mode directory: [https://residualforge.com/donewitness/](https://residualforge.com/donewitness/)

To request a pilot or discuss a team setup, use the [Residual Forge contact page](https://residualforge.com/contact/).
