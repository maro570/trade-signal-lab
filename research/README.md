# Trade Signal Lab — isolated research stack

This directory is a **separate research worker**, not part of the Blitz API image. Its dependencies must never be added to `backend/requirements.txt`, `backend/requirements-ml.txt`, or the live Dockerfile. The worker has no Exness credentials, no broker client, no order endpoint, and no permission to write the production SQLite journals.

## First working tool: chronological forecast benchmark

The existing backend journal is the source of truth for forward forecast outcomes. This CLI opens that SQLite database in read-only mode and reports each cohort separately by:

- instrument / symbol
- timeframe
- forecast horizon
- market regime
- engine

It uses a chronological 60/20/20 train/validation/holdout split. The holdout is report-only and must not be used for tuning. A cohort below the configured sample minimum is explicitly ineligible. It reports MAE, sMAPE and direction accuracy; these are forecast metrics, not evidence of profitable trading. It can optionally log aggregate metrics to MLflow.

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

Compare it only against the same symbol, timeframe, source, horizon and market regime as the eight approved engines. It never enters the production engine registry.

### Evidently drift report

The separate `research/drift_report.py` command compares two sanitized CSV samples containing only `absolute_error`, `smape_pct`, and `direction_correct`. It requires at least 30 valid matured forecasts in each sample and writes an HTML drift report.

```bash
python research/drift_report.py --reference reference-errors.csv \\
  --current recent-errors.csv --output research-output/forecast-drift.html
```

Do not compare different instruments, timeframes, horizons, models, or regimes in one drift run. The input CSVs must represent the same cohort.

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
3. Benchmark all eight existing engines separately. Statistical baselines are comparators, not active engines.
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
