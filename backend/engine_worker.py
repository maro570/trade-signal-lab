#!/usr/bin/env python3
"""Inference worker for the one local Exness research engine, chronos_3_mini.

Runs in the engine's dedicated virtualenv and exits after one inference so memory is
released. It never downloads weights and never places an order.
"""
from __future__ import annotations
import json, math, os, resource, sys, time
from pathlib import Path
from types import SimpleNamespace
from timeframe_catalog import RESEARCH_TIMEFRAMES

PREFIX = "TSL_ENGINE_RESULT="
SUPPORTED_ENGINE = "chronos_3_mini"


def emit(value, code=0):
    print(PREFIX + json.dumps(value, separators=(",", ":"), allow_nan=False), flush=True)
    raise SystemExit(code)


def finite(values, expected):
    result = [float(value) for value in list(values)[:expected]]
    if len(result) != expected or any(not math.isfinite(x) or x <= 0 for x in result):
        raise ValueError("forecast_incomplete_non_finite_or_non_positive")
    return result


_TORCH_THREADS_CONFIGURED = False


def _configure_torch_threads(torch) -> None:
    """Pin the thread counts once per process.

    The counts are process-wide, and PyTorch refuses to set interop threads after parallel
    work has begun, so doing it inside run() made the worker single-use. The production path
    spawns a fresh process per inference anyway; setting it once leaves a first call's
    numbers exactly as they were.
    """
    global _TORCH_THREADS_CONFIGURED
    if _TORCH_THREADS_CONFIGURED:
        return
    torch.set_num_threads(1)
    try:
        torch.set_num_interop_threads(1)
    except RuntimeError:
        pass
    _TORCH_THREADS_CONFIGURED = True


def supported_timeframe(timeframe: str) -> bool:
    """Whether this worker will run a frame.

    The research frames are accepted here so a replay can ask for 4h, which is aggregated
    from 1h bars and is not one the broker serves. The product's pipeline still passes only
    TIMEFRAMES frames, so nothing that trades reaches a frame the catalog does not list.
    """
    return str(timeframe) in RESEARCH_TIMEFRAMES


def run(payload):
    engine = str(payload["engine_id"])
    timeframe = str(payload["timeframe"])
    horizon = int(payload.get("prediction_length", 3))
    candles = [SimpleNamespace(**row) for row in payload["candles"]]
    if engine != SUPPORTED_ENGINE:
        raise ValueError("unknown_engine_id")
    if not supported_timeframe(timeframe) or not 1 <= horizon <= 12:
        raise ValueError("unsupported_timeframe_or_prediction_length")
    # 200, matching the runtime and the validator: the shortest history this pipeline will
    # evaluate, not a limit of the model. The broker's EURUSD 5m history is 238 bars here, so a
    # 256 floor is a floor the feed can never meet on that frame.
    if len(candles) < 200:
        raise ValueError("engine_requires_200_candles")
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
    _configure_torch_threads(torch)
    os.environ["TOKENIZERS_PARALLELISM"] = "false"
    close_values = [float(c.close) for c in candles]
    # Chronos-3's own adapter: it feeds the candle's open/high/low/volume as past
    # covariates beside the close.
    from chronos3_research import run_chronos3_forecast
    result = run_chronos3_forecast(candles, timeframe, horizon)
    values = finite([row["median"] for row in result["forecast"]], horizon)
    last = close_values[-1]
    change_pct = (values[-1] / last - 1.0) * 100.0
    if not math.isfinite(change_pct):
        raise ValueError("forecast_return_not_finite")
    return {"engine_id": engine, "forecast_close": values, "last_close": last,
            "return_pct": change_pct, "latency_seconds": round(time.monotonic() - started, 3),
            "peak_rss_mb": int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss) // 1024,
            "device": "cpu", "checkpoint": str(checkpoint), "execution": "research_only"}


if __name__ == "__main__":
    try:
        os.environ.update({"HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1",
                           "HF_HUB_DISABLE_TELEMETRY": "1", "OMP_NUM_THREADS": "1",
                           "MKL_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1",
                           "TOKENIZERS_PARALLELISM": "false"})
        payload = json.load(sys.stdin)
        emit(run(payload))
    except SystemExit:
        raise
    except Exception as exc:
        emit({"error": type(exc).__name__ + ": " + str(exc)[:1200]}, 1)
