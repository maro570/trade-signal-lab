# Trade Signal Lab — isolated research stack

This directory is a **separate research worker**, not part of the Blitz API image. Its dependencies must never be added to `backend/requirements.txt`, `backend/requirements-ml.txt`, or the live Dockerfile. The worker has no Exness credentials, no broker client, no order endpoint, and no permission to write the production SQLite journals.

## First working tool: chronological forecast benchmark

The existing backend journal is the source of truth for forward forecast outcomes. This CLI opens that SQLite database in read-only mode and reports only verified complete eight-engine batches with explicit Demo/Real provenance. Legacy rows remain in the journal but are excluded from learning. Each cohort is isolated by:

- account mode (Demo or Real; never pooled)
- supported intraday timeframe only: 1m, 5m, 15m, 30m, 1h, or 4h (daily and higher are excluded)
- instrument / symbol
- timeframe
- forecast horizon
- market regime
- engine

It uses a chronological 60/20/20 train/validation/holdout split. The holdout is report-only and must not be used for tuning. Eligibility is based on directional samples; flat outcomes are reported separately and do not inflate directional accuracy or satisfy the sample gate. A cohort below the configured directional-sample minimum is explicitly ineligible. It reports MAE, sMAPE and direction accuracy; these are forecast metrics, not evidence of profitable trading. It can optionally log aggregate metrics to MLflow.

Example (run inside the isolated research image or a separate research host):

```bash
python research/forecast_benchmark.py \
  --db-path /path/to/read-only-copy/forecast_monitor.sqlite3 \
  --output research-output/forecast-benchmark.json \
  --minimum-samples 30
```

To log aggregate metrics to a separately managed MLflow tracking server, set `MLFLOW_TRACKING_URI` and run with `--mlflow`. The CLI logs cohort metadata and metrics only; it does not upload raw trades, credentials, or deal identifiers.

### StatsForecast baseline (not a ninth engine)

`research/statsforecast_baseline.py` runs rolling-origin cross-validation with the simple Naive statistical baseline. It requires a CSV with `unique_id,ds,y` (series, UTC timestamp, close price) and at least 30 + horizon × windows observations per series.

```bash
python research/statsforecast_baseline.py --input matched-candles.csv \\
  --output research-output/naive-baseline.json --freq 5min \\
  --horizon 1 --windows 5
```

Compare it only against the same account mode, symbol, timeframe, source, horizon and market regime as the eight approved engines. It never enters the production engine registry.

### Evidently drift report

The separate `research/drift_report.py` command compares two sanitized CSV samples containing only `absolute_error`, `smape_pct`, and `direction_correct`. It requires at least 30 valid matured forecasts in each sample and writes an HTML drift report.

```bash
python research/drift_report.py --reference reference-errors.csv \\
  --current recent-errors.csv --output research-output/forecast-drift.html
```

Do not compare different instruments, timeframes, horizons, models, or regimes in one drift run. The input CSVs must represent the same cohort.

## Research safety and evidence

- Rolling-origin folds are chronological and reject overlapping validation windows; a future target timestamp cannot enter the training window for an earlier validation fold.
- Page-Hinkley watches only matured forecast-error cohorts and emits an advisory drift warning. It cannot update model weights, strategy parameters, account settings, or trading state.
- Keep Demo and Real, instrument, timeframe, forecast horizon, regime, and model cohorts isolated. A research report is not a live-performance or profitability claim.
- Verify the isolated research stack with `python -m compileall -q research`, `python -m pytest -q research/tests`, and `pip check` from the research environment.

## Selected GitHub projects

| Project | License | Intended use | Boundary |
|---|---|---|---|
| [Evidently](https://github.com/evidentlyai/evidently) | Apache-2.0 | Data quality, forecast drift and monitoring reports | Research worker only; do not add to Blitz API |
| [MLflow](https://github.com/mlflow/mlflow) | Apache-2.0 | Experiment lineage, metrics, parameters and artifacts | Research worker only; use a private tracking server |
| [Optuna](https://github.com/optuna/optuna) | MIT | Bounded parameter search for strategies/forecast settings | Validation data only; untouched holdout once; never changes live config |
| [StatsForecast](https://github.com/Nixtla/statsforecast) | Apache-2.0 | Statistical baseline forecasts (SeasonalNaive, AutoETS/AutoARIMA where suitable) | Benchmark baseline, not a ninth production engine |
| [DuckDB](https://github.com/duckdb/duckdb) | MIT | Fast local analytics over exported Parquet/CSV and research snapshots | Offline/research data only |
| [QuantStats](https://github.com/ranaroussi/quantstats) | Apache-2.0 | Return-series and drawdown reports | Deferred until a complete, cost-adjusted equity curve exists |
| [FoundationForecast](https://github.com/TimeCopilot/foundationforecast) | Apache-2.0 wrapper | Compare compatible time-series foundation-model adapters through one API | Separate optional environment; model weights and hosted APIs retain their own licenses |
| [Promptfoo](https://github.com/promptfoo/promptfoo) | MIT | Regression tests and red-team evaluation for the four AI reviewer prompts | Run against synthetic/redacted fixtures; no credentials or raw account history |
| [Hypothesis](https://github.com/HypothesisWorks/hypothesis) | MPL-2.0 | Property-based tests for data/metric invariants | Development/CI only |
| [Schemathesis](https://github.com/schemathesis/schemathesis) | MIT | OpenAPI contract and edge-case testing | QA only, pointed at a local test app with mocked broker calls |

The default research manifest intentionally excludes FoundationForecast and other deep-learning model adapters. Install `research/requirements.txt` only in the separate worker. Install `research/requirements-dev.txt` only in a research QA environment; it includes Hypothesis and Schemathesis for property-based and API contract testing. The CI workflow resolves the default research dependencies separately from the live backend. The optional `requirements-foundation-models.txt` exists for a separate adapter sandbox only; it must not be installed with the default research image or the live backend. Model checkpoint licenses must be checked individually before commercial use. The Promptfoo suite is implemented under [research/ai-evals](ai-evals/README.md). It runs manually against the authenticated Demo review endpoint; CI uses mocked responses only and never spends provider quota.\n\nThe dependency manifest intentionally excludes trading frameworks and extra deep-learning model stacks. We do not add NautilusTrader/LEAN (no verified Exness adapter and substantial integration scope), FinRL (RL is research-only and can optimize to unstable policies), Freqtrade/CCXT (crypto-specific), vectorbt (Commons Clause licensing concern in this project's licensing review), or an LLM agent framework that could blur the strict advisory-only boundary.

## Why not run everything on Blitz?

The live API shares limited memory with the eight approved inference engines. Evidently, MLflow, StatsForecast and analytics stacks add substantial transitive dependencies and may compete with the existing Torch 2.5.1+cpu environment. They therefore live in a separate Python 3.12 image and are not installed by Blitz. Only small aggregate reports and versioned candidate configurations may be sent back to the API after deterministic validation.

## Promotion protocol

1. Export a read-only snapshot of the forecast journal and, when available, the complete Demo position/equity ledger.
2. Validate schema, timestamps, duplicates, missingness, instrument/timeframe/horizon alignment and cost completeness.
3. Benchmark all eight existing engines separately within each account mode. Demo and Real are never pooled. Statistical baselines are comparators, not active engines.
4. Run Optuna only on training/validation windows with bounded search spaces and explicit complexity penalties.
5. Evaluate the chosen candidate once on the untouched chronological holdout and on walk-forward windows.
6. Include spread, commission, swap, fees and slippage for strategy PnL. If any cost is missing, the trade is excluded from net-PnL optimization rather than assigned zero cost.
7. Store code revision, dataset fingerprint, parameters, metrics, sample counts and rollback config in MLflow.
8. Generate a candidate report. No AI provider or research tool can change engine/strategy settings or risk limits directly.
9. Apply research candidates to Demo only after deterministic checks; Real promotion requires separate explicit approval after the full readiness gates.

## Run locally or in a separate worker

```bash
docker build -f research/Dockerfile -t tsl-research .
docker run --rm -v /path/to/read-only-copy:/data:ro \
  -v "$PWD/research-output:/opt/tsl-research/research-output" \
  tsl-research --db-path /data/forecast_monitor.sqlite3 \
  --output research-output/forecast-benchmark.json
```

No broker token or API key is required by the benchmark CLI.


## Unified AI research evidence handoff

The isolated worker can package the outputs of the research tools into one bounded,
sanitized JSON bundle. This is the bridge to the authenticated Demo-review endpoint;
the worker does not need Exness credentials and does not connect to the broker.

Place machine-readable summaries in one directory using these exact filenames:

| Tool | Input filename |
|---|---|
| Forecast Benchmark | `forecast-benchmark.json` |
| Evidently drift summary | `evidently-drift-summary.json` |
| StatsForecast baseline | `statsforecast-baseline.json` |
| Optuna experiment summary | `optuna-summary.json` |
| MLflow aggregate export | `mlflow-summary.json` |
| QuantStats report | `quantstats-summary.json` |
| DuckDB data-quality summary | `duckdb-quality-summary.json` |

Missing reports are explicitly marked `not_provided`; malformed reports are marked
`invalid`. The aggregator strips fields that could carry credentials, account/deal/order/
position identifiers, paths, or URLs, bounds nested data and list sizes, and records a
safety contract. Do not put raw trade rows, broker IDs, API keys, or account identifiers
in these input summaries.

Build the bundle inside the research worker:

```bash
python research/evidence_aggregator.py --input-dir research-output/source-summaries \
  --output research-output/ai-evidence-bundle.json
```

To hand it to the API, use the dedicated `TSL_RESEARCH_WORKER_TOKEN`. It is
accepted only by the read-only snapshot and sanitized-evidence upload routes; it is
not an admin token, API token, live-confirmation token, or broker credential.

```bash
export TSL_PUBLIC_EDGE_URL="https://trade-signal-lab.maroahmed570.workers.dev"
export TSL_PUBLIC_EDGE_ALLOWED_HOSTS="trade-signal-lab.maroahmed570.workers.dev"
export TSL_RESEARCH_SNAPSHOT_API_URL="$TSL_PUBLIC_EDGE_URL/ai/supervisor/research-snapshot"
export TSL_RESEARCH_EVIDENCE_API_URL="$TSL_PUBLIC_EDGE_URL/ai/supervisor/research-evidence"
export TSL_RESEARCH_WORKER_TOKEN="A_SEPARATE_RANDOM_32_TO_128_CHARACTER_SECRET"
python research/run_research_cycle.py --snapshot-url "$TSL_RESEARCH_SNAPSHOT_API_URL" \
  --output-dir research-output --upload
```

The API validates the schema and safety attestations, rejects sensitive field names and
non-finite numbers, and stores the latest 20 bundles in its persistent data directory.
The Demo-history AI review includes the latest accepted bundle in the same sanitized
snapshot sent to eligible reviewers. Retrieve it with
`GET /ai/supervisor/research-evidence` using `X-Admin-Token`. A missing bundle is
reported explicitly rather than fabricated.

**Important:** this handoff transports summaries; it does not manufacture missing
Evidently, Optuna, MLflow, QuantStats, or DuckDB results. QuantStats remains unavailable
until a complete cost-adjusted equity curve is proven. Optuna tuning remains blocked
until a valid training/validation dataset and untouched holdout are available. The AI
reviewers can critique evidence and propose tests, but cannot change settings, risk
limits, or place orders. Real-account promotion remains a separate approval gate.


## One-command research cycle and evidence bundle

Use `research/run_research_cycle.py` inside the isolated worker with either a
read-only mounted journal or the scoped HTTPS snapshot endpoint. The endpoint returns
only matured, complete eight-engine forecast rows, preserves Demo/Real provenance,
and omits database IDs, source keys, account IDs, credentials, and order data. The
runner writes a temporary local SQLite copy and never receives broker or admin
credentials. It always runs the chronological forecast benchmark and writes a
complete bundle with explicit statuses. Optional tools run only when their matching
source files are supplied.

For the Cloudflare-routed snapshot, run:

```bash
export TSL_RESEARCH_SNAPSHOT_API_URL="$TSL_PUBLIC_EDGE_URL/ai/supervisor/research-snapshot"
python research/run_research_cycle.py --snapshot-url "$TSL_RESEARCH_SNAPSHOT_API_URL" \
  --output-dir research-output
```

```bash
python research/run_research_cycle.py \
  --forecast-db /data/readonly/forecast_monitor.sqlite3 \
  --output-dir research-output
```

Optional matched-cohort inputs:

```bash
python research/run_research_cycle.py \
  --forecast-db /data/readonly/forecast_monitor.sqlite3 \
  --output-dir research-output \
  --drift-reference reference-errors.csv \
  --drift-current recent-errors.csv \
  --statsforecast-input matched-candles.csv --freq 5min \
  --horizon 1 --windows 5 \
  --duckdb-input research-snapshot.parquet
```

To log aggregate forecast metrics to the separately managed MLflow tracking server,
add `--mlflow` and configure `MLFLOW_TRACKING_URI`. To upload the sanitized bundle to the Demo review service, configure
`TSL_RESEARCH_EVIDENCE_API_URL` and `TSL_RESEARCH_WORKER_TOKEN` in the worker's
protected runtime environment, then add `--upload`. The same scoped token authorizes
the read-only snapshot endpoint. Never place it in command-line arguments, source
files, logs, or chat; store it only in the backend environment and the isolated
runner's secret store.

The orchestrator deliberately writes Optuna and QuantStats as `blocked` until their
evidence prerequisites are met. It does not optimize parameters, construct a fake
equity curve, or fill missing reports with fabricated metrics. Evidently drift is
reported as an HTML artifact plus sample metadata; the metadata is not a numeric
drift score. DuckDB emits only aggregate row/column/null counts, not raw rows.

### Automated Cloudflare research cycle

`.github/workflows/research-cycle.yml` runs daily in an ephemeral GitHub-hosted
runner and can also be started manually. It reads the non-secret
`TSL_PUBLIC_EDGE_URL` and `TSL_PUBLIC_EDGE_ALLOWED_HOSTS` repository variables and the scoped
`TSL_RESEARCH_WORKER_TOKEN` secret. The Worker injects its server-side
`TSL_API_TOKEN` only for the two fixed research routes; the runner never receives
that API token. The backend accepts the worker token only for GET
`/ai/supervisor/research-snapshot` and POST `/ai/supervisor/research-evidence`.
If either runner setting is absent, the scheduled job records that it skipped and
does not fetch or upload data.

The research worker has no Exness credentials, admin token, live-confirmation token,
order endpoints, or production-settings write path. Its only write is a bounded,
sanitized evidence bundle that enters the AI review queue; approval remains a
separate human-controlled action. The snapshot endpoint opens the forecast journal
in SQLite read-only mode and exports only matured rows with
`ensemble_complete=1`, supported timeframes, and explicit `demo` or `real`
provenance. The default maximum data age is 365 days (`TSL_RESEARCH_MAX_AGE_DAYS`,
server-side, bounded to 1–3650 days). Snapshot metadata—including the age window,
row count, and whether the 10,000-row cap truncated the data—is preserved in the
uploaded evidence bundle and the workflow summary.

### Strategy parameter optimizer (research worker only)

The optional strategy parameter search tunes the six existing `minimum_strength`
thresholds (0–3) without changing the production configuration. It uses the first
60% of the supplied chronological data as warm-up/training, selects candidates on
the next 20%, and evaluates the selected candidates once on the untouched final
20%. The objective penalizes drawdown and requires at least 30 closed validation
and holdout observations per strategy. It writes `strategy-parameter-optimizer.json`
and the evidence aggregator includes that report in the sanitized handoff.

The CSV must contain `timestamp,open,high,low,close` and optional `volume`. Export the current saved strategy configuration to JSON and pass it with `--strategy-config`; without it the worker explicitly uses safe defaults rather than pretending it knows the live configuration.
Timestamps are Unix seconds in strictly increasing order. At least 240 and at most
2000 candles are required. Supply an explicit round-trip cost estimate; missing
costs are never treated as zero.

```bash
python research/run_research_cycle.py \
  --forecast-db /data/readonly/forecast_monitor.sqlite3 \
  --output-dir research-output \
  --strategy-candles /data/readonly/EURUSD-5m.csv \
  --strategy-config /data/readonly/strategy-config.json \
  --strategy-symbol EURUSD --strategy-timeframe 5m --strategy-market forex \
  --strategy-cost-bps 2.5
```

The supplied CSV and cost estimate are **not** considered broker-verified by this
tool. Even a candidate that passes the untouched holdout is marked
`approval_eligible=false`; it cannot enter the Demo approval queue until its
source is independently tied to Exness Demo and spread, commission, fees, swap,
slippage, volume and account-currency semantics are reconciled. No production
configuration is written, no Real data is used, and no orders are sent. The
optimizer searches only an existing signal-strength control; it does not claim
to optimize undocumented indicator constants such as RSI/EMA periods.

### Engine and strategy proposal reports

The research cycle also emits `engine-weight-proposals.json`. It compares only the
eight approved engines inside identical account-mode/symbol/timeframe/horizon/regime
cohorts, never mixing Demo and Real evidence, and uses validation metrics only. The
minimum validation sample gate counts directional outcomes, not flat observations. Candidate multipliers are bounded to 0.90–1.10; holdout
metrics are reported separately and never used to calculate a proposal. The output is
advisory only and does not update `engine_config.sqlite3`.

It also emits `strategy-proposals.json` with an explicit blocked status until the
Exness cost-sign/currency semantics are verified and a complete cost-adjusted Demo
outcome dataset exists. AI reviewers may critique the evidence and suggest tests, but
neither AI nor the research worker can save production settings.


### Rolling-origin engine evaluation (sktime-inspired)

The benchmark also reports up to five expanding rolling-origin folds per eligible cohort. Each fold trains only on earlier matured observations and evaluates the next non-overlapping validation window. The fold report is diagnostic only; it does not select weights or modify strategies. This brings the time-series evaluation discipline used by sktime into the existing isolated benchmark without adding another forecasting framework.

### Vectorized position-series comparison (VectorBT-inspired)

`research/vectorized_backtest.py` evaluates a caller-supplied position series against next-bar returns using NumPy vector operations, turnover-based round-trip costs, compounded equity and maximum drawdown. Positions are bounded to [-1, 1], cost assumptions must be explicit, and the output is research-only. It is not wired to the live signal or order path and does not require VectorBT itself in the production runtime.

### Page-Hinkley drift alert (River-inspired)

The Evidently report now also writes a `.page-hinkley.json` sidecar for sustained increases in matured forecast sMAPE. It requires at least 30 samples in each same-cohort reference/current set. The alert is advisory and never disables or promotes a model or strategy. This keeps drift monitoring lightweight and dependency-free in the Blitz backend.

### NautilusTrader lifecycle patterns

The production Exness path remains the existing broker client and execution journal. We reuse the useful architectural ideas—explicit order lifecycle transitions, account-scoped idempotency, immutable request/fill records, and event-driven reconciliation—without embedding NautilusTrader's larger C++/Python trading runtime or giving it broker credentials. The current live execution store remains the single source of truth for order recovery.


**Drift input safety:** the Page-Hinkley/Evidently report requires each CSV to identify exactly one account, symbol, timeframe, horizon, regime and model. Reference and current windows must match that full cohort, and the current target-candle range must begin strictly after the reference range. The Page-Hinkley sidecar is included in the evidence bundle and filtered by Demo/Real account when the backend reads it.


### Exporting drift samples without mixing Demo and Real

Use `research/export_drift_samples.py` twice for the same exact cohort: one older reference interval and one later current interval. The command requires account mode, symbol, timeframe, horizon, market regime, model and half-open UTC target timestamp bounds. It exports only complete matured eight-engine observations, requires at least 30 samples, and computes sMAPE/directional correctness from the recorded origin, forecast and actual closes. The report refuses mismatched cohorts or overlapping/reversed time windows.
