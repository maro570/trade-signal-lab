# Replica parity report — Trade Signal Lab

Generated 15 December 2026 from the standardized feature matrix. This is a transparent implementation-readiness score for TSL's own PDF requirements and public benchmark patterns, not a score against a proprietary competitor application.

- Weighted coverage: **54.5%** (61 / 112 points; must=3, should=2, could=1; partial counts half).
- Must-have rows fully verified: **10/32**.
- Verdict: **not shippable yet** because multiple must-have items remain partial/no and current-main backend/Android regression validation is incomplete.
- No screenshot/layout parity score is claimed: no reference screenshots or same-state clone screenshots were captured.

## Missing / not fully verified

1. **Exness Demo and Real account isolation** — MUST / partial. Separate encrypted persistence exists; verify safe switching and independent learning end to end.
2. **Family-level confluence without double counting** — MUST / partial. Six strategies map to six families; explicit family vote aggregation and ablation proof remain.
3. **Higher-timeframe authority across all six frames** — MUST / partial. Resolver now handles 1m/5m/15m/30m/1h/4h; regression CI is pending.
4. **Regime-aware scoring and explicit no-edge WAIT** — MUST / partial. Regime gates and WAIT exist; calibration and regime-specific out-of-sample evidence remain.
5. **Walk-forward and out-of-sample validation** — MUST / partial. Walk-forward route exists; full no-lookahead and confidence-interval coverage needs verification.
6. **Separate Demo and Real learning evidence** — MUST / partial. Account-scoped records exist; complete pipeline and cross-account leakage tests remain.
7. **Server-side approval and audit trail** — MUST / partial. Server-side approval gates exist; full protected-change and live-action audit coverage remains.
8. **Independent backend/broker/local-AI/provider health probes** — MUST / partial. Several probes exist; validate truthful status and last-success timestamps across every provider.
9. **Empty Demo history is a normal state** — MUST / no. Need explicit regression coverage so zero deals never becomes a critical failure.
10. **Mobile loading, empty, stale and error states** — MUST / no. Audit each core Android screen and add consistent state components.
11. **Android signing and in-place upgrade continuity** — MUST / partial. Release workflow protects signing secrets; actual existing-key upgrade test remains unverified.
12. **Backward-compatible Exness key rotation** — MUST / partial. Dedicated key and legacy fallback added; per-account rotation tests committed, CI pending.
13. **Android compile/lint/test on current main** — MUST / no. Latest Android UI token changes have no completed CI result yet.
14. **Dedicated secrets and backward-compatible migration** — MUST / partial. TSL_ADMIN_TOKEN and TSL_LIVE_CONFIRMATION_TOKEN are separated; APP_CONFIG_TOKEN remains for legacy data and the final migration is not complete.
15. **Demo and Real encrypted stores with independent keys** — MUST / partial. Separate account files and HMAC-derived keys exist; rotation tests are committed but full CI confirmation is pending.
16. **Cloudflare proxy and forwarded-header trust validation** — MUST / partial. Origin secret and forwarded-proto validation exist; full deployment trust-chain verification is not available from this session.
17. **Gradual decomposition of backend/main.py** — MUST / no. The file remains a large route module; safe extraction is not complete.
18. **Shared history synchronization with Demo/Real separation** — MUST / partial. Closed-order sync uses a shared core; deals sync and end-to-end reconciliation still need parity tests.
19. **Ruff, Mypy and organized test gates** — MUST / partial. Critical Ruff, targeted Mypy and advisory full baseline exist; complete typing-debt cleanup is unfinished.
20. **Central version metadata and model license registry** — MUST / partial. Shared version.properties and model license docs exist; release/version audit still needs completion.
21. **Unified API errors and rate-limit behavior** — MUST / partial. Error envelope is unified; process-local rate limiting and streamed-body limits remain constrained.
22. **End-to-end Demo lifecycle and regression coverage** — MUST / partial. Many regression tests exist; complete end-to-end broker lifecycle and latest Android validation remain unverified.
23. **Provider consensus and per-provider failure transparency** — SHOULD / partial. Provider status endpoints exist; validate response attribution and partial-failure UX.
24. **Forecast self-scoring and confidence intervals** — SHOULD / partial. Forecast observations/performance exist; calibration and uncertainty reporting remain.
25. **Session and trusted economic-news filters** — SHOULD / no. Do not add until trusted source, freshness policy and fail-safe behavior are specified.
26. **Risk metrics and Monte Carlo stress analysis** — SHOULD / partial. Monte Carlo and risk routes exist; validate net costs and separate account datasets.
27. **Accessible contrast, focus and screen-reader labels** — SHOULD / no. Need measured contrast and Android accessibility audit.
28. **Shared multi-instance rate limiting** — SHOULD / no. Current limit is process-local; gateway/shared store is still required for multiple replicas.
29. **Gradual backend main.py decomposition** — SHOULD / no. Still a large module; extract routes in bounded groups with behavior-preserving tests.
30. **README, security and deployment documentation** — SHOULD / partial. Security and Replica benchmark docs exist; README and deployment guidance need a final verified refresh.

## Completed in this review

- Added Replica recon map, public benchmark, feature matrix and parity report.
- Added six-timeframe confluence resolver: all supported frames 1m/5m/15m/30m/1h/4h are ranked; higher frames can veto; lower frames cannot reverse the primary plan.
- Added regression tests for six-frame validation, 30m/4h authority, mixed higher-frame conflicts and lower-frame non-interference.
- Added backward-compatible per-account Exness encryption key rotation: old per-account ciphertext is read with the legacy key; new writes use the dedicated key and re-encrypt both account files.
- Ruff critical gate, targeted Mypy gate, Cloudflare Worker security tests and Gitleaks secret scan passed on the checked CI run.

## Latest validation status observed

- backend-tests: **in_progress**; active/failing steps: Run backend regression suite (in_progress)

Android unit tests passed on an earlier commit, but Android lint was cancelled; no successful lint/build result is confirmed for the latest token UI changes.

## Top five next tasks

1. Complete the latest backend regression run, including Exness key-rotation and multi-timeframe endpoint tests.
2. Get Android unit tests, lint and debug compilation green on latest main; separately verify upgrade signing with the existing keystore.
3. Finish Demo/Real learning isolation and prove empty Demo history is informational, not critical.
4. Add no-lookahead walk-forward, family-level ablation and minimum-sample/confidence-interval tests.
5. Extract the next bounded route group from `backend/main.py` and verify API compatibility.

## Evidence limitations

GitHub source and CI do not prove Blitz is running the same commit. No Blitz deployment, production secret values, live Exness account, Android device installation or real-money action was tested here.
