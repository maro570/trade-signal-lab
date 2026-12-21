"""Optional IBM Granite TinyTimeMixer (TTM) zero-shot forecasting adapter.

Loads weights only on explicit request. This module is isolated from the signal
engine; forecasts are research outputs and never create or promote trade signals.
"""
from __future__ import annotations

import os
import threading
from typing import Any
from timeframe_catalog import RESEARCH_TIMEFRAMES

MODEL_ID = "ibm-granite/granite-timeseries-ttm-r2"
CONTEXT_LENGTH = 512
MODEL_PREDICTION_LENGTH = 96
_MODEL = None
_MODEL_LOCK = threading.Lock()


def _get_model():
    global _MODEL
    if _MODEL is not None:
        return _MODEL
    with _MODEL_LOCK:
        if _MODEL is not None:
            return _MODEL
        try:
            import torch
            from tsfm_public.toolkit.get_model import get_model
        except ImportError as exc:
            raise RuntimeError(
                "TinyTimeMixer is optional. Install it with: "
                "pip install -r requirements-ml-ttm.txt"
            ) from exc
        model_path = os.getenv("TTM_MODEL_ID", MODEL_ID).strip() or MODEL_ID
        # Select an official pretrained checkpoint; never silently create random weights.
        model = get_model(
            model_path=model_path,
            model_name="ttm",
            context_length=CONTEXT_LENGTH,
            prediction_length=MODEL_PREDICTION_LENGTH,
            freq_prefix_tuning=False,
            prefer_longer_context=True,
            force_return=None,
        )
        if model is None or not hasattr(model, "config"):
            raise RuntimeError("TTM did not return a pretrained forecasting model")
        device = os.getenv("TTM_DEVICE", "cpu").strip() or "cpu"
        if device != "cpu" and not (device.startswith("cuda") and torch.cuda.is_available()):
            raise RuntimeError("TTM_DEVICE requests an unavailable device; use cpu")
        model.to(device)
        model.eval()
        _MODEL = (model, torch, device)
        return _MODEL


def run_ttm_forecast(candles, timeframe: str, prediction_length: int = 3) -> dict[str, Any]:
    if not 1 <= prediction_length <= 12:
        raise ValueError("prediction_length must be between 1 and 12")
    if len(candles) < CONTEXT_LENGTH:
        raise ValueError(f"TTM requires at least {CONTEXT_LENGTH} chronological candles")
    if timeframe not in RESEARCH_TIMEFRAMES:
        raise ValueError("Unsupported timeframe")

    history = [float(c.close) for c in candles[-CONTEXT_LENGTH:]]
    if any(not (value == value and abs(value) != float("inf")) for value in history):
        raise ValueError("TTM input contains non-finite close values")
    mean = sum(history) / len(history)
    variance = sum((value - mean) ** 2 for value in history) / len(history)
    scale = variance ** 0.5
    if scale <= max(abs(mean), 1.0) * 1e-12:
        raise ValueError("TTM requires non-constant price history")

    model, torch, device = _get_model()
    past = torch.tensor([[(value - mean) / scale] for value in history], dtype=torch.float32).unsqueeze(0).to(device)
    mask = torch.ones_like(past, dtype=torch.bool)
    try:
        with torch.inference_mode():
            output = model(past_values=past, past_observed_mask=mask, return_dict=True)
        prediction = output.prediction_outputs if hasattr(output, "prediction_outputs") else output[0]
        values = prediction.detach().float().cpu().numpy().reshape(-1)
    except Exception as exc:
        raise RuntimeError(f"TTM inference failed: {type(exc).__name__}: {exc}") from exc
    if len(values) < prediction_length:
        raise RuntimeError("TTM returned fewer forecast steps than requested")

    last_close = history[-1]
    rows = []
    for index, normalized in enumerate(values[:prediction_length], start=1):
        price = float(normalized) * scale + mean
        if not (price == price and abs(price) != float("inf")):
            raise RuntimeError("TTM returned non-finite forecast values")
        rows.append({"step": index, "forecast_close": round(price, 10)})
    change_pct = (rows[-1]["forecast_close"] / last_close - 1.0) * 100 if last_close else 0.0
    return {
        "model": MODEL_ID,
        "forecast": rows,
        "last_close": last_close,
        "final_median_change_pct": round(change_pct, 6),
        "forecast_bias": "up" if change_pct > 0 else "down" if change_pct < 0 else "flat",
        "context_length": CONTEXT_LENGTH,
        "native_prediction_length": MODEL_PREDICTION_LENGTH,
        "input_scaling": "per-series z-score; inverse-transformed after inference",
        "device": device,
        "execution": "research_only_no_broker_orders",
        "model_weights_license": "Apache-2.0 (IBM Granite TTM r2 model card; verify before redistribution)",
        "warning": "Point forecast only; not a calibrated probability or entry signal. It does not alter the trading engine or execute orders.",
    }
