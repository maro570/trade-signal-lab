# Replica final review — Trade Signal Lab

Updated: 2026-12-15

## Delivery policy

- GitHub Actions is the only CI provider retained in this repository.
- The alternate CI configuration and setup guide are removed.
- All code/security/research/Android checks run before deployment.
- **Blitz server build and deployment are the final delivery stage**, triggered separately by Blitz. A green CI run is not proof that Blitz deployed the same commit.
- Changes remain on `main`; no feature branch or pull request is part of this work.

## Replica coverage

- Weighted feature coverage: **64.7%** (75/116 points).
- Fully verified must-have items: **15/32**.
- The Replica research, design, architecture, test and parity documentation set is complete; product/runtime parity is not complete while the blockers below remain.

## Completed and evidenced

- [x] Clean-room recon, source inventory, screen map and core flows.
- [x] Architecture, account/data boundaries, resource policy and delivery sequence.
- [x] Benchmark and integration decisions with explicit license/scope boundaries.
- [x] Design tokens and component-state guidance.
- [x] Test plan covering account isolation, analysis, approval, history, health and Android.
- [x] Feature matrix and weighted parity report.
- [x] Backend regression: **673 tests passed** on code commit `2e77790` (GitHub Actions run `49428337327`).
- [x] Python quality (Ruff critical gate, targeted Mypy, Worker security tests) passed on code commit `2e77790` (run `49428337465`).
- [x] Cloudflare Worker syntax, security/allowlist checks, deploy guard and Wrangler dry-run passed (run `49428471860`).
- [x] Gitleaks passed on the current documentation/workflow commit `0aa79b3` (run `49428470879`).
- [x] Research rolling-origin, drift, Promptfoo and safety tests passed, and the isolated dependency installation plus `pip check` passed (run `49428465220`).
- [x] Android unit tests, `lintDebug` and `assembleDebug` passed on commit `5a4b8df` (GitHub Actions run `49424676736`).
- [x] Gitleaks passed on the validated Android/UI commit.
- [x] Empty Demo history is represented as a normal state; upstream 502/429 remains an error.
- [x] Exness history-limit parsing is shared by Demo and Real modules with compatibility exports; its regression coverage is included in the 673-test Backend pass.
- [x] Request-body limits now enforce both declared `Content-Length` and actual streamed ASGI bytes; regression test covers chunked/unknown-length payloads.
- [x] Research CI has no remaining code-only blocker: tests, Promptfoo safety checks, dependency installation and `pip check` all passed in run `49428465220`.
- [x] GitHub Actions is the sole retained CI provider.
- [x] Exness remains the only broker; Demo/Real learning evidence is account-scoped; Real/unattended execution remains fail-closed.

## Still open — cannot be marked complete from repository-only evidence

1. **Blitz deployment:** the last observed Blitz build (`49425065131`, commit `708906c`) was cancelled during Docker image construction; the reporting callback then received HTTP 409 because Blitz had cancelled that build. No deployment of the current `main` is verified. Trigger a new Blitz build after the code checks, then verify deployed commit identity, health, durable storage and restart behavior.
2. **Exness Demo end-to-end:** connect the real Demo profile and verify market data, 512-candle engine run, strategy fusion, proposal/approval, broker acknowledgement, deals/history, costs, reconciliation and restart recovery.
3. **Demo/Real production migration:** verify the independent encrypted profile files and key rotation on the actual persistent volume with a backup and rollback plan.
4. **Cloudflare trust chain:** verify the configured origin/control secrets and forwarded-header behavior against the deployed Worker and backend.
5. **Research evidence:** complete chronological no-lookahead walk-forward evaluation, family ablation, regime calibration and forecast confidence intervals on sufficient real historical samples.
6. **Backend structure/security:** continue safe extraction from the large `backend/main.py`; replace process-local rate limiting if multiple backend replicas are deployed. Streamed request-body enforcement is implemented and tested.
7. **Android release continuity:** build with the original signing key and verify an in-place update on the installed package. The unsigned/debug CI APK is test-only.
8. **Provider readiness:** configure and probe each intended provider on the server; optional FreeLLMAPI remains disabled until its own key/base URL/model allowlist are configured.

## Safety and evidence rules

- No live or unattended Real execution is enabled by this review.
- No synthetic/mock CI result is described as a live broker or production deployment test.
- Missing credentials, external dashboard actions and device-only checks remain explicit blockers, not fabricated successes.
- A parity percentage is a documentation/feature coverage measure, not a profitability, security certification or live-readiness score.
