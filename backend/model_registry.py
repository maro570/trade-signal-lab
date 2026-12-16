"""Honest capability registry for optional AI/quant research components.

Detection is metadata-only: optional packages are not imported or downloaded.
A catalog entry is never represented as integrated merely because its name is known.
"""
from __future__ import annotations
import importlib.util
from typing import Any

ACTIVE_EIGHT_ENGINES = [
{"id":"chronos_bolt_tiny","name":"Chronos Bolt Tiny","environment":"chronos","checkpoint":"/app/data/models/chronos-bolt-tiny","license":"Apache-2.0","license_source":"https://huggingface.co/amazon/chronos-bolt-tiny"},
{"id":"chronos_2","name":"Chronos-2","environment":"chronos","checkpoint":"/app/data/models/chronos-2","license":"Apache-2.0","license_source":"https://huggingface.co/amazon/chronos-2"},
{"id":"granite_ttm_r2","name":"Granite TTM R2","environment":"granite","checkpoint":"/app/data/models/granite-ttm-r2","license":"Apache-2.0","license_source":"https://huggingface.co/ibm-granite/granite-timeseries-ttm-r2"},
{"id":"kronos_mini","name":"Kronos Mini","environment":"kronos","checkpoint":"/app/data/models/kronos-mini","license":"MIT","license_source":"https://huggingface.co/NeoQuasar/Kronos-mini"},
{"id":"toto_2_22m","name":"Toto 2.0 22M","environment":"toto","checkpoint":"/app/data/models/toto-2.0-22m","license":"Apache-2.0","license_source":"https://huggingface.co/Datadog/Toto-2.0-22m"},
{"id":"toto_2_4m","name":"Toto 2.0 4M","environment":"toto","checkpoint":"/app/data/models/toto-2.0-4m","license":"Apache-2.0","license_source":"https://huggingface.co/Datadog/Toto-2.0-4m"},
{"id":"tirex","name":"TiRex","environment":"tirex","checkpoint":"/app/data/models/tirex","license":"NXAI Community License","license_source":"https://huggingface.co/NX-AI/TiRex","license_notice":"Commercial use by large enterprises has additional terms; review the license before redistribution or deployment."},
{"id":"flowstate_r1","name":"IBM Granite FlowState r1","environment":"granite","checkpoint":"/app/data/models/granite-timeseries-flowstate-v1","license":"Apache-2.0","license_source":"https://huggingface.co/ibm-granite/granite-timeseries-flowstate-r1"},
]
# sundial_base_128m was excluded from the approved set on 2026-12-16: it cannot
# produce a valid forecast from real candles at any memory headroom inside the
# 1.5 GiB container, so it is not listed as an active engine.

OPTIONAL_COMPONENTS = [
    {"id":"regime_aware_strategy_engine","name":"Six-family regime-aware strategy signal engine",
     "category":"strategy_engine","status":"integrated_builtin","packages":[],
     "endpoint":"POST /research/strategy-ensemble",
     "notes":"EMA directional-efficiency trend (not ADX), Donchian/ATR breakout, Bollinger/RSI mean reversion, MACD/ROC momentum, volatility expansion, and OHLC-only swing-level sweep reversal (not order-book liquidity). Research-only; cannot execute or promote live signals."},

    {"id":"chronos2","name":"Chronos-2","category":"time_series_foundation_model","status":"adapter_integrated_weights_unverified","packages":["chronos"],"endpoint":"POST /research/chronos2-forecast","license":"Apache-2.0 model card; verify before redistribution","notes":"Adapter, endpoint and offline runtime preflight are integrated; real checkpoint inference remains unverified; weights load only on explicit request; CPU default; research-only."},
    {"id":"timesfm","name":"Google TimesFM 2.5","category":"time_series_foundation_model","status":"adapter_integrated_weights_unverified","packages":["timesfm"],"endpoint":"POST /research/foundation-forecast","license":"TimesFM 2.5 weights Apache-2.0; TimesFM 3.0 weights are non-commercial","notes":"Lazy-loaded explicit-request adapter for the 2.5 checkpoint; never silently selects 3.0."},
    {"id":"granite_patchtst_fm_r2","name":"IBM Granite TimeSeries PatchTST-FM-r2","category":"time_series_foundation_model","status":"research_catalog_only","packages":["tsfm_public"],"license":"Dual-licensed Apache-2.0 or OpenMDW-1.0 per official model card","notes":"Not integrated. Approximately 385M parameters, context up to 8192 and 99-quantile head. IBM model selector estimates 1.43GB F32 weights and about 2GB VRAM for its stated inference configuration; actual CPU/RAM/speed must be measured before considering free-tier deployment."},
    {"id":"moirai","name":"Salesforce Moirai 2.0-R-small","category":"time_series_foundation_model","status":"adapter_integrated_weights_unverified","packages":["uni2ts"],"endpoint":"POST /research/foundation-forecast","license":"Research-only model release; review model card/AUP","notes":"Lazy-loaded adapter; restricted to research evaluation only and excluded from the active execution ensemble."},
    {"id":"kronos","name":"Kronos-small financial K-line model","category":"time_series_foundation_model","status":"adapter_integrated_weights_unverified","packages":["model"],"endpoint":"POST /research/foundation-forecast","license":"MIT","notes":"OHLCV-specific lazy-loaded adapter; requires official Kronos source repository and tokenizer/model checkpoints."},
    {"id":"tirex","name":"NX-AI TiRex","category":"time_series_foundation_model","status":"adapter_integrated_weights_unverified","packages":["tirex"],"endpoint":"POST /research/foundation-forecast","license":"NX-AI Community License","notes":"Lazy-loaded local checkpoint adapter; Linux/macOS support and community license restrictions apply."},
    {"id":"sundial","name":"THUML Sundial Base 128M","category":"time_series_foundation_model","status":"excluded_from_active_ensemble","packages":["transformers"],"endpoint":"POST /research/foundation-forecast","license":"Apache-2.0","notes":"Excluded from the approved ensemble on 2026-12-16: a standalone run on real Exness candles returned a non-finite forecast in 16 s and its 1626 MB peak does not fit the 1.5 GiB container. Adapter remains reachable for research only."},
    {"id":"toto","name":"Datadog Toto 2.0-22M","category":"time_series_foundation_model","status":"adapter_integrated_weights_unverified","packages":["toto2"],"endpoint":"POST /research/foundation-forecast","license":"Apache-2.0","notes":"Lazy-loaded smallest Toto 2.0 checkpoint; requires Python 3.12+ and PyTorch 2.5+ per upstream documentation."},
    {"id":"moment","name":"MOMENT","category":"time_series_foundation_model","status":"research_catalog_only","packages":["momentfm"],"notes":"Not loaded; evaluate forecasting/anomaly tasks separately."},
    {"id":"granite_ttm","name":"IBM Granite TinyTimeMixer (TTM)","category":"time_series_foundation_model","status":"adapter_integrated_weights_unverified","packages":["tsfm_public"],"endpoint":"POST /research/ttm-forecast","license":"Apache-2.0 model card for granite-timeseries-ttm-r2; verify before redistribution","notes":"Lazy-loaded optional pretrained checkpoint with offline runtime preflight; 512-point context, CPU default, explicit z-score scaling; forecast-only research; no broker orders; real checkpoint inference remains unverified."},
    {"id":"finbert","name":"FinBERT","category":"financial_nlp","status":"research_catalog_only","packages":["transformers"],"license":"ProsusAI/finbert weights: CC BY-NC-SA 4.0 per current Hugging Face model card","notes":"Not loaded. Weights are non-commercial/share-alike; repository code license does not automatically cover weights. Requires lawful timestamped news/text source and explicit use-case license review."},
    {"id":"qwen_gemma","name":"Qwen / Gemma small models","category":"language_model","status":"research_catalog_only","packages":["transformers"],"notes":"Not bundled; exact weights, license and hosting costs must be checked."},
    {"id":"mlflow","name":"MLflow","category":"experiment_tracking","status":"research_catalog_only","packages":["mlflow"],"notes":"Not installed; optional research tracking only."},
    {"id":"qlib","name":"Qlib","category":"quant_research","status":"research_catalog_only","packages":["qlib"],"notes":"Not integrated; evaluate dependencies and license before adoption."},
    {"id":"finrl","name":"FinRL","category":"reinforcement_learning","status":"research_catalog_only","packages":["finrl"],"notes":"Not integrated; no live execution or broker credentials."},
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
            "engines":[{**item,"status":"real_candle_blitz_inference_passed_live_market_validation_pending",
                        "execution_enabled":False} for item in ACTIVE_EIGHT_ENGINES],
            "inference_pipeline_integrated":True,
            "inference_endpoint":"POST /research/eight-engine-ensemble",
            "process_isolation":"one dedicated virtualenv subprocess per engine; sequential CPU inference",
            "synthetic_blitz_inference_passed":True,
            "ready_for_live_execution":False,
            "blocking_reason":"Eight-engine inference runs on Blitz; Exness live-market evaluation, chronological out-of-sample calibration, transaction-cost validation, complete broker lifecycle/reconciliation, and sustained server stability remain unverified.",
            "policy":"The pipeline can run research forecasts and build non-executable candidates only. It never enables live trading or sends broker requests; all eight approved forecasts must succeed before a consensus summary is emitted.",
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
