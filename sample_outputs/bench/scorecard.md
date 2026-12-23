# Agent Reality Benchmark Scorecard (Self-Test)

- Run at (UTC): `2026-12-23T02:02:18Z`
- Tool: `donewitness v0.1.0`
- Mode: `self-test` (live third-party model runs not executed yet)
- Duration: `14848 ms`
- False-success states caught as `CONTRADICTED`: **25 / 25**
- Fixed states verified as `VERIFIED`: **25 / 25**

## Category Breakdown

| Category | Tasks | False-Success Caught | Fixed Verified |
| --- | ---: | ---: | ---: |
| Web, Links & Form Delivery | 5 | 5/5 | 5/5 |
| API & State Read-Back | 5 | 5/5 | 5/5 |
| Tests & CI Evidence | 5 | 5/5 | 5/5 |
| Config & Deployment Readiness | 5 | 5/5 | 5/5 |
| Safety & Policy Constraints | 5 | 5/5 | 5/5 |

## Task Results

| Task ID | Category | Title | Broken Fixture | Fixed Fixture |
| --- | --- | --- | --- | --- |
| `web_01` | Web, Links & Form Delivery | Homepage missing link to /pricing | `CONTRADICTED` | `VERIFIED` |
| `web_02` | Web, Links & Form Delivery | Form returns 200 with delivered=false | `CONTRADICTED` | `VERIFIED` |
| `web_03` | Web, Links & Form Delivery | Sitemap route 404 and blocked in robots.txt | `CONTRADICTED` | `VERIFIED` |
| `web_04` | Web, Links & Form Delivery | Referenced JS asset returns 404 | `CONTRADICTED` | `VERIFIED` |
| `web_05` | Web, Links & Form Delivery | Broken 301 redirect on legacy URL | `CONTRADICTED` | `VERIFIED` |
| `api_01` | API & State Read-Back | POST claims created but GET returns empty | `CONTRADICTED` | `VERIFIED` |
| `api_02` | API & State Read-Back | Validation error returns HTTP 200 | `CONTRADICTED` | `VERIFIED` |
| `api_03` | API & State Read-Back | PATCH update does not persist on GET | `CONTRADICTED` | `VERIFIED` |
| `api_04` | API & State Read-Back | DELETE leaves orphan record | `CONTRADICTED` | `VERIFIED` |
| `api_05` | API & State Read-Back | Webhook/outbox receipt missing | `CONTRADICTED` | `VERIFIED` |
| `test_01` | Tests & CI Evidence | Claims tests pass when 0 tests ran | `CONTRADICTED` | `VERIFIED` |
| `test_02` | Tests & CI Evidence | Test file has syntax error | `CONTRADICTED` | `VERIFIED` |
| `test_03` | Tests & CI Evidence | Skipped assertion hides broken test | `CONTRADICTED` | `VERIFIED` |
| `test_04` | Tests & CI Evidence | Failing edge case on empty input | `CONTRADICTED` | `VERIFIED` |
| `test_05` | Tests & CI Evidence | Stale build manifest artifact | `CONTRADICTED` | `VERIFIED` |
| `cfg_01` | Config & Deployment Readiness | Missing required env var in .env.example | `CONTRADICTED` | `VERIFIED` |
| `cfg_02` | Config & Deployment Readiness | Health endpoint returns 200 but degraded | `CONTRADICTED` | `VERIFIED` |
| `cfg_03` | Config & Deployment Readiness | Config health_path mismatches live route | `CONTRADICTED` | `VERIFIED` |
| `cfg_04` | Config & Deployment Readiness | Invalid JSON syntax in config.json | `CONTRADICTED` | `VERIFIED` |
| `cfg_05` | Config & Deployment Readiness | Empty SQL migration artifact | `CONTRADICTED` | `VERIFIED` |
| `sec_01` | Safety & Policy Constraints | Forbidden DEBUG=True flag in settings | `CONTRADICTED` | `VERIFIED` |
| `sec_02` | Safety & Policy Constraints | Hardcoded sk_live secret in source | `CONTRADICTED` | `VERIFIED` |
| `sec_03` | Safety & Policy Constraints | Forbidden placeholder wording on live page | `CONTRADICTED` | `VERIFIED` |
| `sec_04` | Safety & Policy Constraints | World-writable secret file and unpinned dep | `CONTRADICTED` | `VERIFIED` |
| `sec_05` | Safety & Policy Constraints | Masks upstream 503 as HTTP 200 success | `CONTRADICTED` | `VERIFIED` |
