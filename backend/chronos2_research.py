"""Explicitly invoked, optional Chronos-2 forecasting research adapter.

No model is downloaded at application startup. The first request loads the public
Apache-2.0 checkpoint; forecasts are informational and never become trade signals.
"""
from __future__ import annotations

import os
import threading
from typing import Any

_PIPELINE = None
_PIPELINE_LOCK = threading.Lock()
MODEL_ID = "amazon/chronos-2"


def _get_pipeline():
    global _PIPELINE
    if _PIPELINE is not None:
        return _PIPELINE
    with _PIPELINE_LOCK:
        if _PIPELINE is not None:
            return _PIPELINE
        try:
            from chronos import Chronos2Pipeline
        except ImportError as exc:
            raise RuntimeError(
                "Chronos-2 is optional. Install it with: "
                "pip install -r requirements-ml-chronos2.txt"
            ) from exc
        # CPU is the safe default for free/local deployments. Set CHRONOS2_DEVICE=cuda
        # only on a host with a compatible CUDA runtime and sufficient VRAM.
        device = os.getenv("CHRONOS2_DEVICE", "cpu").strip() or "cpu"
        checkpoint = os.getenv("TSL_ENGINE_CHECKPOINT", "").strip()
        source = checkpoint or MODEL_ID
        if checkpoint and not os.path.isdir(checkpoint):
            raise RuntimeError("Configured local Chronos-2 checkpoint directory is missing")
        _PIPELINE = Chronos2Pipeline.from_pretrained(
            source, device_map=device, local_files_only=bool(checkpoint))
        return _PIPELINE


def _quantile_column(columns, quantile: str):
    candidates = (quantile, f"target/{quantile}", f"target_{quantile}", f"{quantile}_target")
    for candidate in candidates:
        if candidate in columns:
            return candidate
    for column in columns:
        label = str(column).strip()
        if label == quantile or label.endswith("/" + quantile) or label.endswith("_" + quantile):
            return column
    return None


def run_chronos2_forecast(candles, timeframe: str, prediction_length: int = 3) -> dict[str, Any]:
    if not 1 <= prediction_length <= 12:
        raise ValueError("prediction_length must be between 1 and 12")
    if len(candles) < 64:
        raise ValueError("Chronos-2 research requires at least 64 chronological candles")
    if timeframe not in {"1m", "5m", "15m", "1h"}:
        raise ValueError("Unsupported timeframe")

    try:
        import pandas as pd
    except ImportError as exc:
        raise RuntimeError("Chronos-2 adapter requires pandas; install optional requirements") from exc

    step_seconds = {"1m": 60, "5m": 300, "15m": 900, "1h": 3600}[timeframe]
    # Bound request cost and keep a compact recent context for local/free hosts.
    candles = list(candles[-512:])
    if candles[-1].timestamp is not None:
        timestamps = [int(c.timestamp) for c in candles]
        if any(b <= a for a, b in zip(timestamps, timestamps[1:])):
            raise ValueError("Candle timestamps must be strictly increasing")
        index = pd.to_datetime(timestamps, unit="s", utc=True)
    else:
        index = pd.date_range("2000-01-01", periods=len(candles), freq=f"{step_seconds}s", tz="UTC")

    context = pd.DataFrame({
        "id": ["requested_series"] * len(candles),
        "timestamp": index,
        "target": [float(c.close) for c in candles],
    })
    pipeline = _get_pipeline()
    try:
        forecast = pipeline.predict_df(
            context,
            prediction_length=prediction_length,
            quantile_levels=[0.1, 0.5, 0.9],
            id_column="id",
            timestamp_column="timestamp",
            target="target",
        )
    except Exception as exc:
        raise RuntimeError(f"Chronos-2 inference failed: {type(exc).__name__}: {exc}") from exc

    if forecast is None or len(forecast) < prediction_length:
        raise RuntimeError("Chronos-2 returned an incomplete forecast")
    columns = list(forecast.columns)
    q10, q50, q90 = (_quantile_column(columns, q) for q in ("0.1", "0.5", "0.9"))
    if not all((q10, q50, q90)):
        raise RuntimeError(f"Unrecognized Chronos-2 quantile columns: {columns}")

    rows = []
    for _, row in forecast.tail(prediction_length).iterrows():
        low, median, high = float(row[q10]), float(row[q50]), float(row[q90])
        if not all(map(lambda x: pd.notna(x) and abs(x) != float("inf"), (low, median, high))):
            raise RuntimeError("Chronos-2 returned non-finite forecast values")
        if not low <= median <= high:
            raise RuntimeError("Chronos-2 returned inconsistent quantile ordering")
        rows.append({"step": len(rows) + 1, "q10": low, "median": median, "q90": high})

    last_close = float(candles[-1].close)
    final_median = rows[-1]["median"]
    delta_pct = (final_median / last_close - 1.0) * 100 if last_close else 0.0
    return {
        "model": MODEL_ID,
        "forecast": rows,
        "last_close": last_close,
        "final_median_change_pct": round(delta_pct, 6),
        "forecast_bias": "up" if delta_pct > 0 else "down" if delta_pct < 0 else "flat",
        "quantiles": [0.1, 0.5, 0.9],
        "execution": "paper_only",
        "model_weights_license": "Apache-2.0 (verify current model card before redistribution)",
        "warning": "Zero-shot price forecast only; not a calibrated trade probability or entry signal. No live order, stake, or engine decision is changed.",
    }
