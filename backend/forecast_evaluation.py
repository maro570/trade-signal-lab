"""Rolling-origin, leakage-safe evaluation for price-forecast adapters.

Only forecasts made from candles strictly before the target are scored. Optional
foundation models are opt-in because their first run may download large weights.
"""
from __future__ import annotations
from math import isfinite
from typing import Any


def _metrics(pairs: list[tuple[float, float]]) -> dict[str, Any]:
    if not pairs:
        return {"samples": 0, "mae": None, "smape_pct": None, "directional_accuracy_pct": None}
    errors = [abs(pred - actual) for pred, actual in pairs]
    smape = [200.0 * abs(pred - actual) / (abs(pred) + abs(actual))
             for pred, actual in pairs if abs(pred) + abs(actual) > 1e-15]
    return {
        "samples": len(pairs),
        "mae": round(sum(errors) / len(errors), 10),
        "smape_pct": round(sum(smape) / len(smape), 6) if smape else 0.0,
    }


def _score(rows: list[tuple[float, float, float]]) -> dict[str, Any]:
    """rows are (prediction, actual, origin_close)."""
    if not rows:
        return {"samples": 0, "mae": None, "smape_pct": None, "directional_accuracy_pct": None}
    base = _metrics([(p, a) for p, a, _ in rows])
    directional = [((p >= origin) == (a >= origin)) for p, a, origin in rows]
    base["directional_accuracy_pct"] = round(100 * sum(directional) / len(directional), 4)
    return base


def run_forecast_evaluation(candles, timeframe: str, horizon: int = 1,
                            max_origins: int = 8, include_foundation_models: bool = False) -> dict[str, Any]:
    if timeframe not in {"1m", "5m", "15m", "1h"}:
        raise ValueError("Unsupported timeframe")
    if not 1 <= horizon <= 12:
        raise ValueError("horizon must be between 1 and 12")
    if not 3 <= max_origins <= 20:
        raise ValueError("max_origins must be between 3 and 20")
    minimum_context = 512 if include_foundation_models else 40
    if len(candles) < minimum_context + horizon + 3:
        raise ValueError(f"At least {minimum_context + horizon + 3} candles are required")
    closes = [float(c.close) for c in candles]
    if not all(isfinite(x) for x in closes):
        raise ValueError("Non-finite close value in evaluation data")

    first_origin = minimum_context
    last_origin = len(closes) - horizon
    available = last_origin - first_origin + 1
    step = max(1, (available - 1) // (max_origins - 1))
    origins = list(range(first_origin, last_origin + 1, step))[-max_origins:]
    predictions: dict[str, list[tuple[float, float, float]]] = {
        "last_value": [], "recent_drift": [], "median_return_drift": [],
        "damped_trend": [], "ema_momentum": [], "damped_holt": []}
    failures: dict[str, str] = {}
    runners = []
    if include_foundation_models:
        runners = [("ttm", "ttm_research", "run_ttm_forecast"),
                   ("chronos2", "chronos2_research", "run_chronos2_forecast")]
        for name, _, _ in runners:
            predictions[name] = []

    for origin_idx in origins:
        history = candles[:origin_idx]
        base = closes[origin_idx - 1]
        actual = closes[origin_idx + horizon - 1]
        predictions["last_value"].append((base, actual, base))
        one_step_change = base - closes[origin_idx - 2]
        drift = base + one_step_change * horizon
        predictions["recent_drift"].append((drift, actual, base))

        try:
            from holt_forecast import run_holt_forecast
            holt = run_holt_forecast(history, timeframe, horizon)
            holt_value = float(holt["forecast"][-1]["forecast_close"])
            predictions["damped_holt"].append((holt_value, actual, base))
        except Exception as exc:
            failures.setdefault("damped_holt", f"{type(exc).__name__}: {exc}")

        # Robust, dependency-free comparators. All parameters use history only.
        recent = closes[max(0, origin_idx - 9):origin_idx]
        returns = [b / a - 1.0 for a, b in zip(recent, recent[1:]) if a != 0]
        if returns:
            ordered = sorted(returns)
            mid = len(ordered) // 2
            median_return = ordered[mid] if len(ordered) % 2 else (ordered[mid - 1] + ordered[mid]) / 2
            median_forecast = base * ((1.0 + median_return) ** horizon)
        else:
            median_forecast = base
        predictions["median_return_drift"].append((median_forecast, actual, base))

        # Damped linear trend: recent one-candle changes decay geometrically.
        damp = 0.65
        damped_delta = one_step_change * sum(damp ** i for i in range(horizon))
        predictions["damped_trend"].append((base + damped_delta, actual, base))

        # EMA of recent absolute price changes, projected with sign of momentum.
        changes = [b - a for a, b in zip(recent, recent[1:])]
        ema = changes[0] if changes else 0.0
        alpha = 2.0 / (min(5, len(changes)) + 1.0)
        for change in changes[1:]:
            ema = alpha * change + (1.0 - alpha) * ema
        ema_forecast = base + ema * sum(damp ** i for i in range(horizon))
        predictions["ema_momentum"].append((ema_forecast, actual, base))
        for name, module_name, function_name in runners:
            if name in failures:
                continue
            try:
                module = __import__(module_name, fromlist=[function_name])
                report = getattr(module, function_name)(history, timeframe, horizon)
                forecast = report.get("forecast") or []
                if not forecast:
                    raise RuntimeError("model returned an empty forecast")
                final = forecast[horizon - 1]
                predicted = final.get("median", final.get("forecast_close"))
                if predicted is None or not isfinite(float(predicted)):
                    raise RuntimeError("model returned an invalid point forecast")
                predictions[name].append((float(predicted), actual, base))
            except Exception as exc:
                failures[name] = f"{type(exc).__name__}: {exc}"

    reports = {name: _score(rows) for name, rows in predictions.items()}
    ranked = sorted((name for name, report in reports.items() if report["samples"]),
                    key=lambda name: reports[name]["mae"])
    return {
        "timeframe": timeframe, "horizon_candles": horizon,
        "evaluation_method": "rolling_origin; each prediction uses candles strictly before its target",
        "baseline_methods": ["last_value", "recent_drift", "median_return_drift", "damped_trend", "ema_momentum", "damped_holt"],
        "origin_count": len(origins), "origin_indices": origins,
        "metrics": reports, "mae_ranking": ranked,
        "optional_model_failures": failures,
        "foundation_models_requested": include_foundation_models,
        "execution": "paper_only",
        "warning": "Historical replay is not proof of future profitability. Results depend on data quality, regime and horizon; no live signal or order is generated.",
    }
