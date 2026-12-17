"""Explicitly invoked, optional Chronos-2 forecasting research adapter.

No model is downloaded at application startup. The first request loads the public
Apache-2.0 checkpoint; forecasts are informational and never become trade signals.
"""
from __future__ import annotations

import os
import threading
from typing import Any
from timeframe_catalog import RESEARCH_TIMEFRAMES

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


def run_chronos2_forecast(candles, timeframe: str, prediction_length: int = 3) -> dict[str, Any]:
    if not 1 <= prediction_length <= 12:
        raise ValueError("prediction_length must be between 1 and 12")
    if len(candles) < 64:
        raise ValueError("Chronos-2 research requires at least 64 chronological candles")
    if timeframe not in RESEARCH_TIMEFRAMES:
        raise ValueError("Unsupported timeframe")

    candles = list(candles[-512:])
    timestamps = [int(c.timestamp) for c in candles if c.timestamp is not None]
    if timestamps and (len(timestamps) != len(candles) or any(b <= a for a, b in zip(timestamps, timestamps[1:]))):
        raise ValueError("Candle timestamps must be strictly increasing")

    try:
        import torch
    except ImportError as exc:
        raise RuntimeError("Chronos-2 adapter requires torch in its dedicated runtime") from exc

    context_values = [float(c.close) for c in candles]
    if any(not torch.isfinite(torch.tensor(value)).item() or value <= 0 for value in context_values):
        raise ValueError("Input contains non-finite or non-positive close values")

    pipeline = _get_pipeline()
    try:
        context = torch.tensor(context_values, dtype=torch.float32)
        with torch.inference_mode():
            quantiles, _ = pipeline.predict_quantiles(
                inputs=[context],
                prediction_length=prediction_length,
                quantile_levels=[0.1, 0.5, 0.9],
            )
        # Chronos-2 returns one tensor per input: (variates, horizon, quantiles).
        forecast_values = quantiles[0][0].detach().float().cpu()
    except Exception as exc:
        raise RuntimeError(f"Chronos-2 inference failed: {type(exc).__name__}: {exc}") from exc

    if forecast_values.ndim != 2 or forecast_values.shape[0] != prediction_length or forecast_values.shape[1] != 3:
        raise RuntimeError("Chronos-2 returned an unexpected quantile tensor shape")

    rows = []
    for index in range(prediction_length):
        low, median, high = (float(x) for x in forecast_values[index].tolist())
        if not all(map(lambda x: x == x and abs(x) != float("inf"), (low, median, high))):
            raise RuntimeError("Chronos-2 returned non-finite forecast values")
        if not low <= median <= high:
            raise RuntimeError("Chronos-2 returned inconsistent quantile ordering")
        rows.append({"step": index + 1, "q10": low, "median": median, "q90": high})

    last_close = context_values[-1]
    final_median = rows[-1]["median"]
    delta_pct = (final_median / last_close - 1.0) * 100 if last_close else 0.0
    return {
        "model": MODEL_ID,
        "forecast": rows,
        "last_close": last_close,
        "final_median_change_pct": round(delta_pct, 6),
        "forecast_bias": "up" if delta_pct > 0 else "down" if delta_pct < 0 else "flat",
        "quantiles": [0.1, 0.5, 0.9],
        "execution": "research_only_no_broker_orders",
        "model_weights_license": "Apache-2.0 (verify current model card before redistribution)",
        "warning": "Zero-shot price forecast only; not a calibrated trade probability or entry signal. No live order, stake, or engine decision is changed.",
    }
