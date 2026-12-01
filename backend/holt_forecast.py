"""Dependency-free damped Holt trend forecaster for research comparisons.

Parameters are selected by one-step-ahead SSE on the supplied history only.
This is a price forecast, not a trading signal or calibrated probability.
"""
from __future__ import annotations
from timeframe_catalog import TIMEFRAMES
from math import isfinite


def run_holt_forecast(candles, timeframe: str, prediction_length: int = 3) -> dict:
    if timeframe not in TIMEFRAMES:
        raise ValueError("Unsupported timeframe")
    if not 1 <= prediction_length <= 12:
        raise ValueError("prediction_length must be between 1 and 12")
    values = [float(c.close) for c in candles]
    if len(values) < 30:
        raise ValueError("Holt forecasting requires at least 30 candles")
    if not all(isfinite(v) and v > 0 for v in values):
        raise ValueError("Holt forecasting requires finite positive close values")
    values = values[-256:]

    best = None
    for alpha in (0.2, 0.4, 0.6, 0.8):
        for beta in (0.1, 0.3, 0.5):
            for phi in (0.8, 0.9, 1.0):
                level, trend = values[0], values[1] - values[0]
                sse = 0.0
                for actual in values[1:]:
                    predicted = level + phi * trend
                    sse += (actual - predicted) ** 2
                    previous_level = level
                    level = alpha * actual + (1.0 - alpha) * predicted
                    trend = beta * (level - previous_level) + (1.0 - beta) * phi * trend
                if best is None or sse < best[0]:
                    best = (sse, alpha, beta, phi, level, trend)

    _, alpha, beta, phi, level, trend = best
    rows = []
    damped_sum = 0.0
    for step in range(1, prediction_length + 1):
        damped_sum += phi ** step
        forecast = level + trend * damped_sum
        if not isfinite(forecast) or forecast <= 0:
            raise RuntimeError("Holt model produced an invalid price forecast")
        rows.append({"step": step, "forecast_close": round(forecast, 10)})
    last_close = values[-1]
    change_pct = (rows[-1]["forecast_close"] / last_close - 1.0) * 100
    return {
        "model": "damped_holt_trend_grid_search",
        "forecast": rows,
        "last_close": last_close,
        "final_median_change_pct": round(change_pct, 6),
        "forecast_bias": "up" if change_pct > 0 else "down" if change_pct < 0 else "flat",
        "selected_parameters": {"alpha": alpha, "beta": beta, "phi": phi},
        "parameter_selection": "minimum in-sample one-step SSE over fixed small grid; history only",
        "execution": "research_only_no_broker_orders",
        "warning": "Statistical research forecast only; not a calibrated probability or entry signal. No live order or engine decision is changed.",
    }
