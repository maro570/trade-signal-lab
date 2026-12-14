# Integrating Open-Source Trading and Research Patterns

This project adopts the useful engineering patterns from NautilusTrader, VectorBT, sktime, and River without importing their full runtimes into the constrained Blitz API container.

## [NautilusTrader](https://github.com/nautechsystems/nautilus_trader): event-driven order lifecycle

**Pattern adopted:** explicit order/request lifecycle, idempotent client request keys, immutable broker correlation identifiers, and reconciliation after uncertain acknowledgements or restarts.

**Existing implementation:** `backend/live_execution_store.py` persists idempotency requests and correlated quote/fill records. `backend/main.py::_reconcile_live_lifecycle_for_account` reconciles pending Exness operation IDs and verifies active protective SL/TP orders before considering the lifecycle healthy. Journal keys are account-scoped (`demo:` / `real:`).

**Boundary:** keep the Exness client and existing safety gates as the only production execution adapter. Do not embed NautilusTrader or give an external trading engine broker credentials. Real orders remain approval-gated and fail closed when journal durability is not attested.

## [VectorBT](https://github.com/polakowo/vectorbt): vectorized portfolio analysis

**Pattern adopted:** evaluate many bars and position weights with vector operations rather than a Python loop, and include transaction costs and drawdown in the same evaluation.

**Implementation:** `research/vectorized_backtest.py` applies a position at each bar to that bar's supplied next-bar return, calculates turnover from position changes, charges explicit cost per unit turnover, compounds equity, and reports maximum drawdown. Positions are bounded to [-1, 1]. It runs only in the isolated research worker and never emits signals or orders.

**Boundary:** do not install VectorBT in Blitz's production image or use its results as live eligibility without independent forward and holdout evidence.

## [sktime](https://github.com/sktime/sktime): rolling-origin time-series validation

**Pattern adopted:** expanding training windows with validation windows strictly later than the training observations. Validation windows do not overlap within a report.

**Implementation:** `research/forecast_benchmark.py::rolling_origin_splits` adds up to five expanding folds per matched account/symbol/timeframe/horizon/regime/model cohort. The report stores train and validation boundaries and metrics. No future row enters an earlier fold's training set.

**Boundary:** Demo and Real cohorts remain separate. Rolling-origin scores are diagnostics, not permission to alter engine weights.

## [River](https://github.com/online-ml/river): online drift detection

**Pattern adopted:** Page-Hinkley cumulative change detection on sequential matured forecast errors.

**Implementation:** `research/drift_report.py::page_hinkley_detect` compares current sMAPE with a reference mean, requires at least 30 matured samples in each sample, and writes an advisory JSON sidecar alongside the Evidently HTML report.

**Boundary:** drift alerts do not stop engines, change strategies, or alter Real-account settings. A detected shift triggers review and new out-of-sample validation only.

## Operational limits

- Research dependencies stay in `research/requirements.txt`; none are added to backend production requirements.
- Research input must be sanitized and must preserve account/cohort provenance.
- No raw credentials, broker IDs, or account payloads are exported to third-party research tools.
- Every candidate remains research-only until independent forward evidence, cost assumptions, and explicit user approval are satisfied.
