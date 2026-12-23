# Launch Draft (For Review Only, Not Published)

Nothing in this file has been posted, sent, or published.

## Draft Lead Tweet for @voruganti

> AI agents say "done" when the form never delivered, 0 tests ran, or the POST never persisted. I built DoneWitness: a zero-dep Python CLI that checks live end state, diffs claims vs reality, and signs a receipt. 25-task benchmark included.

Character count: 238 characters (under 256 limit).

## Short GitHub / Hacker News Launch Summary

**Title:** Show HN: DoneWitness - Deterministic end-state verification for AI agents (zero-dep Python CLI + 25-task benchmark)

**Summary:**
When an AI coding or ops agent finishes a task, its final message ("all tests pass", "deployed", "form wired up") is a claim, not proof. Observability tools log what the agent called, and LLM judges struggle to catch confident false-success summaries.

DoneWitness is a small, zero-dependency Python 3.9+ CLI that runs deterministic probes against the real target system outside the agent's loop:
- HTTP status, redirects, HTML link/asset checks, and form delivery read-backs
- JSON API write-then-read-back checks (POST/PATCH/DELETE persistence and outbox receipts)
- Subprocess test execution checks that catch \`Ran 0 tests\`, skipped assertions, and syntax errors
- File, config, JSON, secret-pattern, and permission checks
- Claim-versus-reality diffing that flags false-success claims as \`CONTRADICTED\`

Every run emits a SHA-256 signed \`receipt.json\` (with optional HMAC signing), a standalone \`receipt.html\` report, and CI-friendly exit codes (\`0\` VERIFIED, \`1\` CONTRADICTED, \`2\` UNPROVEN).

It also includes the **Agent Reality Benchmark** (25 reproducible tasks across 5 categories, each with local broken and fixed fixtures). In self-test mode, DoneWitness catches 25/25 planted false-success states and verifies 25/25 fixed states. Live third-party model leaderboard runs have not been executed yet; we are releasing the harness first so anyone can inspect the tasks and run their own agents against them.
