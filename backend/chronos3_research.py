"""Explicitly invoked, optional Chronos-3 forecasting research adapter.

Chronos-3 is Amazon's current chronos-forecasting checkpoint family (Apache-2.0).
This adapter loads the small `amazon/chronos-3-mini` member from a local directory
only: the engine worker runs with the Hub switched off, and a run that silently
downloaded weights would be a different engine than the one that was measured.

Chronos-3 differs from Chronos-Bolt and Chronos-2 in two ways this adapter uses:
its context window is 32,768 steps (512 bars is comfortably inside it) and it
accepts past covariates, so the candle's own open/high/low/volume are fed beside
the close instead of the close alone. Forecasts are informational and never
become trade signals.
"""
from __future__ import annotations

import os
import threading
from typing import Any

from timeframe_catalog import RESEARCH_TIMEFRAMES

_PIPELINE = None
_PIPELINE_LOCK = threading.Lock()
MODEL_ID = "amazon/chronos-3-mini"
QUANTILES = (0.1, 0.5, 0.9)
#: The past covariates this adapter hands the model beside the target close. They
#: are the candle fields the worker already validates, so a candle that reaches
#: this function always carries all four.
PAST_COVARIATES = ("open", "high", "low", "volume")


def _get_pipeline():
    global _PIPELINE
    if _PIPELINE is not None:
        return _PIPELINE
    with _PIPELINE_LOCK:
        if _PIPELINE is not None:
            return _PIPELINE
        try:
            from chronos import Chronos3Pipeline
        except ImportError as exc:
            raise RuntimeError(
                "Chronos-3 is optional. Install it with: "
                "pip install -r requirements-ml-chronos3.txt"
            ) from exc
        checkpoint = os.getenv("TSL_ENGINE_CHECKPOINT", "").strip()
        if not checkpoint:
            raise RuntimeError(
                "Chronos-3 runs offline from a local checkpoint; TSL_ENGINE_CHECKPOINT is unset")
        if not os.path.isdir(checkpoint):
            raise RuntimeError("Configured local Chronos-3 checkpoint directory is missing")
        # float32 on CPU is the pipeline's own default; asking for the checkpoint's
        # float16 would be slower here and would change the measured peak.
        _PIPELINE = Chronos3Pipeline.from_pretrained(
            checkpoint, device_map="cpu", local_files_only=True)
        return _PIPELINE


def run_chronos3_forecast(candles, timeframe: str, prediction_length: int = 3) -> dict[str, Any]:
    if not 1 <= prediction_length <= 12:
        raise ValueError("prediction_length must be between 1 and 12")
    if len(candles) < 64:
        raise ValueError("Chronos-3 research requires at least 64 chronological candles")
    if timeframe not in RESEARCH_TIMEFRAMES:
        raise ValueError("Unsupported timeframe")

    candles = list(candles[-512:])
    timestamps = [int(c.timestamp) for c in candles if c.timestamp is not None]
    if timestamps and (len(timestamps) != len(candles)
                       or any(b <= a for a, b in zip(timestamps, timestamps[1:]))):
        raise ValueError("Candle timestamps must be strictly increasing")

    try:
        import torch
    except ImportError as exc:
        raise RuntimeError("Chronos-3 adapter requires torch in its dedicated runtime") from exc

    close_values = [float(c.close) for c in candles]
    if any(not torch.isfinite(torch.tensor(value)).item() or value <= 0 for value in close_values):
        raise ValueError("Input contains non-finite or non-positive close values")

    covariates = {}
    for name in PAST_COVARIATES:
        values = [float(getattr(c, name)) for c in candles]
        if any(not torch.isfinite(torch.tensor(value)).item() or value < 0 for value in values):
            raise ValueError("Input contains a non-finite or negative " + name)
        covariates[name] = torch.tensor(values, dtype=torch.float32)

    pipeline = _get_pipeline()
    try:
        target = torch.tensor(close_values, dtype=torch.float32)
        with torch.inference_mode():
            quantiles, _ = pipeline.predict_quantiles(
                inputs=[{"target": target, "past_covariates": covariates}],
                prediction_length=prediction_length,
                quantile_levels=list(QUANTILES),
            )
        # Chronos-3 returns one tensor per input: (variates, horizon, quantiles).
        forecast_values = quantiles[0][0].detach().float().cpu()
    except Exception as exc:
        raise RuntimeError(f"Chronos-3 inference failed: {type(exc).__name__}: {exc}") from exc

    if (forecast_values.ndim != 2 or forecast_values.shape[0] != prediction_length
            or forecast_values.shape[1] != len(QUANTILES)):
        raise RuntimeError("Chronos-3 returned an unexpected quantile tensor shape")

    rows = []
    for index in range(prediction_length):
        low, median, high = (float(x) for x in forecast_values[index].tolist())
        if not all(map(lambda x: x == x and abs(x) != float("inf"), (low, median, high))):
            raise RuntimeError("Chronos-3 returned non-finite forecast values")
        if not low <= median <= high:
            raise RuntimeError("Chronos-3 returned inconsistent quantile ordering")
        rows.append({"step": index + 1, "q10": low, "median": median, "q90": high})

    last_close = close_values[-1]
    final_median = rows[-1]["median"]
    delta_pct = (final_median / last_close - 1.0) * 100 if last_close else 0.0
    return {
        "model": MODEL_ID,
        "forecast": rows,
        "last_close": last_close,
        "final_median_change_pct": round(delta_pct, 6),
        "forecast_bias": "up" if delta_pct > 0 else "down" if delta_pct < 0 else "flat",
        "quantiles": list(QUANTILES),
        "past_covariates": list(PAST_COVARIATES),
        "context_bars": len(candles),
        "execution": "research_only_no_broker_orders",
        "model_weights_license": "Apache-2.0 (verify current model card before redistribution)",
        "warning": "Zero-shot price forecast only; not a calibrated trade probability or entry signal. No live order, stake, or engine decision is changed.",
    }
