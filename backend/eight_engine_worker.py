#!/usr/bin/env python3
"""Single-model worker for the eight approved local Exness research engines.

Runs in the model's dedicated virtualenv and exits after one inference so memory is
released before the next engine starts. It never downloads weights or places orders.
"""
from __future__ import annotations
import json, math, os, sys, time
from pathlib import Path
from types import SimpleNamespace

PREFIX = "TSL_ENGINE_RESULT="

def emit(value, code=0):
    print(PREFIX + json.dumps(value, separators=(",", ":"), allow_nan=False), flush=True)
    raise SystemExit(code)

def finite(values, expected):
    result = [float(value) for value in list(values)[:expected]]
    if len(result) != expected or any(not math.isfinite(x) or x <= 0 for x in result):
        raise ValueError("forecast_incomplete_non_finite_or_non_positive")
    return result

def quantile_column(columns, q):
    for name in (q, "target/" + q, "target_" + q, q + "_target"):
        if name in columns:
            return name
    for name in columns:
        value = str(name).strip()
        if value == q or value.endswith("/" + q) or value.endswith("_" + q):
            return name
    raise RuntimeError("forecast_quantile_column_missing_" + q)

def run(payload):
    engine = str(payload["engine_id"])
    timeframe = str(payload["timeframe"])
    horizon = int(payload.get("prediction_length", 3))
    candles = [SimpleNamespace(**row) for row in payload["candles"]]
    if timeframe not in {"1m", "5m", "15m", "1h"} or not 1 <= horizon <= 12:
        raise ValueError("unsupported_timeframe_or_prediction_length")
    if len(candles) < 512:
        raise ValueError("eight_engine_requires_512_candles")
    timestamps = [int(c.timestamp) for c in candles]
    if any(b <= a for a, b in zip(timestamps, timestamps[1:])):
        raise ValueError("candle_timestamps_not_strictly_increasing")
    for candle in candles:
        values = [float(candle.open), float(candle.high), float(candle.low), float(candle.close)]
        if any(not math.isfinite(x) or x <= 0 for x in values):
            raise ValueError("invalid_ohlc_values")
        if float(candle.high) < max(float(candle.open), float(candle.close), float(candle.low)):
            raise ValueError("invalid_candle_high")
        if float(candle.low) > min(float(candle.open), float(candle.close), float(candle.high)):
            raise ValueError("invalid_candle_low")
    checkpoint = Path(os.environ["TSL_ENGINE_CHECKPOINT"])
    if not checkpoint.is_dir():
        raise FileNotFoundError("local_checkpoint_directory_missing")
    started = time.monotonic()
    import torch
    torch.set_num_threads(1)
    torch.set_num_interop_threads(1)
    os.environ["TOKENIZERS_PARALLELISM"] = "false"
    close_values = [float(c.close) for c in candles]
    if engine == "chronos_bolt_tiny":
        import pandas as pd
        from chronos import BaseChronosPipeline
        pipeline = BaseChronosPipeline.from_pretrained(str(checkpoint), device_map="cpu", local_files_only=True)
        step = {"1m":60,"5m":300,"15m":900,"1h":3600}[timeframe]
        frame = pd.DataFrame({"item_id":["exness"]*len(candles),
            "timestamp":pd.to_datetime(timestamps, unit="s", utc=True), "target":close_values})
        forecast = pipeline.predict_df(frame, prediction_length=horizon,
            quantile_levels=[0.1,0.5,0.9], id_column="item_id",
            timestamp_column="timestamp", target="target")
        q50 = quantile_column(list(forecast.columns), "0.5")
        values = finite(forecast.tail(horizon)[q50].tolist(), horizon)
    elif engine == "chronos_2":
        from chronos2_research import run_chronos2_forecast
        result = run_chronos2_forecast(candles, timeframe, horizon)
        values = finite([row["median"] for row in result["forecast"]], horizon)
    elif engine == "granite_ttm_r2":
        from ttm_research import run_ttm_forecast
        result = run_ttm_forecast(candles, timeframe, horizon)
        values = finite([row["forecast_close"] for row in result["forecast"]], horizon)
    elif engine in {"kronos_mini", "toto_2_22m", "toto_2_4m", "tirex", "sundial_base_128m"}:
        from foundation_models_research import run_foundation_forecast
        model_key = "kronos" if engine == "kronos_mini" else (
            "tirex" if engine == "tirex" else "sundial" if engine == "sundial_base_128m" else "toto")
        result = run_foundation_forecast(model_key, candles, timeframe, horizon)
        values = finite([row["forecast_close"] for row in result["forecast"]], horizon)
    else:
        raise ValueError("unknown_engine_id")
    last = close_values[-1]
    change_pct = (values[-1] / last - 1.0) * 100.0
    if not math.isfinite(change_pct):
        raise ValueError("forecast_return_not_finite")
    return {"engine_id":engine,"forecast_close":values,"last_close":last,
        "return_pct":change_pct,"latency_seconds":round(time.monotonic()-started,3),
        "device":"cpu","checkpoint":str(checkpoint),"execution":"research_only"}

if __name__ == "__main__":
    try:
        os.environ.update({"HF_HUB_OFFLINE":"1","TRANSFORMERS_OFFLINE":"1",
            "HF_HUB_DISABLE_TELEMETRY":"1","OMP_NUM_THREADS":"1",
            "MKL_NUM_THREADS":"1","OPENBLAS_NUM_THREADS":"1",
            "TOKENIZERS_PARALLELISM":"false"})
        payload = json.load(sys.stdin)
        emit(run(payload))
    except SystemExit:
        raise
    except Exception as exc:
        emit({"error":type(exc).__name__ + ": " + str(exc)[:1200]}, 1)
