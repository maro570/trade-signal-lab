# Replica parity report — Trade Signal Lab

Updated 15 December 2026 after project-source review and the empty-history implementation. This score measures TSL's own PDF requirements and selected public benchmark patterns; it is not a score against a proprietary competitor app.

- Weighted coverage: **61.2%** (68.5 / 112 points; must=3, should=2, could=1; partial counts half).
- Must-have rows fully verified: **13/32**.
- Verdict: **not shippable yet** because must-have gaps remain and latest backend/Android validation is incomplete.
- No screenshot/layout parity score is claimed: the user does not want image capture/upload, and no reference/clone screenshots were collected.

## Missing / not fully verified

1. **Exness Demo and Real account isolation** — MUST / partial. Separate encrypted persistence exists; verify safe switching and independent learning end to end.
2. **Family-level confluence without double counting** — MUST / partial. Six strategies map to six families; explicit family vote aggregation and ablation proof remain.
3. **Regime-aware scoring and explicit no-edge WAIT** — MUST / partial. Regime gates and WAIT exist; calibration and regime-specific out-of-sample evidence remain.
4. **Walk-forward and out-of-sample validation** — MUST / partial. Walk-forward route exists; full no-lookahead and confidence-interval coverage needs verification.
5. **Server-side approval and audit trail** — MUST / partial. Server-side approval gates exist; full protected-change and live-action audit coverage remains.
6. **Independent backend/broker/local-AI/provider health probes** — MUST / partial. Several probes exist; validate truthful status and last-success timestamps across every provider.
7. **Empty Demo history is a normal state** — MUST / partial. Added explicit no_history_yet and history_without_closed_trades states with regression tests; awaiting latest CI pass.
8. **Mobile loading, empty, stale and error states** — MUST / partial. Audit each core Android screen and add consistent state components.
9. **Android signing and in-place upgrade continuity** — MUST / partial. Release workflow protects signing secrets; actual existing-key upgrade test remains unverified.
10. **Android compile/lint/test on current main** — MUST / no. Latest Android UI token changes have no completed CI result yet.
11. **Dedicated secrets and backward-compatible migration** — MUST / partial. TSL_ADMIN_TOKEN and TSL_LIVE_CONFIRMATION_TOKEN are separated; APP_CONFIG_TOKEN remains for legacy data and the final migration is not complete.
12. **Demo and Real encrypted stores with independent keys** — MUST / partial. Separate account files and HMAC-derived keys exist; rotation tests are committed but full CI confirmation is pending.
13. **Cloudflare proxy and forwarded-header trust validation** — MUST / partial. Origin secret and forwarded-proto validation exist; full deployment trust-chain verification is not available from this session.
14. **Gradual decomposition of backend/main.py** — MUST / no. The file remains a large route module; safe extraction is not complete.
15. **Shared history synchronization with Demo/Real separation** — MUST / partial. Closed-order sync uses a shared core; deals sync and end-to-end reconciliation still need parity tests.
16. **Ruff, Mypy and organized test gates** — MUST / partial. Critical Ruff, targeted Mypy and advisory full baseline exist; complete typing-debt cleanup is unfinished.
17. **Central version metadata and model license registry** — MUST / partial. Shared version.properties and model license docs exist; release/version audit still needs completion.
18. **Unified API errors and rate-limit behavior** — MUST / partial. Error envelope is unified; process-local rate limiting and streamed-body limits remain constrained.
19. **End-to-end Demo lifecycle and regression coverage** — MUST / partial. Many regression tests exist; complete end-to-end broker lifecycle and latest Android validation remain unverified.
20. **Provider consensus and per-provider failure transparency** — SHOULD / partial. Provider status endpoints exist; validate response attribution and partial-failure UX.
21. **Forecast self-scoring and confidence intervals** — SHOULD / partial. Forecast observations/performance exist; calibration and uncertainty reporting remain.
22. **Session and trusted economic-news filters** — SHOULD / no. Do not add until trusted source, freshness policy and fail-safe behavior are specified.
23. **Risk metrics and Monte Carlo stress analysis** — SHOULD / partial. Monte Carlo and risk routes exist; validate net costs and separate account datasets.
24. **Accessible contrast, focus and screen-reader labels** — SHOULD / no. Need measured contrast and Android accessibility audit.
25. **Shared multi-instance rate limiting** — SHOULD / no. Current limit is process-local; gateway/shared store is still required for multiple replicas.
26. **Gradual backend main.py decomposition** — SHOULD / no. Still a large module; extract routes in bounded groups with behavior-preserving tests.
27. **README, security and deployment documentation** — SHOULD / partial. Security and Replica benchmark docs exist; README and deployment guidance need a final verified refresh.

## Completed in this review

- Reviewed user-linked Orca, Hindsight/Vectorize and TradeLens, plus Freqtrade, NautilusTrader and the other trading research projects listed in integration-decisions.md.
- Applied Replica's clean-room workflow: recon, architecture, design tokens, component states, flow-based test plan, build log and feature matrix.
- Documented integration boundaries: Hindsight patterns only; Orca excluded by user direction; TradeLens image ingestion excluded; Freqtrade/NautilusTrader not added as production engines.
- Added a normal empty-Demo-history classification: no_history_yet vs history_without_closed_trades vs history_available vs sync_in_progress. Added regression tests distinguishing a truly empty successful response from non-close events.
- Existing code/tests cover separate Demo/Real ledgers, account-specific configs/proposals/forecast evidence, safe account switching and server-side approval.
- Six-frame higher-timeframe authority and Exness per-account key rotation tests passed in the earlier verified backend run.

## Validation status

- Latest backend run for the empty-history tests: pending/running at the last check; do not mark the new tests passed until the run completes successfully.
- Latest Python quality run: Ruff had been cancelled while Mypy remained active; rerun/check required.
- Secret scan: passed on the latest code commit.
- Android unit tests passed on an earlier commit; lint was cancelled. No final Android lint/build result is confirmed for this latest main state.

## Remaining engineering tasks

1. Get the new backend regression and Ruff gates green on the latest main commit.
2. Complete Android unit tests, lint and debug compilation on latest main; verify original signing-key continuity separately.
3. Finish shared multi-instance rate limiting and streamed-body limits; current process-local limits are not distributed.
4. Extract bounded routers from backend/main.py with compatibility tests.
5. Complete no-lookahead walk-forward, family-level ablation and confidence calibration.
6. Verify production secrets, Cloudflare Worker deployment, persistent Blitz storage and the exact deployed commit.
7. Run the full Demo lifecycle against a connected Demo account; keep Real execution disabled.

## Evidence limits

GitHub source and mocked CI tests do not prove live Exness behavior or a Blitz deployment. No production secrets, live account, Android device, or release keystore was accessed here.
