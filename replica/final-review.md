# Replica final review — Trade Signal Lab

Updated: 2026-12-15

## Delivery policy

- GitHub Actions is the only CI provider retained in this repository.
- CircleCI configuration and its setup guide are removed.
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
- [x] Backend regression: 666 tests passed on commit `5603af1`.
- [x] Python quality and Cloudflare Worker security checks passed on the same validation wave.
- [x] Android unit tests, `lintDebug` and `assembleDebug` passed on commit `5a4b8df` (GitHub Actions run `49424676736`).
- [x] Gitleaks passed on the validated Android/UI commit.
- [x] Empty Demo history is represented as a normal state; upstream 502/429 remains an error.
- [x] GitHub Actions replaces CircleCI as the sole retained CI provider.
- [x] Exness remains the only broker; Demo/Real learning evidence is account-scoped; Real/unattended execution remains fail-closed.

## Still open — cannot be marked complete from repository-only evidence

1. **Blitz deployment:** trigger the build from Blitz for the exact validated commit, then verify the deployed commit, health, durable storage and restart behavior. No deployment is claimed here.
2. **Exness Demo end-to-end:** connect the real Demo profile and verify market data, 512-candle engine run, strategy fusion, proposal/approval, broker acknowledgement, deals/history, costs, reconciliation and restart recovery.
3. **Demo/Real production migration:** verify the independent encrypted profile files and key rotation on the actual persistent volume with a backup and rollback plan.
4. **Cloudflare trust chain:** verify the configured origin/control secrets and forwarded-header behavior against the deployed Worker and backend.
5. **Research evidence:** complete chronological no-lookahead walk-forward evaluation, family ablation, regime calibration and forecast confidence intervals on sufficient real historical samples.
6. **Backend structure/security:** continue safe extraction from the large `backend/main.py`; replace process-local rate limiting for multi-instance deployment and enforce streamed request-body limits.
7. **Android release continuity:** build with the original signing key and verify an in-place update on the installed package. The unsigned/debug CI APK is test-only.
8. **Provider readiness:** configure and probe each intended provider on the server; FreeLLMAPI remains inactive until its own key/base URL/model allowlist are configured.
9. **Latest history parser refactor:** shared Demo/Real limit parsing was extracted and regression tests were added on commit `ce230c1`; the corresponding Backend regression run `49427071217` is still pending with no job assigned, so this change is not yet marked CI-verified.

## Safety and evidence rules

- No live or unattended Real execution is enabled by this review.
- No synthetic/mock CI result is described as a live broker or production deployment test.
- Missing credentials, external dashboard actions and device-only checks remain explicit blockers, not fabricated successes.
- A parity percentage is a documentation/feature coverage measure, not a profitability, security certification or live-readiness score.
