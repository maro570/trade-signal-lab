"""Optional open-weight time-series research adapters.

All checkpoints are lazy-loaded only after an explicit request. This module never
changes the trading engine and never creates an executable order. Model APIs are
isolated here so optional upstream dependencies cannot break normal API startup.
"""
from __future__ import annotations
import os
import sys
import threading
from typing import Any
from timeframe_catalog import RESEARCH_TIMEFRAMES, RESEARCH_TIMEFRAME_SECONDS

MODEL_SPECS = {
    "kronos": {"name":"Kronos-small (financial K-line)","model_id":"NeoQuasar/Kronos-small","tokenizer_id":"NeoQuasar/Kronos-Tokenizer-base","package":"model","minimum_candles":64,"context":512,"license":"MIT"},
    "timesfm": {"name":"Google TimesFM 2.5","model_id":"google/timesfm-2.5-200m-pytorch","package":"timesfm","minimum_candles":64,"context":1024,"license":"Apache-2.0 for 2.5 weights"},
    "tirex": {"name":"NX-AI TiRex","model_id":"NX-AI/TiRex","package":"tirex","minimum_candles":64,"context":512,"license":"NX-AI Community License"},
    "time_moe": {"name":"Time-MoE 50M","model_id":"Maple728/TimeMoE-50M","package":"transformers","minimum_candles":64,"context":512,"license":"Apache-2.0"},
    "sundial": {"name":"THUML Sundial Base 128M","model_id":"thuml/sundial-base-128m","package":"transformers","minimum_candles":64,"context":512,"license":"Apache-2.0"},
    "toto": {"name":"Datadog Toto 2.0-22M","model_id":"Datadog/Toto-2.0-22m","package":"toto2","minimum_candles":64,"context":512,"license":"Apache-2.0"},
}
_LOCK = threading.RLock()
_CACHE: dict[str, Any] = {}


def _torch_device():
    import torch
    requested = os.getenv("TSL_FOUNDATION_DEVICE", "cpu").strip() or "cpu"
    if requested.startswith("cuda") and not torch.cuda.is_available():
        raise RuntimeError("TSL_FOUNDATION_DEVICE requests CUDA but CUDA is unavailable; use cpu")
    if requested != "cpu" and not requested.startswith("cuda"):
        raise RuntimeError("TSL_FOUNDATION_DEVICE must be cpu or cuda[:index]")
    return torch, requested


def _load(model_id: str):
    if model_id in _CACHE:
        return _CACHE[model_id]
    with _LOCK:
        if model_id in _CACHE:
            return _CACHE[model_id]
        # Resolve the checkpoint before the runtime import so a missing runtime can
        # still name the checkpoint that was asked for.
        local_checkpoint = os.getenv("TSL_ENGINE_CHECKPOINT", "").strip()
        model_source = local_checkpoint or MODEL_SPECS[model_id]["model_id"]
        try:
            torch, device = _torch_device()
            if local_checkpoint and not os.path.isdir(local_checkpoint):
                raise RuntimeError("Configured local engine checkpoint directory is missing")
            if model_id == "kronos":
                repo_path = os.getenv("KRONOS_REPO_PATH", "").strip()
                if repo_path and repo_path not in sys.path:
                    sys.path.insert(0, repo_path)
                from model import Kronos, KronosTokenizer, KronosPredictor
                tokenizer_source = os.getenv("TSL_ENGINE_TOKENIZER_CHECKPOINT", "").strip() or MODEL_SPECS[model_id]["tokenizer_id"]
                tok = KronosTokenizer.from_pretrained(tokenizer_source)
                net = Kronos.from_pretrained(model_source)
                if hasattr(net, "to"):
                    net.to(device)
                predictor = KronosPredictor(net, tok, device=device, max_context=512)
                loaded = (predictor, torch, device)
            elif model_id == "timesfm":
                import timesfm
                net = timesfm.TimesFM_2p5_200M_torch.from_pretrained(MODEL_SPECS[model_id]["model_id"])
                net.compile(timesfm.ForecastConfig(max_context=1024, max_horizon=12, normalize_inputs=True,
                    use_continuous_quantile_head=True, force_flip_invariance=True))
                loaded = (net, torch, device)
            elif model_id == "tirex":
                if local_checkpoint:
                    from tirex.models.tirex import TiRexZero
                    checkpoint_file = os.path.join(model_source, "model.ckpt")
                    if not os.path.isfile(checkpoint_file):
                        raise FileNotFoundError("TiRex local model.ckpt is missing")
                    net = TiRexZero.from_pretrained(
                        checkpoint_file, backend="torch", device=device)
                else:
                    from tirex import load_model
                    net = load_model(model_source, backend="torch", device=device)
                net.eval()
                loaded = (net, torch, device)
            elif model_id == "time_moe":
                from transformers import AutoModelForCausalLM
                net = AutoModelForCausalLM.from_pretrained(MODEL_SPECS[model_id]["model_id"], trust_remote_code=True, torch_dtype=torch.float32)
                net.to(device).eval()
                loaded = (net, torch, device)
            elif model_id == "sundial":
                from transformers import AutoModelForCausalLM
                net = AutoModelForCausalLM.from_pretrained(model_source, trust_remote_code=True, local_files_only=bool(local_checkpoint))
                net.to(device).eval()
                loaded = (net, torch, device)
            elif model_id == "toto":
                from toto2 import Toto2Model
                net = Toto2Model.from_pretrained(model_source)
                net.to(device).eval()
                loaded = (net, torch, device)
            else:
                raise ValueError("Unsupported foundation model")
        except ImportError as exc:
            # Name the checkpoint that was asked for, not the adapter's default:
            # two engines share the toto adapter, and reporting the 22M name for a
            # failed 4M run sent people looking at the wrong model.
            checkpoint_name = os.path.basename(str(model_source).rstrip("/")) or MODEL_SPECS[model_id]["name"]
            raise RuntimeError(
                f"{checkpoint_name} runtime is optional; install backend/requirements-ml-{model_id}.txt"
            ) from exc
        except Exception as exc:
            raise RuntimeError(f"Could not load real pretrained weights for {model_id}: {type(exc).__name__}: {exc}") from exc
        _CACHE[model_id] = loaded
        return loaded


def _timestamps(candles, timeframe: str):
    import pandas as pd
    seconds = RESEARCH_TIMEFRAME_SECONDS[timeframe]
    if candles[-1].timestamp is not None:
        return pd.to_datetime([int(c.timestamp) for c in candles], unit="s", utc=True)
    return pd.date_range("2000-01-01", periods=len(candles), freq=f"{seconds}s", tz="UTC")


def _finite(values, expected: int):
    vals = [float(x) for x in values[:expected]]
    if len(vals) != expected or any(not (x == x and abs(x) != float("inf")) or x <= 0 for x in vals):
        raise RuntimeError("Model returned incomplete, non-finite, or non-positive forecast prices")
    return vals


def run_foundation_forecast(model_id: str, candles, timeframe: str, prediction_length: int = 3) -> dict[str, Any]:
    if model_id not in MODEL_SPECS:
        raise ValueError(f"model_id must be one of: {', '.join(MODEL_SPECS)}")
    if not 1 <= prediction_length <= 12:
        raise ValueError("prediction_length must be between 1 and 12")
    if timeframe not in RESEARCH_TIMEFRAMES:
        raise ValueError("Unsupported timeframe")
    spec = MODEL_SPECS[model_id]
    if len(candles) < spec["minimum_candles"]:
        raise ValueError(f"{spec['name']} requires at least {spec['minimum_candles']} candles")
    candles = list(candles[-spec["context"]:])
    history = [float(c.close) for c in candles]
    if any(not (x == x and abs(x) != float("inf")) for x in history):
        raise ValueError("Input contains non-finite close values")
    loaded = _load(model_id)
    try:
        if model_id == "kronos":
            import pandas as pd
            predictor, _, _ = loaded
            frame = pd.DataFrame({"open":[float(c.open) for c in candles],"high":[float(c.high) for c in candles],
                "low":[float(c.low) for c in candles],"close":history,
                "volume":[float(c.volume or 0) for c in candles]})
            x_ts = pd.Series(_timestamps(candles, timeframe))
            step = RESEARCH_TIMEFRAME_SECONDS[timeframe]
            y_ts = pd.Series(pd.date_range(x_ts.iloc[-1] + pd.Timedelta(seconds=step), periods=prediction_length, freq=f"{step}s"))
            pred = predictor.predict(df=frame, x_timestamp=x_ts, y_timestamp=y_ts, pred_len=prediction_length, T=1.0, top_p=0.9, sample_count=1)
            values = _finite(pred["close"].tolist(), prediction_length)
        elif model_id == "timesfm":
            net, _, _ = loaded
            point, quantiles = net.forecast(horizon=prediction_length, inputs=[history])
            values = _finite(point[0], prediction_length)
        elif model_id == "tirex":
            net, torch, device = loaded
            context = torch.tensor([history], dtype=torch.float32, device=device)
            with torch.inference_mode():
                quantiles, mean = net.forecast(context=context, prediction_length=prediction_length)
            values = _finite(mean.detach().cpu().numpy().reshape(-1), prediction_length)
        elif model_id == "time_moe":
            net, torch, device = loaded
            mean = sum(history) / len(history)
            variance = sum((x-mean)**2 for x in history) / len(history)
            scale = variance ** 0.5
            if scale <= max(abs(mean), 1.0) * 1e-12:
                raise ValueError("Time-MoE requires non-constant price history")
            inputs = torch.tensor([[(x-mean)/scale for x in history]], dtype=torch.float32, device=device)
            with torch.inference_mode():
                generated = net.generate(inputs, max_new_tokens=prediction_length)
            normalized = generated[0, -prediction_length:].detach().float().cpu().tolist()
            values = _finite([x*scale+mean for x in normalized], prediction_length)
        elif model_id == "sundial":
            net, torch, device = loaded
            # Sundial's released Transformers interface generates future patches from a 1-D context.
            mean = sum(history) / len(history)
            scale = (sum((x-mean)**2 for x in history) / len(history)) ** 0.5
            if scale <= max(abs(mean), 1.0) * 1e-12:
                raise ValueError("Sundial requires non-constant price history")
            inputs = torch.tensor([[(x-mean)/scale for x in history]], dtype=torch.float32, device=device)
            with torch.inference_mode():
                generated = net.generate(inputs, max_new_tokens=prediction_length, num_samples=8)
            generated = generated.detach().float().cpu()
            sample_paths = generated[0]
            if sample_paths.ndim == 2:
                normalized = sample_paths[:, -prediction_length:].mean(dim=0).numpy()
            else:
                normalized = sample_paths[-prediction_length:].numpy()
            values = [x*scale+mean for x in _finite(normalized, prediction_length)]
        else:  # Toto 2.0
            net, torch, device = loaded
            target = torch.tensor([[history]], dtype=torch.float32, device=device)
            mask = torch.ones_like(target, dtype=torch.bool)
            ids = torch.zeros((1,1), dtype=torch.long, device=device)
            with torch.inference_mode():
                quantiles = net.forecast({"target":target,"target_mask":mask,"series_ids":ids}, horizon=prediction_length, has_missing_values=False)
            q = quantiles.detach().float().cpu().numpy()
            values = _finite(q[4,0,0,:], prediction_length)  # median (0.5) of 9 quantiles
    except Exception as exc:
        raise RuntimeError(f"{spec['name']} inference failed: {type(exc).__name__}: {exc}") from exc

    last = history[-1]
    rows = [{"step":i+1,"forecast_close":round(value,10)} for i,value in enumerate(values)]
    change = (values[-1] / last - 1.0) * 100 if last else 0.0
    return {"model":model_id,"checkpoint":spec["model_id"],"model_key":model_id,"forecast":rows,"last_close":last,
        "final_median_change_pct":round(change,6),"forecast_bias":"up" if change>0 else "down" if change<0 else "flat",
        "weights_loaded_on_explicit_request":True,"weights_license":spec["license"],"device":os.getenv("TSL_FOUNDATION_DEVICE","cpu"),
        "execution":"research_only_no_broker_orders","signal_generation":False,
        "warning":"Forecast-only research output. No calibrated trade probability, no signal promotion, and no order execution."}
