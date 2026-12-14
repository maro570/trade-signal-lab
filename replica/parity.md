# Replica parity report — Trade Signal Lab

Generated from the current feature matrix on 15 December 2026. This is a transparent implementation-readiness score for TSL's own requirements and public benchmark patterns, not a score against a proprietary competitor application.

- Weighted feature coverage: **48.5%** (33 / 68 points; must=3, should=2, could=1; partial counts half).
- Must-have rows fully verified: **5/18**.
- Verdict: **not shippable yet** under the Replica rule because multiple must-have items remain partial/no and current-main Android/backend regression runs are not all confirmed.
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
14. **Provider consensus and per-provider failure transparency** — SHOULD / partial. Provider status endpoints exist; validate response attribution and partial-failure UX.
15. **Forecast self-scoring and confidence intervals** — SHOULD / partial. Forecast observations/performance exist; calibration and uncertainty reporting remain.
16. **Session and trusted economic-news filters** — SHOULD / no. Do not add until trusted source, freshness policy and fail-safe behavior are specified.
17. **Risk metrics and Monte Carlo stress analysis** — SHOULD / partial. Monte Carlo and risk routes exist; validate net costs and separate account datasets.
18. **Accessible contrast, focus and screen-reader labels** — SHOULD / no. Need measured contrast and Android accessibility audit.
19. **Shared multi-instance rate limiting** — SHOULD / no. Current limit is process-local; gateway/shared store is still required for multiple replicas.
20. **Gradual backend main.py decomposition** — SHOULD / no. Still a large module; extract routes in bounded groups with behavior-preserving tests.

## Work completed in this review

- Added a Replica-style recon map, benchmark, and standardized feature matrix.
- Added a six-timeframe confluence resolver and tests; 30m and 4h now participate in the higher-timeframe veto hierarchy.
- Added backward-compatible Exness per-account key-rotation fallback and regression tests.
- Confirmed Ruff critical gate, targeted Mypy gate, Cloudflare Worker security tests and Gitleaks secret scan passed on the checked CI run.
- Full backend regression is still pending/cancelled in the observed run; Android validation has not produced a successful result for the latest UI-token edits.

## Top five next tasks

1. Get backend regression suite green on the latest `main`, including Exness key-rotation and multi-timeframe endpoint tests.
2. Get Android unit tests, lint and debug compilation green on latest `main`; then separately verify upgrade signing with the existing keystore.
3. Finish Demo/Real isolation and the empty-history non-critical regression.
4. Add walk-forward/no-lookahead and family-level ablation tests with minimum sample sizes.
5. Extract the next bounded route group from `backend/main.py` and verify API compatibility.

## Evidence limitations

GitHub source and CI do not prove Blitz is running the same commit. No Blitz deployment, production secret values, live Exness account, Android device installation or real-money action was tested here.
