"""Explicit, no-download AI runtime smoke tests for cached local models.

Uses deterministic synthetic OHLC fixtures only. It never fetches packages or
weights, never calls external AI providers, and never affects trade signals.
"""
from __future__ import annotations

import os
import math
from types import SimpleNamespace
from typing import Any

from model_runtime_diagnostics import model_runtime_status


def _synthetic_candles(count: int = 520):
    rows = []
    base_ts = 1_700_000_000
    previous = 100.0
    for i in range(count):
        # Deterministic mixed drift/cycle fixture with no random state.
        close = 100.0 + 0.018 * i + 1.7 * math.sin(i / 8.0) + 0.55 * math.sin(i / 2.7)
        open_price = previous
        high = max(open_price, close) + 0.12 + 0.03 * abs(math.sin(i))
        low = min(open_price, close) - 0.12 - 0.03 * abs(math.cos(i))
        rows.append(SimpleNamespace(timestamp=base_ts + i * 60, open=open_price,
                                    high=high, low=low, close=close, volume=100 + i % 17))
        previous = close
    return rows


def run_ai_runtime_validation() -> dict[str, Any]:
    """Run sklearn and cached foundation-model smoke tests without downloading."""
    candles = _synthetic_candles()
    results: list[dict[str, Any]] = []

    # Real local estimator fit/predict smoke test (not a market-performance test).
    try:
        from ml_research import run_ml_research
        ml = run_ml_research(candles)
        results.append({"id": "scikit_learn_ensemble", "status": "passed",
                        "models_executed": [x["model"] for x in ml["models"] if x.get("model_kind") == "learned"],
                        "holdout_samples": ml["holdout_samples"],
                        "fixture": "deterministic_synthetic_ohlc",
                        "performance_claim": False})
    except Exception as exc:
        results.append({"id": "scikit_learn_ensemble", "status": "failed",
                        "reason": f"{type(exc).__name__}: {str(exc)[:240]}",
                        "fixture": "deterministic_synthetic_ohlc"})

    runtime = model_runtime_status()
    old_hf = os.environ.get("HF_HUB_OFFLINE")
    old_transformers = os.environ.get("TRANSFORMERS_OFFLINE")
    # Prevent even an implicit checkpoint download from model libraries.
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    try:
        for row in runtime["models"]:
            if row["id"] == "chronos2":
                runner = "chronos2_research"
                minimum = 64
            elif row["id"] == "granite_ttm":
                runner = "ttm_research"
                minimum = 512
            elif row["id"] == "kronos":
                runner = "foundation_models_research"
                minimum = 64
            else:
                continue
            if not row["packages_ready"]:
                missing = [name for name, ready in row["packages"].items() if not ready]
                results.append({"id": row["id"], "status": "blocked_missing_packages",
                                "missing_packages": missing, "weights_cache_hint": row["weights_cache_hint"],
                                "inference_executed": False})
                continue
            if not row["weights_cache_hint"]:
                results.append({"id": row["id"], "status": "blocked_weights_not_cached",
                                "missing_packages": [], "weights_cache_hint": False,
                                "inference_executed": False})
                continue
            try:
                if row["id"] == "kronos":
                    module = __import__(runner, fromlist=["run_foundation_forecast"])
                    report = module.run_foundation_forecast(
                        "kronos", candles[-minimum:], "1m", 3
                    )
                else:
                    module = __import__(runner, fromlist=[
                        "run_chronos2_forecast" if row["id"] == "chronos2" else "run_ttm_forecast"
                    ])
                    fn = module.run_chronos2_forecast if row["id"] == "chronos2" else module.run_ttm_forecast
                    report = fn(candles[-max(minimum, 64):], "1m", 3)
                forecasts = report.get("forecast") or []
                if len(forecasts) != 3:
                    raise RuntimeError("Expected exactly three forecast steps")
                results.append({"id": row["id"], "status": "passed", "inference_executed": True,
                                "forecast_steps": len(forecasts), "fixture": "deterministic_synthetic_ohlc",
                                "model_id": report.get("model"), "performance_claim": False})
            except Exception as exc:
                results.append({"id": row["id"], "status": "failed_inference",
                                "inference_executed": True,
                                "reason": f"{type(exc).__name__}: {str(exc)[:300]}"})
    finally:
        if old_hf is None:
            os.environ.pop("HF_HUB_OFFLINE", None)
        else:
            os.environ["HF_HUB_OFFLINE"] = old_hf
        if old_transformers is None:
            os.environ.pop("TRANSFORMERS_OFFLINE", None)
        else:
            os.environ["TRANSFORMERS_OFFLINE"] = old_transformers

    return {
        "validation": "explicit_local_ai_runtime_smoke_test",
        "fixture": "deterministic_synthetic_ohlc_only",
        "network_access": False,
        "package_installation": False,
        "checkpoint_downloads": False,
        "external_provider_calls": False,
        "results": results,
        "counts": {
            "passed": sum(x["status"] == "passed" for x in results),
            "blocked": sum(x["status"].startswith("blocked_") for x in results),
            "failed": sum(x["status"].startswith("failed") for x in results),
        },
        "execution": "paper_only",
        "warning": "Synthetic smoke tests verify code execution only. They do not measure real-market accuracy, profitability, or live provider availability.",
    }
