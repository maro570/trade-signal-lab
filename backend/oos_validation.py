"""Chronological out-of-sample forecast validation with paired comparisons.

The initial chronological segment is the development/training history. Every
forecast in the untouched later segment uses only candles strictly before its
origin; the target candle is read only after the forecast has been produced.
No model is fitted or selected on the holdout segment.
"""
from __future__ import annotations
from math import isfinite
from typing import Any

SUPPORTED_TIMEFRAMES = {"1m", "5m", "15m", "1h"}


def _summary(rows: list[tuple[float, float, float]]) -> dict[str, Any]:
    if not rows:
        return {"samples": 0, "mae": None, "smape_pct": None,
                "directional_accuracy_pct": None, "mean_signed_error": None,
                "prediction_bias": "unavailable", "predicted_direction_counts": {},
                "actual_direction_counts": {}}
    errors = [abs(p - a) for p, a, _ in rows]
    smape = [200 * abs(p-a) / (abs(p)+abs(a)) for p, a, _ in rows if abs(p)+abs(a) > 1e-15]
    signed = [p-a for p, a, _ in rows]
    pred_dirs = ["up" if p > origin else "down" if p < origin else "flat" for p, _, origin in rows]
    actual_dirs = ["up" if a > origin else "down" if a < origin else "flat" for _, a, origin in rows]
    accuracy = sum(p == a for p, a in zip(pred_dirs, actual_dirs)) / len(rows) * 100
    mean_error = sum(signed) / len(signed)
    scale = sum(abs(a) for _, a, _ in rows) / len(rows)
    bias_ratio = mean_error / scale if scale else 0.0
    bias = "overpredicting" if bias_ratio > 0.001 else "underpredicting" if bias_ratio < -0.001 else "approximately_unbiased"
    return {
        "samples": len(rows), "mae": round(sum(errors)/len(errors), 10),
        "smape_pct": round(sum(smape)/len(smape), 6) if smape else 0.0,
        "directional_accuracy_pct": round(accuracy, 4),
        "mean_signed_error": round(mean_error, 10), "prediction_bias": bias,
        "predicted_direction_counts": {d: pred_dirs.count(d) for d in ("up", "down", "flat")},
        "actual_direction_counts": {d: actual_dirs.count(d) for d in ("up", "down", "flat")},
    }


def run_oos_validation(candles, timeframe: str, horizon: int = 1,
                       train_fraction: float = 0.70, max_origins: int = 20) -> dict[str, Any]:
    if timeframe not in SUPPORTED_TIMEFRAMES:
        raise ValueError("Unsupported timeframe")
    if not 1 <= horizon <= 12:
        raise ValueError("horizon must be between 1 and 12")
    if not 0.60 <= train_fraction <= 0.85:
        raise ValueError("train_fraction must be between 0.60 and 0.85")
    if not 3 <= max_origins <= 30:
        raise ValueError("max_origins must be between 3 and 30")
    closes = [float(c.close) for c in candles]
    if len(closes) < 60 + horizon or any(not isfinite(x) or x <= 0 for x in closes):
        raise ValueError(f"At least {60+horizon} finite positive closing prices are required")
    split = max(40, int(len(closes) * train_fraction))
    final_origin = len(closes) - horizon
    available = final_origin - split + 1
    if available < 3:
        raise ValueError("Holdout segment must contain at least 3 forecast origins")
    step = max(1, (available - 1) // (max_origins - 1))
    origins = list(range(split, final_origin + 1, step))[:max_origins]
    if len(origins) < 3:
        origins = sorted(set([split, split + (available-1)//2, final_origin]))

    rows: dict[str, list[tuple[float, float, float]]] = {
        "last_value": [], "recent_drift": [], "damped_holt": []}
    failures: dict[str, str] = {}
    evaluated_origins: dict[str, list[int]] = {name: [] for name in rows}
    for origin_idx in origins:
        history = candles[:origin_idx]
        origin_close = closes[origin_idx - 1]
        # Access target only after the forecast inputs/history have been frozen.
        target_idx = origin_idx + horizon - 1
        actual = closes[target_idx]
        rows["last_value"].append((origin_close, actual, origin_close))
        evaluated_origins["last_value"].append(origin_idx)
        delta = origin_close - closes[origin_idx - 2]
        rows["recent_drift"].append((origin_close + delta*horizon, actual, origin_close))
        evaluated_origins["recent_drift"].append(origin_idx)
        try:
            from holt_forecast import run_holt_forecast
            result = run_holt_forecast(history, timeframe, horizon)
            forecast = float(result["forecast"][-1]["forecast_close"])
            if not isfinite(forecast) or forecast <= 0:
                raise ValueError("invalid forecast")
            rows["damped_holt"].append((forecast, actual, origin_close))
            evaluated_origins["damped_holt"].append(origin_idx)
        except Exception as exc:
            failures.setdefault("damped_holt", f"{type(exc).__name__}: {exc}")

    metrics = {name: _summary(values) for name, values in rows.items()}
    common_origins = set(origins)
    for model_origins in evaluated_origins.values():
        common_origins.intersection_update(model_origins)
    paired = {"models": list(metrics), "common_origin_count": len(common_origins),
              "common_origin_indices": sorted(common_origins),
              "policy": "Every model receives the same chronological origin schedule; paired count includes only origins with valid forecasts from every listed model."}
    ranked = sorted((name for name, report in metrics.items() if report["samples"] >= 3),
                    key=lambda name: (metrics[name]["smape_pct"], -metrics[name]["directional_accuracy_pct"], name))
    return {
        "timeframe": timeframe, "horizon_candles": horizon,
        "split": {"method": "chronological", "train_fraction": train_fraction,
                  "development_candles": split, "holdout_candles": len(closes)-split,
                  "first_holdout_origin_index": split},
        "holdout_origin_indices": origins, "holdout_origin_count": len(origins),
        "metrics": metrics, "smape_ranking_minimum_3_samples": ranked,
        "paired_comparison": paired, "optional_model_failures": failures,
        "leakage_controls": [
            "No random shuffle; holdout is strictly later than development segment",
            "Each forecast uses candles strictly before its origin",
            "Target close is accessed only for scoring after forecast generation",
            "No holdout-based hyperparameter tuning or model promotion"],
        "execution": "paper_only",
        "warning": "Out-of-sample historical validation is not proof of future profitability. Small samples, regime shifts, OTC pricing differences and data quality can materially change results. No signal or order is generated."
    }
