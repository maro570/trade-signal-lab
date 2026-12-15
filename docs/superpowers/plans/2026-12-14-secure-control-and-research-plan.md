# Secure Control Gateway and Research Integration Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace generic MCP forwarding with a dedicated-token read-only gateway and add lightweight, offline research methods inspired by NautilusTrader, VectorBT, sktime, and River.

**Architecture:** Port the four-tool MCP handler and sanitized FastAPI router into the current Worker/backend, preserving existing proxy and edge-health paths. Keep all research algorithms in the isolated `research/` package and add no production dependencies.

**Tech Stack:** Cloudflare Workers JavaScript, FastAPI/Python 3.12, pytest, Node test runner, existing research dependencies.

**Spec:** `docs/superpowers/specs/2026-12-14-secure-control-and-research-design.md`

## Global Constraints
- Do not accept `TSL_API_TOKEN` as a control-token fallback.
- No generic forwarding to `mcp.blitz.cloud`.
- No Real-account events, secret values, shell, arbitrary URLs, or write tools.
- No new dependency in `backend/requirements*.txt`.
- Keep Demo and Real data isolated; no live execution or promotion.

## Review Focus
- Missing/short control secret returns 503 without network calls.
- Wrong or legacy app token returns 401 and never contacts backend.
- Unknown JSON-RPC methods/tools never proxy or reach origin.
- Real event mode and limits above 50 are rejected.
- Rolling-origin validation never includes future rows in training.
- Page-Hinkley reports only a research warning and cannot modify model weights.

---

### Task 1: Read-only control API and Worker handler

**Files:**
- Create: `backend/control_bridge.py`
- Modify: `backend/main.py`, `backend/.env.example`, `cloudflare/worker.js`
- Test: `backend/test_control_bridge.py`, `cloudflare/worker.test.mjs`

**Interfaces:**
- Backend routes under `/__tsl/control`: `health`, `supervisor`, `local-ai`, `events`.
- Worker routes `/blitz-mcp` and `/mcp` to a stateless fixed-tool MCP handler.

- [x] Add backend and Worker regression tests before implementation.
- [x] Add dedicated-token FastAPI router and mount it.
- [x] Replace general MCP forwarding with the fixed allowlist.
- [x] Run Backend regression and Worker security checks; Backend suite passed 673 tests and Worker tests passed in GitHub Actions.
- [x] Review sanitized output and verify no proxy path remains.

### Task 2: Observability and deployment readiness

**Files:**
- Modify: `.github/workflows/cloudflare-worker-check.yml`
- Modify: `backend/.env.example`

- [x] Enable query-string redaction and sampled traces through Cloudflare settings.
- [x] Keep logs enabled and persistent.
- [x] Document separate `TSL_CONTROL_TOKEN` requirement.
- [ ] Configure the same new token in Blitz and Cloudflare before activating remote MCP.
- [ ] Verify deployed settings and live authenticated request after token configuration.

### Task 3: sktime/River-inspired offline research

**Files:**
- Modify: `research/forecast_benchmark.py`, `research/drift_report.py`
- Create: `research/tests/test_rolling_origin.py`, `research/tests/test_drift_report.py`

- [x] Add expanding rolling-origin folds with strict chronological boundaries.
- [x] Add one-sided Page-Hinkley monitoring over matured forecast sMAPE.
- [x] Keep the output advisory-only and separate by account/cohort.
- [x] Run the isolated research test suite; rolling-origin, drift and Promptfoo safety tests passed, and isolated dependency installation plus `pip check` passed in GitHub Actions run `49428465220`.

### Task 4: Architecture documentation and integration boundaries

**Files:**
- Modify: `research/README.md`
- Create: `docs/RESEARCH_PROJECT_INTEGRATION.md`

- [x] Map NautilusTrader lifecycle/idempotency patterns to existing Exness stores.
- [x] Map VectorBT vectorized research patterns to offline-only candidate evaluation.
- [x] Document sktime rolling-origin and River drift additions.
- [x] Explicitly prohibit heavyweight research dependencies in the Blitz runtime.

### Task 5: Final review

- [x] Run Backend regression suite: 673 passed.
- [x] Run Worker syntax/tests, deployment guard and Wrangler dry-run.
- [x] Run research regression tests, Promptfoo safety assertions and dependency resolution; both jobs passed in run `49428465220`.
- [x] Graphify review and security checklist completed on indexed revision `e47dcfa`; Graphify index has not yet refreshed to include the latest streamed-body change.
- [x] Commit directly to `main` only, per the user's explicit instruction; no feature branches or PR merge.
- [ ] Deploy only after the separate control token exists in both environments and Blitz final-stage validation is available.
