"""Honest capability registry for optional AI/quant research components.

Detection is metadata-only: optional packages are not imported or downloaded.
A catalog entry is never represented as integrated merely because its name is known.
"""
from __future__ import annotations
import importlib.util
from typing import Any

ACTIVE_EIGHT_ENGINES = [
    {"id":"chronos_bolt_tiny","name":"Chronos Bolt Tiny","environment":"chronos","checkpoint":"/app/data/models/chronos-bolt-tiny"},
    {"id":"chronos_2","name":"Chronos-2","environment":"chronos","checkpoint":"/app/data/models/chronos-2"},
    {"id":"granite_ttm_r2","name":"Granite TTM R2","environment":"granite","checkpoint":"/app/data/models/granite-ttm-r2"},
    {"id":"kronos_mini","name":"Kronos Mini","environment":"kronos","checkpoint":"/app/data/models/kronos-mini"},
    {"id":"toto_2_22m","name":"Toto 2.0 22M","environment":"toto","checkpoint":"/app/data/models/toto-2.0-22m"},
    {"id":"toto_2_4m","name":"Toto 2.0 4M","environment":"toto","checkpoint":"/app/data/models/toto-2.0-4m"},
    {"id":"tirex","name":"TiRex","environment":"tirex","checkpoint":"/app/data/models/tirex"},
    {"id":"sundial_base_128m","name":"Sundial Base 128M","environment":"sundial","checkpoint":"/app/data/models/sundial-base-128m"},
]

OPTIONAL_COMPONENTS = [
    {"id":"regime_aware_strategy_engine","name":"Six-family regime-aware strategy research engine",
     "category":"strategy_engine","status":"integrated_builtin","packages":[],
     "endpoint":"POST /research/strategy-ensemble",
     "notes":"EMA directional-efficiency trend (not ADX), Donchian/ATR breakout, Bollinger/RSI mean reversion, MACD/ROC momentum, volatility expansion, and OHLC-only swing-level sweep reversal (not order-book liquidity). Research-only; cannot execute or promote live signals."},

    {"id":"scikit_learn_ensemble","name":"Scikit-learn ML ensemble","category":"forecasting",
     "status":"integrated_optional","packages":["sklearn"],"endpoint":"POST /research/ml-ensemble",
     "notes":"Logistic regression, random forest and histogram gradient boosting; chronological holdout; experimental only."},
    {"id":"naive_forecast_baselines","name":"Naive and robust momentum baselines","category":"forecasting",
     "status":"integrated_builtin","packages":[],"endpoint":"POST /research/forecast-evaluation",
     "notes":"Last value, recent drift, median-return drift, damped trend and EMA momentum comparators; no learned weights."},
    {"id":"damped_holt_forecaster","name":"Damped Holt statistical forecaster","category":"forecasting",
     "status":"integrated_builtin","packages":[],"endpoint":"POST /research/holt-forecast",
     "notes":"Dependency-free level/trend smoothing with small-grid parameter selection on history only; research forecast, never a trade signal."},
    {"id":"walk_forward_benchmark","name":"Expanding-window walk-forward benchmark","category":"model_evaluation",
     "status":"integrated_optional","packages":["sklearn"],"endpoint":"POST /research/walk-forward",
     "notes":"Three learned classifiers and two naive baselines evaluated over sequential test windows; research only."},
    {"id":"optuna_nested_tuning","name":"Optuna nested chronological tuning","category":"optimization",
     "status":"integrated_optional","packages":["optuna"],"endpoint":"POST /research/optuna-tune",
     "notes":"TPE tuning uses inner expanding windows within the training segment; the outer holdout is excluded from optimization."},
    {"id":"chronos2","name":"Chronos-2","category":"time_series_foundation_model","status":"adapter_integrated_weights_unverified","packages":["chronos"],"endpoint":"POST /research/chronos2-forecast","license":"Apache-2.0 model card; verify before redistribution","notes":"Adapter, endpoint and offline runtime preflight are integrated; real checkpoint inference remains unverified; weights load only on explicit request; CPU default; research-only."},
    {"id":"timesfm","name":"Google TimesFM 2.5","category":"time_series_foundation_model","status":"adapter_integrated_weights_unverified","packages":["timesfm"],"endpoint":"POST /research/foundation-forecast","license":"TimesFM 2.5 weights Apache-2.0; TimesFM 3.0 weights are non-commercial","notes":"Lazy-loaded explicit-request adapter for the 2.5 checkpoint; never silently selects 3.0."},
    {"id":"granite_patchtst_fm_r2","name":"IBM Granite TimeSeries PatchTST-FM-r2","category":"time_series_foundation_model","status":"research_catalog_only","packages":["tsfm_public"],"license":"Dual-licensed Apache-2.0 or OpenMDW-1.0 per official model card","notes":"Not integrated. Approximately 385M parameters, context up to 8192 and 99-quantile head. IBM model selector estimates 1.43GB F32 weights and about 2GB VRAM for its stated inference configuration; actual CPU/RAM/speed must be measured before considering free-tier deployment."},
    {"id":"moirai","name":"Salesforce Moirai 2.0-R-small","category":"time_series_foundation_model","status":"adapter_integrated_weights_unverified","packages":["uni2ts"],"endpoint":"POST /research/foundation-forecast","license":"Research-only model release; review model card/AUP","notes":"Lazy-loaded adapter; restricted to research evaluation and paper trading."},
    {"id":"kronos","name":"Kronos-small financial K-line model","category":"time_series_foundation_model","status":"adapter_integrated_weights_unverified","packages":["model"],"endpoint":"POST /research/foundation-forecast","license":"MIT","notes":"OHLCV-specific lazy-loaded adapter; requires official Kronos source repository and tokenizer/model checkpoints."},
    {"id":"tirex","name":"NX-AI TiRex","category":"time_series_foundation_model","status":"adapter_integrated_weights_unverified","packages":["tirex"],"endpoint":"POST /research/foundation-forecast","license":"NX-AI Community License","notes":"Lazy-loaded local checkpoint adapter; Linux/macOS support and community license restrictions apply."},
    {"id":"sundial","name":"THUML Sundial Base 128M","category":"time_series_foundation_model","status":"adapter_integrated_weights_unverified","packages":["transformers"],"endpoint":"POST /research/foundation-forecast","license":"Apache-2.0","notes":"Lazy-loaded Transformers adapter; model-specific generation output must pass finite-value validation."},
    {"id":"toto","name":"Datadog Toto 2.0-22M","category":"time_series_foundation_model","status":"adapter_integrated_weights_unverified","packages":["toto2"],"endpoint":"POST /research/foundation-forecast","license":"Apache-2.0","notes":"Lazy-loaded smallest Toto 2.0 checkpoint; requires Python 3.12+ and PyTorch 2.5+ per upstream documentation."},
    {"id":"moment","name":"MOMENT","category":"time_series_foundation_model","status":"research_catalog_only","packages":["momentfm"],"notes":"Not loaded; evaluate forecasting/anomaly tasks separately."},
    {"id":"granite_ttm","name":"IBM Granite TinyTimeMixer (TTM)","category":"time_series_foundation_model","status":"adapter_integrated_weights_unverified","packages":["tsfm_public"],"endpoint":"POST /research/ttm-forecast","license":"Apache-2.0 model card for granite-timeseries-ttm-r2; verify before redistribution","notes":"Lazy-loaded optional pretrained checkpoint with offline runtime preflight; 512-point context, CPU default, explicit z-score scaling; forecast-only and paper-only; real checkpoint inference remains unverified."},
    {"id":"rolling_origin_forecast_evaluation","name":"Rolling-origin forecast evaluation","category":"model_evaluation","status":"integrated_builtin","packages":[],"endpoint":"POST /research/forecast-evaluation","notes":"Scores forecasts against later observed candles with MAE, sMAPE and directional accuracy; includes last-value, recent-drift, median-return drift, damped-trend and EMA-momentum baselines; optional foundation-model replay is explicitly opt-in."},
    {"id":"unified_model_comparison","name":"Unified chronological model comparison","category":"model_evaluation","status":"integrated_builtin","packages":[],"endpoint":"POST /research/model-comparison","notes":"Reports classifier holdout/walk-forward/Optuna separately from TTM/Chronos price forecasts; never compares incompatible metrics or promotes live signals."},
    {"id":"finbert","name":"FinBERT","category":"financial_nlp","status":"research_catalog_only","packages":["transformers"],"license":"ProsusAI/finbert weights: CC BY-NC-SA 4.0 per current Hugging Face model card","notes":"Not loaded. Weights are non-commercial/share-alike; repository code license does not automatically cover weights. Requires lawful timestamped news/text source and explicit use-case license review."},
    {"id":"qwen_gemma","name":"Qwen / Gemma small models","category":"language_model","status":"research_catalog_only","packages":["transformers"],"notes":"Not bundled; exact weights, license and hosting costs must be checked."},
    {"id":"mlflow","name":"MLflow","category":"experiment_tracking","status":"research_catalog_only","packages":["mlflow"],"notes":"Not installed; optional research tracking only."},
    {"id":"qlib","name":"Qlib","category":"quant_research","status":"research_catalog_only","packages":["qlib"],"notes":"Not integrated; evaluate dependencies and license before adoption."},
    {"id":"finrl","name":"FinRL","category":"reinforcement_learning","status":"research_catalog_only","packages":["finrl"],"notes":"Not integrated; no live execution or broker credentials."},
    {"id":"vectorbt_backtrader","name":"VectorBT / Backtrader","category":"backtesting",
     "status":"research_catalog_only","packages":["vectorbt","backtrader"],"notes":"Not integrated; compare against existing backtester and review edition licenses."},
    {"id":"ai_runtime_validation","name":"Local AI runtime smoke-test harness","category":"model_evaluation",
     "status":"integrated_builtin","packages":[],"endpoint":"POST /research/ai-runtime-validation",
     "notes":"Executes the installed sklearn stack and only cached Chronos-2/Granite TTM checkpoints; synthetic fixtures only; no network or downloads."},
]


def model_registry(ai_providers: dict[str, Any] | None = None) -> dict[str, Any]:
    components=[]
    for item in OPTIONAL_COMPONENTS:
        row=dict(item)
        row["package_available"] = (True if not row["packages"] else any(
            (p == "model" and __import__("os").getenv("KRONOS_REPO_PATH", "").strip() and
             (__import__("pathlib").Path(__import__("os").getenv("KRONOS_REPO_PATH").strip()) / "model.py").is_file())
            or importlib.util.find_spec(p) is not None for p in row["packages"]))
        components.append(row)
    return {
        "components":components,
        "active_eight_engine_ensemble":{
            "engines":[{**item,"status":"subprocess_inference_integrated_server_validation_pending",
                        "execution_enabled":False} for item in ACTIVE_EIGHT_ENGINES],
            "inference_pipeline_integrated":True,
            "inference_endpoint":"POST /research/eight-engine-ensemble",
            "process_isolation":"one dedicated virtualenv subprocess per engine; sequential CPU inference",
            "ready_for_live_execution":False,
            "blocking_reason":"Inference orchestration is integrated, but real Blitz checkpoint inference, chronological out-of-sample calibration, transaction-cost validation, and Exness execution/reconciliation verification are still required.",
            "policy":"The pipeline can run research forecasts only. It never enables live trading or sends broker requests; all eight forecasts must succeed before a consensus summary is emitted.",
        },
        "ai_review_providers":ai_providers or {},
        "counts":{
            "integrated":sum(x["status"].startswith(("integrated", "adapter_integrated")) for x in components),
            "research_only":sum(x["status"]=="research_catalog_only" for x in components),
            "optional_packages_detected":sum(x["package_available"] for x in components),
        },
        "policy":"No model downloads or network calls occur during registry inspection. Adapter integration does not imply checkpoint presence or successful inference.",
        "execution":"research_only_no_orders_sent",
    }
