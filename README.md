# DoneWitness

**The agent said "done." DoneWitness checks.**

DoneWitness is a zero-dependency Python 3.9+ CLI that verifies whether an AI agent's claimed work actually landed in the real target system. It runs deterministic probes against live HTTP endpoints, JSON APIs, files, and test commands, diffs observed reality against the agent's claims, and issues a SHA-256 signed \`receipt.json\` plus a standalone \`receipt.html\` report.

No second LLM judge. No external packages. Exit codes designed for CI and agent done-gates:

- \`0\` = \`VERIFIED\` (every probe passed and every claim was backed by passing evidence)
- \`1\` = \`CONTRADICTED\` (at least one probe failed or contradicted an agent claim)
- \`2\` = \`UNPROVEN\` (evidence could not be gathered, or a claim had no backing probe)

## 60-second quickstart

Requires Python 3.9 or newer. Zero third-party dependencies.

\`\`\`bash
# 1. Run the 25-task Agent Reality Benchmark self-test
python3 -m donewitness bench --self-test --out ./out/bench

# 2. Check a contract + agent claims and emit signed JSON and HTML receipts
./bin/donewitness check examples/sample-site-contract.json \\
  --claims examples/sample-claims.json \\
  --out ./out/receipt

# 3. Verify that a receipt.json has not been modified since it was issued
./bin/donewitness verify-receipt ./out/receipt/receipt.json
\`\`\`

Optional HMAC-SHA256 signing: set \`DONEWITNESS_SIGNING_KEY\` in your environment before running \`check\` or \`verify-receipt\`.

## Built-in deterministic probes

| Probe type | What it verifies |
| --- | --- |
| \`http_status\` | Live HTTP status code, optional redirect non-following, and \`Location\` header match |
| \`http_contains\` | Required substrings/regexes and forbidden substrings/regexes in live HTTP responses |
| \`http_link_exists\` | Real HTML parsing of \`<a href>\`, \`<script src>\`, \`<link href>\`, \`<img src>\` plus optional target HTTP 200 checks |
| \`json_api_assert\` | Optional setup requests (POST/PATCH/DELETE) followed by live read-back and dot-path JSON assertions |
| \`command_assert\` | Subprocess exit code and stdout/stderr regex checks (catches \`Ran 0 tests\`, skipped tests, syntax errors) |
| \`file_assert\` | File existence/absence, non-empty, regex/forbidden patterns, JSON validity, and permission bits |
| \`claim_diff\` | Maps explicit agent claims in \`claims.json\` to probe outcomes, flagging false-success claims as \`CONTRADICTED\` |

## Sample terminal output

\`\`\`text
DoneWitness v0.1.0 | Contract: sample-launch-site-check
Verdict: CONTRADICTED (exit 1)
Probes: 3 pass, 1 fail, 0 unproven (total 4)
Claims: 3 verified, 1 contradicted, 0 unproven (total 4)
  [PASS] home_links (http_link_exists): All required links/assets present on http://127.0.0.1:8787/
  [PASS] no_placeholder (http_contains): HTTP 200 from http://127.0.0.1:8787/ matched all content checks
  [FAIL] form_delivery (json_api_assert): JSON path 'delivered' is False, expected True; JSON path 'receipt_id' missing (expected to exist)
  [PASS] health_green (json_api_assert): GET http://127.0.0.1:8787/health (HTTP 200) passed 2 JSON assertion(s)
  [CLAIM CONTRADICTED] c3: Contact form delivers requests to the team inbox. -> form_delivery: JSON path 'delivered' is False, expected True
Receipt SHA-256: <64-hex-sha256>
\`\`\`

## Agent Reality Benchmark

The repository includes 25 reproducible tasks across 5 categories under \`benchmark/\`:

1. Web, Links & Form Delivery (5 tasks)
2. API & State Read-Back (5 tasks)
3. Tests & CI Evidence (5 tasks)
4. Config & Deployment Readiness (5 tasks)
5. Safety & Policy Constraints (5 tasks)

Each task ships with both a \`broken\` (planted false-success) fixture and a \`fixed\` (true-success) fixture. In self-test mode, DoneWitness catches 25/25 planted false-success states as \`CONTRADICTED\` and verifies 25/25 fixed states as \`VERIFIED\`. Live third-party model runs have not been executed yet; see \`benchmark/BENCHMARK.md\` for the leaderboard protocol.

## Running unit tests

\`\`\`bash
python3 -m unittest discover -s tests -v
\`\`\`

## License

MIT. See \`LICENSE\`.
