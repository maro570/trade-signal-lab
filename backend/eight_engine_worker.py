#!/usr/bin/env python3
"""Single-model worker for the eight approved local Exness research engines.

Runs in the model's dedicated virtualenv and exits after one inference so memory is
released before the next engine starts. It never downloads weights or places orders.
"""
from __future__ import annotations
import json, math, os, resource, sys, time
from pathlib import Path
from types import SimpleNamespace
from timeframe_catalog import RESEARCH_TIMEFRAMES, flowstate_scale_factor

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

_TORCH_THREADS_CONFIGURED = False


def _configure_torch_threads(torch) -> None:
    """Pin the thread counts once per process.

    The counts are process-wide, and PyTorch refuses to set interop threads after parallel
    work has begun - so doing it inside run() made the worker single-use: a second call in the
    same process raised "cannot set number of interop threads after parallel work has started".
    That is fine for the production path, which spawns a fresh process per inference, and it is
    what blocks keeping an engine resident. Setting it once, before any compute, leaves the
    numbers a first call produces exactly as they were.
    """
    global _TORCH_THREADS_CONFIGURED
    if _TORCH_THREADS_CONFIGURED:
        return
    torch.set_num_threads(1)
    try:
        torch.set_num_interop_threads(1)
    except RuntimeError:
        # Parallel work has already started in this process, so the count is fixed and is
        # already the one we wanted. Nothing to change, and nothing to fail on.
        pass
    _TORCH_THREADS_CONFIGURED = True


# The context each engine was measured with. chronos-bolt takes at most 512 steps; the granite
# TinyTimeMixer is configured for 512 in ttm_research; flowstate reads a 512-bar history.
CONTEXT_LIMIT = {
    "chronos_bolt_tiny": 512,
    "granite_ttm_r2": 512,
    "flowstate_r1": 512,
    "chronos_2": 512,
    "kronos_mini": 512,
    "toto_2_4m": 512,
    "toto_2_22m": 512,
    "tirex": 512,
}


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
    if not supported_timeframe(timeframe) or not 1 <= horizon <= 12:
        raise ValueError("unsupported_timeframe_or_prediction_length")
    if len(candles) < 256:
        raise ValueError("engine_requires_256_closed_candles")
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
    # Each engine reads at most its own context window, and feeding more than that is an error
    # inside the model, not a longer look-back. The pipeline asks for 900 bars so that the 512
    # a granite model needs survive a weekend of closed market; the clamp is what keeps that
    # request from breaking the engines whose window is smaller than the request.
    close_values = close_values[-int(CONTEXT_LIMIT.get(engine, 512)):]
    if engine == "chronos_bolt_tiny":
        from chronos import BaseChronosPipeline
        pipeline = BaseChronosPipeline.from_pretrained(str(checkpoint), device_map="cpu", local_files_only=True)
        context = torch.tensor(close_values, dtype=torch.float32)
        with torch.inference_mode():
            quantiles, _ = pipeline.predict_quantiles(
                inputs=[context], prediction_length=horizon, quantile_levels=[0.1, 0.5, 0.9])
        values = finite(quantiles[0, :, 1].detach().float().cpu().tolist(), horizon)
    elif engine == "chronos_3_mini":
        # Chronos-3's own adapter: it feeds the candle's open/high/low/volume as past
        # covariates beside the close, which is the capability that separates it from
        # the Bolt and Chronos-2 branches above.
        from chronos3_research import run_chronos3_forecast
        result = run_chronos3_forecast(candles, timeframe, horizon)
        values = finite([row["median"] for row in result["forecast"]], horizon)
    elif engine == "chronos_2":
        from chronos2_research import run_chronos2_forecast
        result = run_chronos2_forecast(candles, timeframe, horizon)
        values = finite([row["median"] for row in result["forecast"]], horizon)
    elif engine == "granite_ttm_r2":
        from ttm_research import run_ttm_forecast
        result = run_ttm_forecast(candles, timeframe, horizon)
        values = finite([row["forecast_close"] for row in result["forecast"]], horizon)
    elif engine == "flowstate_r1":
        # State-space encoder with a functional-basis decoder. The card's scale
        # factor is 24 / (bars per day), 24 being its pretraining seasonality, so
        # the sampling rate decides it; a wrong factor is a wrong forecast, not a
        # crash, which is why the frames are listed explicitly.
        from tsfm_public import FlowStateForPrediction
        predictor = FlowStateForPrediction.from_pretrained(str(checkpoint), local_files_only=True)
        predictor.eval()
        scale_factor = flowstate_scale_factor(timeframe)
        context = torch.tensor(close_values, dtype=torch.float32).view(-1, 1, 1)
        with torch.inference_mode():
            output = predictor(context, scale_factor=scale_factor,
                               prediction_length=horizon, batch_first=False)
        quantiles = output.quantile_outputs.detach().to(torch.float32).cpu()
        median = quantiles[0, quantiles.shape[1] // 2, :, 0].tolist()
        values = finite(median, horizon)
    elif engine in {"kronos_mini", "toto_2_22m", "toto_2_4m", "tirex"}:
        from foundation_models_research import run_foundation_forecast
        model_key = "kronos" if engine == "kronos_mini" else (
            "tirex" if engine == "tirex" else "toto")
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
        "peak_rss_mb":int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss) // 1024,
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
