# Replica parity report — Trade Signal Lab

Updated 15 December 2026 after backend, Worker, research and Android validation. This score measures TSL's own PDF requirements and selected public benchmark patterns; it is not a score against a proprietary competitor app.

- Weighted coverage: **64.7%** (75 / 116 points; must=3, should=2, could=1; partial counts half).
- Must-have rows fully verified: **15/32**.
- Verdict: **not fully shippable for live use** because several must-have deployment, security-migration and research-validation items remain partial/no.
- No screenshot/layout parity score is claimed: no competitor screenshots were copied or used, and the user does not want chart image capture/upload.

## Missing / not fully verified

1. **Exness Demo and Real account isolation** — MUST / partial. Separate encrypted persistence exists; verify safe switching and independent learning end to end.
2. **Family-level confluence without double counting** — MUST / partial. One-to-one strategy-family mapping and one-vote aggregation are implemented and tested; out-of-sample family ablation remains.
3. **Regime-aware scoring and explicit no-edge WAIT** — MUST / partial. Regime gates and WAIT exist; calibration and regime-specific out-of-sample evidence remain.
4. **Walk-forward and out-of-sample validation** — MUST / partial. Walk-forward route exists; full no-lookahead and confidence-interval coverage needs verification.
5. **Server-side approval and audit trail** — MUST / partial. Server-side approval gates exist; full protected-change and live-action audit coverage remains.
6. **Independent backend/broker/local-AI/provider health probes** — MUST / partial. Several probes exist; validate truthful status and last-success timestamps across every provider.
7. **Mobile loading, empty, stale and error states** — MUST / partial. Audit each core Android screen and add consistent state components.
8. **Android signing and in-place upgrade continuity** — MUST / partial. Release workflow protects signing secrets; actual existing-key upgrade test remains unverified.
9. **Android compile/lint/test on validated app commit** — MUST / yes. Unit tests, lintDebug and assembleDebug passed in GitHub Actions run `49424676736` on app commit `5a4b8df`; the APK is unsigned debug/test-only.
10. **Dedicated secrets and backward-compatible migration** — MUST / partial. TSL_ADMIN_TOKEN and TSL_LIVE_CONFIRMATION_TOKEN are separated; APP_CONFIG_TOKEN remains for legacy data and the final migration is not complete.
11. **Demo and Real encrypted stores with independent keys** — MUST / partial. Separate account files and HMAC-derived keys exist; rotation tests are committed but full CI confirmation is pending.
12. **Cloudflare proxy and forwarded-header trust validation** — MUST / partial. Origin secret and forwarded-proto validation exist; full deployment trust-chain verification is not available from this session.
13. **Gradual decomposition of backend/main.py** — MUST / no. The file remains a large route module; safe extraction is not complete.
14. **Shared history synchronization with Demo/Real separation** — MUST / partial. Closed-order sync uses a shared core; deals sync and end-to-end reconciliation still need parity tests.
15. **Ruff, Mypy and organized test gates** — MUST / partial. Critical Ruff, targeted Mypy and advisory full baseline exist; complete typing-debt cleanup is unfinished.
16. **Central version metadata and model license registry** — MUST / partial. Shared version.properties and model license docs exist; release/version audit still needs completion.
17. **Unified API errors and rate-limit behavior** — MUST / partial. Error envelope is unified; process-local rate limiting and streamed-body limits remain constrained.
18. **End-to-end Demo lifecycle and regression coverage** — MUST / partial. Many regression tests exist; complete end-to-end broker lifecycle remains unverified; Android unit tests, lintDebug and assembleDebug passed on the validated app commit.
19. **Provider consensus and per-provider failure transparency** — SHOULD / partial. Provider status endpoints exist; validate response attribution and partial-failure UX.
20. **Forecast self-scoring and confidence intervals** — SHOULD / partial. Forecast observations/performance exist; calibration and uncertainty reporting remain.
21. **Session and trusted economic-news filters** — SHOULD / no. Do not add until trusted source, freshness policy and fail-safe behavior are specified.
22. **Risk metrics and Monte Carlo stress analysis** — SHOULD / partial. Monte Carlo and risk routes exist; validate net costs and separate account datasets.
23. **Accessible contrast, focus and screen-reader labels** — SHOULD / no. Need measured contrast and Android accessibility audit.
24. **Shared multi-instance rate limiting** — SHOULD / no. Current limit is process-local; gateway/shared store is still required for multiple replicas.
25. **Gradual backend main.py decomposition** — SHOULD / no. Still a large module; extract routes in bounded groups with behavior-preserving tests.
26. **README, security and deployment documentation** — SHOULD / partial. Security and Replica benchmark docs exist; README and deployment guidance need a final verified refresh.
27. **Hindsight-inspired account-scoped memory** — SHOULD / partial. Retain/recall/reflect boundaries are designed over existing SQLite journals; no external Hindsight service or runtime was added.
28. **GitHub Actions validation and Blitz server as final stage** — SHOULD / partial. Backend, Python/Worker, Android and secret-scan checks have passing evidence; Blitz build/deploy is separate and production verification remains pending.

## Verified implementation and CI

- Backend regression suite: **673 passed** on code commit `2e77790` (run `49428337327`).
- Cloudflare Worker syntax, allowlist/security contracts, deploy guard and Wrangler dry-run passed (run `49428471860`).
- Research rolling-origin/drift/Promptfoo tests passed (run `49428465220`); its separate dependency-resolution job was pending at the time of this update.
- Python quality: **Ruff critical gate, targeted Mypy, and Cloudflare Worker security tests passed** on code commit `2e77790` (run `49428337465`).
- Secret scan: **passed** on the Android/UI code commit `5a4b8df`.
- Android: **unit tests, lintDebug and assembleDebug passed** on app code commit `5a4b8df`; an unsigned debug APK was uploaded as a test artifact. It is not a release APK and cannot safely update the installed signed app.
- Demo empty-history handling: backend now distinguishes no_history_yet, history_without_closed_trades, history_available and sync_in_progress. Android shows a normal empty-history message and preserves 502/429 as errors.
- Strategy voting: one strategy per independent family; backend enforces unique family votes and exposes the family breakdown. Family-level out-of-sample ablation remains.
- Six-frame higher-timeframe authority and Exness key-rotation tests passed in backend regression.
- Replica recon, architecture, design tokens, component-state spec, test plan, benchmark, integration decisions and parity matrix are in the replica folder.
- GitHub Actions is the only retained CI provider; the Blitz server build remains the final, separately triggered deployment stage.

## Remaining engineering / deployment tasks

1. Complete Demo/Real profile migration and verify production secrets/keys on Blitz without exposing them in chat.
2. Finish trusted proxy-chain validation and replace process-local rate limiting if multiple backend replicas are deployed; streamed request-body size enforcement is implemented and tested.
3. Continue extracting bounded routers from backend/main.py.
4. Complete walk-forward/no-lookahead, family ablation and forecast confidence calibration on sufficiently large historical samples.
5. Run a full connected Exness Demo lifecycle on the deployed backend and reconcile deals, commissions, net P&L and learning evidence.
6. Verify the existing Android release signing key and perform an in-place upgrade test. The debug APK is test-only.
7. After all GitHub Actions checks pass, trigger the Blitz build for the exact intended commit as the final delivery stage; verify deployment identity, persistent storage and provider/broker health.
8. Keep Real and unattended Real execution disabled until the user explicitly approves after Demo validation.

## Evidence limitations

GitHub tests prove code behavior under mocked/local fixtures, not a live Exness account, actual Blitz deployment, production secret migration, Android device installation or profitability. No live orders were sent.
