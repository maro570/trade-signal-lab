# Trade Signal Lab CI and Audit Plan — Superseded Status

This document preserves the intent of the earlier CI/audit work. Its former alternate-CI setup is retired; the current repository uses GitHub Actions only.

## Current delivery policy

- All changes for this work are committed to `main` only, as requested. No feature branches or pull requests are used.
- GitHub Actions is the sole CI provider for backend regression, Python/Cloudflare quality, Android validation, secret scanning and research checks.
- The Android release workflow remains manual and requires the original signing key. Debug APKs are test-only.
- The Blitz server build/deployment is the final, separately triggered stage after code validation and Android release checks.
- A green CI result is not evidence of a live Blitz deployment, a connected Exness Demo lifecycle, or trading profitability.

## Audit outcomes

- Backend regression suite previously passed with 666 tests on the recorded code commit.
- Python critical Ruff gate, targeted Mypy, Cloudflare Worker security tests and Gitleaks passed in the recorded validation runs.
- Android unit tests, lintDebug and assembleDebug passed on the validated app commit; the resulting debug APK is test-only.
- Desloppify remains a manual deep audit workflow; scanner output must be reviewed as findings, not treated as proof of zero debt.
- The current Replica parity report and `replica/final-review.md` are the source of truth for verified coverage and remaining blockers.

## Remaining verification

1. Keep the shared Exness history parser refactor under the current backend regression run; do not mark it verified until that run completes successfully.
2. Complete the connected Exness Demo lifecycle and reconciliation on the deployed backend.
3. Verify original Android signing-key continuity and an in-place update on the installed package.
4. Trigger the Blitz build only as the final stage, then verify deployed commit identity, health and persistent storage.
