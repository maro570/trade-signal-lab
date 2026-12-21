"""Every forecasting engine this project approved, with the truth about each one.

Nine slots. Eight are the ensemble built on 2026-12-16 - chronos-bolt-tiny, chronos-2,
granite-ttm-r2, kronos-mini, toto-2.0-22m, toto-2.0-4m, tirex and
granite-timeseries-flowstate-v1 - and the ninth is chronos-3-mini, the single engine the
Demo path has run alone since 2026-12-20.

Why they are here again: the ensemble was deleted from the code on 2026-12-20 because every
engine, and the ensemble itself, measured worse than a forecast that never moves
(docs/SLOW_TREND_DAILY_RESULT.md, docs/SWEEP_CONTINUATION_RESULT.md, README). On
2026-12-21 the owner asked for the whole thing assembled again on the new server. Putting
the engines back does not make them right. What makes the claim honest is that the journal
records what each engine said beside what the baselines said, so "the engines add nothing"
stays a measurement instead of a memory.

An engine is in exactly one of three states, and there is no fourth:

    running      it produced a forecast in this deployment
    available    its virtualenv and its checkpoint are both here; nothing asked it yet
    unavailable  with the missing piece named - model_venv, model_checkpoint, memory -
                 and never a substitute forecast standing in for it

A missing model that quietly returns a number is the failure this registry exists to prevent.
Nothing in this module can place an order: `execution` is `research_only` on every result.
"""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

BACKEND_ROOT = Path(__file__).resolve().parent.parent


def app_root() -> Path:
    """The app directory, read at call time so a test or a restart can move it."""
    return Path(os.getenv("TSL_APP_ROOT", "/app"))


def data_root() -> Path:
    return app_root() / "data"


def env_root() -> Path:
    return data_root() / "tsl-ml-runtime" / "model-envs"


def model_root() -> Path:
    return data_root() / "models"
ENSEMBLE_WORKER = BACKEND_ROOT / "eight_engine_worker.py"
SINGLE_WORKER = BACKEND_ROOT / "engine_worker.py"

# The worker refuses a shorter history; the check is repeated here so a caller gets the reason
# before a process is spawned. 512 was the old ensemble's measurement protocol, not a limit of
# the model: chronos-bolt's context window is a maximum, and it forecasts on 256 bars. The
# broker serves fewer than 512 bars on a 1h frame, so a 512 floor meant no engine could run on
# real candles - which is exactly what the first live cycles showed.
MIN_CANDLES = 256

# How many closed bars an engine needs before it can be asked at all. Most read 256. The granite
# TinyTimeMixer is configured for a 512-bar context and refuses a shorter history inside the
# model, so on a frame with less history the honest record is "skipped", not "failed": the engine
# did not break, this frame could not feed it. `granite_ttm_r2` on a 1h frame is the live case -
# the broker's 1h history comes back under 512 bars because the market is shut at weekends.
CONTEXT_BARS = {"granite_ttm_r2": 512}

# One row per approved engine. `peak_rss_mb` is the measured peak from the deployed
# container (2026-12-16 for the ensemble, 2026-12-19 for chronos-3-mini), not an estimate:
# it is what decides whether a run fits beside the API, and a guessed number there is how a
# container gets OOM-killed mid-pass. Re-measure rather than trust this table when the host
# changes; the worker reports its own peak on every run and the journal stores it.
ENGINE_SLOTS: tuple[dict[str, Any], ...] = (
    {
        "engine_id": "chronos_3_mini",
        "module": "chronos",
        "family": "chronos3",
        "env": "chronos3",
        "checkpoint": "chronos-3-mini",
        "worker": "single",
        "peak_rss_mb": 1075,
        "role": "production",
        "license": "Apache-2.0",
        "note": ("The one engine the Demo path runs alone. Feeds open/high/low/volume as "
                 "past covariates beside the close."),
    },
    {
        "engine_id": "chronos_bolt_tiny",
        "module": "chronos",
        "family": "chronos",
        "env": "chronos",
        "checkpoint": "chronos-bolt-tiny",
        "worker": "ensemble",
        "peak_rss_mb": 811,
        "role": "ensemble",
        "license": "Apache-2.0",
        "note": "Quantile forecaster, smallest member of the ensemble.",
    },
    {
        "engine_id": "chronos_2",
        "module": "chronos",
        "family": "chronos",
        "env": "chronos",
        "checkpoint": "chronos-2",
        "worker": "ensemble",
        "peak_rss_mb": 1242,
        "role": "ensemble",
        "license": "Apache-2.0",
        "note": "Heaviest member; the one that set the ensemble's memory ceiling.",
    },
    {
        "engine_id": "granite_ttm_r2",
        "module": "tsfm_public",
        "family": "granite",
        "env": "granite",
        "checkpoint": "granite-ttm-r2",
        "worker": "ensemble",
        "peak_rss_mb": 911,
        "role": "ensemble",
        "license": "Apache-2.0",
        "note": "IBM TinyTimeMixer r2, the small industrial baseline of the ensemble.",
    },
    {
        "engine_id": "kronos_mini",
        "module": "model",
        "family": "kronos",
        "env": "kronos",
        "checkpoint": "kronos-mini",
        "worker": "ensemble",
        "peak_rss_mb": 607,
        "role": "ensemble",
        "license": "MIT",
        "note": "Financial K-line model; the only member trained on market bars.",
    },
    {
        "engine_id": "toto_2_22m",
        "module": "toto2",
        "family": "toto",
        "env": "toto",
        "checkpoint": "toto-2.0-22m",
        "worker": "ensemble",
        "peak_rss_mb": 991,
        "role": "ensemble",
        "license": "Apache-2.0",
        "note": "Datadog Toto 22M.",
    },
    {
        "engine_id": "toto_2_4m",
        "module": "toto2",
        "family": "toto",
        "env": "toto",
        "checkpoint": "toto-2.0-4m",
        "worker": "ensemble",
        "peak_rss_mb": 836,
        "role": "ensemble",
        "license": "Apache-2.0",
        "note": "Datadog Toto 4M, the lightest member.",
    },
    {
        "engine_id": "tirex",
        "module": "tirex",
        "family": "tirex",
        "env": "tirex",
        "checkpoint": "tirex",
        "worker": "ensemble",
        "peak_rss_mb": 930,
        "role": "ensemble",
        "license": "NX-AI Community License",
        "note": "NX-AI TiRex; community licence, not Apache, so check terms before any commercial use.",
    },
    {
        "engine_id": "flowstate_r1",
        "module": "tsfm_public",
        "family": "granite",
        "env": "granite",
        "checkpoint": "granite-timeseries-flowstate-v1",
        "worker": "ensemble",
        "peak_rss_mb": 1036,
        "role": "ensemble",
        "license": "Apache-2.0",
        "note": ("IBM granite-timeseries-flowstate. Replaced sundial, which returned a "
                 "non-finite forecast on real candles and was deleted on 2026-12-16."),
    },
)

SLOTS_BY_ID = {slot["engine_id"]: slot for slot in ENGINE_SLOTS}
if len(SLOTS_BY_ID) != len(ENGINE_SLOTS):
    raise RuntimeError("engine_slots_must_have_unique_ids")

WEIGHT_PATTERNS = ("*.safetensors", "*.bin", "*.pt", "*.pth", "*.ckpt")


def slot(engine_id: str) -> dict[str, Any]:
    """The slot for one engine, or a refusal that names the unknown id."""
    try:
        return SLOTS_BY_ID[engine_id]
    except KeyError:
        raise ValueError("unknown_engine_id: " + str(engine_id)) from None


def python_path(entry: dict[str, Any]) -> Path:
    return env_root() / entry["env"] / "bin" / "python"


def checkpoint_dir(entry: dict[str, Any]) -> Path:
    """Where this engine's weights live: the data volume first, then the image.

    The data volume survives a redeploy; the image does not. Weights baked into the image are
    still a real checkpoint, so both are checked and the first one that exists wins.
    """
    candidates = (model_root() / entry["checkpoint"], app_root() / "models" / entry["checkpoint"])
    for candidate in candidates:
        if candidate.is_dir():
            return candidate
    return candidates[0]


def interpreter(entry: dict[str, Any]) -> tuple[Path | None, str]:
    """The python that can import this engine's package, or None with the reason.

    A dedicated virtualenv wins, because that is how the engines were measured. When it is
    absent the app's own interpreter is used if it can already import the package - that is
    the case for an engine baked into the image, and refusing it there would be pretending a
    working engine is missing.
    """
    venv = python_path(entry)
    if venv.is_file():
        return venv, "model_venv"
    module = entry.get("module")
    if module:
        try:
            if importlib.util.find_spec(module) is not None:
                return Path(sys.executable), "app_interpreter"
        except (ImportError, ValueError):
            pass
    return None, "model_venv_missing_and_module_" + str(module) + "_not_importable"


def checkpoint_status(path: Path, *, allow_model_ckpt: bool = False) -> dict[str, Any]:
    """Whether a checkpoint directory holds usable weights.

    A directory that exists but holds a partial download is not a checkpoint: `.incomplete`
    markers are the Hub's own signal that a file never finished, and a run started against
    one fails deep inside the model with an error that reads like a code bug.
    """
    if not path.is_dir():
        return {"ok": False, "reason": "checkpoint_directory_missing", "weights": 0}
    weights = [p for pattern in WEIGHT_PATTERNS for p in path.rglob(pattern)
               if p.is_file() and p.stat().st_size > 0]
    config = any((path / name).is_file() and (path / name).stat().st_size > 0
                 for name in ("config.json", "model_config.json"))
    if allow_model_ckpt and (path / "model.ckpt").is_file():
        config = True
    incomplete = any(path.rglob("*.incomplete"))
    ok = bool(weights) and config and not incomplete
    reason = "" if ok else ("checkpoint_download_incomplete" if incomplete
                            else "checkpoint_weights_missing" if not weights
                            else "checkpoint_config_missing")
    return {"ok": ok, "reason": reason, "weights": len(weights), "config": config}


def memory_headroom_mb() -> int | None:
    """Free memory in this cgroup, through the same reader the single engine uses."""
    import engine_runtime  # imported here so the registry stays cheap to read
    return engine_runtime.memory_headroom_mb()


def probe(entry: dict[str, Any], *, headroom_mb: int | None = None) -> dict[str, Any]:
    """Everything this deployment can say about one engine without loading it."""
    python, python_source = interpreter(entry)
    checkpoint = checkpoint_dir(entry)
    worker = SINGLE_WORKER if entry["worker"] == "single" else ENSEMBLE_WORKER
    missing: list[str] = []
    if python is None:
        missing.append("model_venv:" + str(python_path(entry)) + ":" + python_source)
    state = checkpoint_status(checkpoint, allow_model_ckpt=(entry["engine_id"] == "tirex"))
    if not state["ok"]:
        missing.append("model_checkpoint:" + str(checkpoint) + ":" + state["reason"])
    if not worker.is_file():
        missing.append("engine_worker:" + str(worker))
    headroom = memory_headroom_mb() if headroom_mb is None else headroom_mb
    if not missing and headroom is not None and headroom < entry["peak_rss_mb"]:
        missing.append(f"memory:headroom_{headroom}MB_below_peak_{entry['peak_rss_mb']}MB")
    return {
        "engine_id": entry["engine_id"],
        "family": entry["family"],
        "role": entry["role"],
        "license": entry["license"],
        "status": "available" if not missing else "unavailable",
        "missing": missing,
        "peak_rss_mb": entry["peak_rss_mb"],
        "memory_headroom_mb": headroom,
        "checkpoint": str(checkpoint),
        "interpreter": str(python) if python else "",
        "interpreter_source": python_source,
        "note": entry["note"],
        "execution": "research_only_no_orders_sent",
    }


def probe_all(*, headroom_mb: int | None = None) -> dict[str, Any]:
    """The whole registry, with counts so the page can state it in one line."""
    headroom = memory_headroom_mb() if headroom_mb is None else headroom_mb
    rows = [probe(entry, headroom_mb=headroom) for entry in ENGINE_SLOTS]
    available = [row["engine_id"] for row in rows if row["status"] == "available"]
    return {
        "count": len(rows),
        "available_count": len(available),
        "unavailable_count": len(rows) - len(available),
        "available": available,
        "memory_headroom_mb": headroom,
        "engines": rows,
        "note": ("available means the virtualenv and the checkpoint are both on this "
                 "deployment. It is not a claim that the engine has ever been scored here; "
                 "the journal is where that shows up."),
    }


def _candle_rows(candles: list[Any]) -> list[dict[str, float]]:
    if len(candles) < MIN_CANDLES:
        raise ValueError("engine_requires_256_closed_candles")
    rows: list[dict[str, float]] = []
    previous: int | None = None
    for candle in candles[-MIN_CANDLES:]:
        get = (lambda key: candle[key]) if isinstance(candle, dict) else (lambda key: getattr(candle, key))
        row = {
            "timestamp": int(get("timestamp")),
            "open": float(get("open")),
            "high": float(get("high")),
            "low": float(get("low")),
            "close": float(get("close")),
            "volume": float(get("volume") or 0.0),
        }
        if row["high"] < max(row["open"], row["close"], row["low"]):
            raise ValueError("invalid_candle_high")
        if row["low"] > min(row["open"], row["close"], row["high"]):
            raise ValueError("invalid_candle_low")
        if previous is not None and row["timestamp"] <= previous:
            raise ValueError("candle_timestamps_not_strictly_increasing")
        previous = row["timestamp"]
        rows.append(row)
    return rows


def run_engine(engine_id: str, candles: list[Any], timeframe: str,
               prediction_length: int = 3, timeout_seconds: int = 240) -> dict[str, Any]:
    """Run one engine in its own virtualenv and return its forecast.

    Every reason this can refuse is a reason, never a default forecast: the caller gets an
    exception with the missing piece in it, and the journal records that instead of a number.
    """
    entry = slot(engine_id)
    python, python_source = interpreter(entry)
    checkpoint = checkpoint_dir(entry)
    if python is None:
        raise RuntimeError(engine_id + ": " + python_source)
    if not checkpoint.is_dir():
        raise RuntimeError(engine_id + ": model_checkpoint_missing")
    worker = SINGLE_WORKER if entry["worker"] == "single" else ENSEMBLE_WORKER
    if not worker.is_file():
        raise RuntimeError("engine_worker_missing")
    rows = _candle_rows(candles)
    headroom = memory_headroom_mb()
    if headroom is not None and headroom < entry["peak_rss_mb"]:
        raise RuntimeError(f"{engine_id}: memory_headroom_{headroom}MB_below_peak_"
                           f"{entry['peak_rss_mb']}MB")
    env = os.environ.copy()
    env.update({
        "TSL_ENGINE_CHECKPOINT": str(checkpoint),
        "HF_HUB_OFFLINE": "1",
        "TRANSFORMERS_OFFLINE": "1",
        "HF_HUB_DISABLE_TELEMETRY": "1",
        "OMP_NUM_THREADS": "1",
        "MKL_NUM_THREADS": "1",
        "OPENBLAS_NUM_THREADS": "1",
        "TOKENIZERS_PARALLELISM": "false",
        "TTM_MODEL_ID": str(checkpoint),
        "TSL_FOUNDATION_DEVICE": "cpu",
        "CHRONOS2_DEVICE": "cpu",
        "TTM_DEVICE": "cpu",
        "PYTHONPATH": str(worker.parent) + (
            os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else ""),
    })
    if engine_id == "kronos_mini":
        env["KRONOS_REPO_PATH"] = str(data_root() / "tsl-ml-runtime" / "sources" / "Kronos")
        env["TSL_ENGINE_TOKENIZER_CHECKPOINT"] = str(model_root() / "kronos-tokenizer")
    payload = {"engine_id": engine_id, "timeframe": timeframe,
               "prediction_length": prediction_length, "candles": rows}
    started = time.monotonic()
    proc = subprocess.run([str(python), str(worker)],
                          input=json.dumps(payload, separators=(",", ":")),
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                          timeout=timeout_seconds, env=env, cwd=str(worker.parent), check=False)
    elapsed = round(time.monotonic() - started, 3)
    line = next((item[len("TSL_ENGINE_RESULT="):] for item in reversed(proc.stdout.splitlines())
                 if item.startswith("TSL_ENGINE_RESULT=")), None)
    if line is None:
        raise RuntimeError(engine_id + ": worker_returned_no_result: " + proc.stdout[-800:])
    try:
        result = json.loads(line)
    except json.JSONDecodeError:
        raise RuntimeError(engine_id + ": worker_returned_invalid_json") from None
    if proc.returncode != 0 or result.get("error"):
        raise RuntimeError(engine_id + ": " + str(result.get("error", "worker_failed"))[:800])
    values = result.get("forecast_close")
    if not isinstance(values, list) or len(values) != prediction_length:
        raise RuntimeError(engine_id + ": invalid_forecast_length")
    return {
        "engine_id": engine_id,
        "forecast_close": [float(value) for value in values],
        "last_close": float(result.get("last_close")),
        "return_pct": float(result.get("return_pct")),
        "latency_seconds": result.get("latency_seconds", elapsed),
        "peak_rss_mb": result.get("peak_rss_mb"),
        "status": "running",
        "execution": "research_only_no_orders_sent",
    }


def run_panel(candles: list[Any], timeframe: str, *, engine_ids: tuple[str, ...] | None = None,
              prediction_length: int = 3, timeout_seconds: int = 240) -> dict[str, Any]:
    """Run every engine that can run, one at a time, and say what happened to the rest.

    Sequential on purpose: the measured peaks above are single-process peaks, and running two
    engines at once would break that arithmetic on a 4 GB box. One failure never stops the
    pass - an engine that cannot load is recorded with its reason and the panel continues,
    which is the difference between a panel and an all-or-nothing ensemble.
    """
    ids = engine_ids or tuple(entry["engine_id"] for entry in ENGINE_SLOTS)
    headroom = memory_headroom_mb()
    results: list[dict[str, Any]] = []
    for engine_id in ids:
        entry = slot(engine_id)
        state = probe(entry, headroom_mb=headroom)
        if state["status"] != "available":
            results.append({"engine_id": engine_id, "status": "unavailable",
                            "missing": state["missing"], "execution": "research_only_no_orders_sent"})
            continue
        needed = int(CONTEXT_BARS.get(engine_id, MIN_CANDLES))
        if len(candles) < needed:
            results.append({"engine_id": engine_id, "status": "skipped",
                            "detail": ("skipped_short_history: needs %d bars, this frame has %d"
                                       % (needed, len(candles))),
                            "execution": "research_only_no_orders_sent"})
            continue
        try:
            results.append(run_engine(engine_id, candles, timeframe,
                                      prediction_length=prediction_length,
                                      timeout_seconds=timeout_seconds))
        except Exception as exc:  # noqa: BLE001 - one engine's failure is recorded, not raised
            results.append({"engine_id": engine_id, "status": "failed",
                            "detail": type(exc).__name__ + ": " + str(exc)[:600],
                            "execution": "research_only_no_orders_sent"})
        headroom = memory_headroom_mb()
    running = [row for row in results if row["status"] == "running"]
    return {
        "requested": len(ids),
        "running": len(running),
        "unavailable": sum(1 for row in results if row["status"] == "unavailable"),
        "failed": sum(1 for row in results if row["status"] == "failed"),
        "skipped": sum(1 for row in results if row["status"] == "skipped"),
        "results": results,
        "ran_at": datetime.now(timezone.utc).isoformat(),
        "execution": "research_only_no_orders_sent",
    }
