"""Offline preflight diagnostics for optional foundation-model runtimes.
No imports of heavyweight packages, network calls, downloads, or inference occur.
"""
from __future__ import annotations
import importlib.util, os, platform
from pathlib import Path
from typing import Any
from timeframe_catalog import TIMEFRAMES

MODELS = {
    "chronos2": {"name":"Amazon Chronos-2","model_id":"amazon/chronos-2","packages":("chronos","torch","pandas"),"requirements_file":"requirements-ml-chronos2.txt","minimum_candles":64,"cache_folder":"models--amazon--chronos-2"},
    "granite_ttm": {"name":"IBM Granite TTM-r2","model_id":"ibm-granite/granite-timeseries-ttm-r2","packages":("tsfm_public","torch"),"requirements_file":"requirements-ml-ttm.txt","minimum_candles":512,"cache_folder":"models--ibm-granite--granite-timeseries-ttm-r2"},
    "kronos": {"name":"Kronos-small","model_id":"NeoQuasar/Kronos-small","packages":("kronos_repo","torch","pandas"),"requirements_file":"requirements-ml-kronos.txt","minimum_candles":64,"cache_folder":"models--NeoQuasar--Kronos-small","additional_cache_folders":("models--NeoQuasar--Kronos-Tokenizer-base",)},
    "timesfm": {"name":"Google TimesFM 2.5","model_id":"google/timesfm-2.5-200m-pytorch","packages":("timesfm","torch"),"requirements_file":"legacy/optional-model-requirements/requirements-ml-timesfm.txt","minimum_candles":64,"cache_folder":"models--google--timesfm-2.5-200m-pytorch"},
    "tirex": {"name":"NX-AI TiRex","model_id":"NX-AI/TiRex","packages":("tirex","torch"),"requirements_file":"requirements-ml-tirex.txt","minimum_candles":64,"cache_folder":"models--NX-AI--TiRex"},
    "moirai": {"name":"Salesforce Moirai 2.0-R-small","model_id":"Salesforce/moirai-2.0-R-small","packages":("uni2ts","torch","gluonts"),"requirements_file":"legacy/optional-model-requirements/requirements-ml-moirai.txt","minimum_candles":64,"cache_folder":"models--Salesforce--moirai-2.0-R-small"},
    "sundial": {"name":"THUML Sundial Base 128M","model_id":"thuml/sundial-base-128m","packages":("transformers","torch"),"requirements_file":"requirements-ml-sundial.txt","minimum_candles":64,"cache_folder":"models--thuml--sundial-base-128m"},
    "toto": {"name":"Datadog Toto 2.0-22M","model_id":"Datadog/Toto-2.0-22m","packages":("toto2","torch"),"requirements_file":"requirements-ml-toto.txt","minimum_candles":64,"cache_folder":"models--Datadog--Toto-2.0-22m"},
}

def _cache_root() -> Path:
    return Path(os.getenv("HF_HOME", "~/.cache/huggingface")).expanduser() / "hub"

def _package_state(package: str) -> bool:
    if package == "kronos_repo":
        repo = os.getenv("KRONOS_REPO_PATH", "").strip()
        return bool(repo and (Path(repo).expanduser() / "model.py").is_file())
    try: return importlib.util.find_spec(package) is not None
    except (ImportError, ModuleNotFoundError, ValueError): return False

def _checkpoint_files(cache: Path) -> list[str]:
    """Return likely weight files from HF snapshots; configs alone are insufficient."""
    if not cache.is_dir():
        return []
    suffixes = {".safetensors", ".bin", ".pt", ".pth", ".ckpt", ".msgpack"}
    found = []
    try:
        for path in cache.rglob("*"):
            if path.is_file() and path.suffix.lower() in suffixes:
                found.append(str(path))
                if len(found) >= 8:
                    break
    except OSError:
        return []
    return found

def _row(key: str, spec: dict[str, Any]) -> dict[str, Any]:
    installed={p:_package_state(p) for p in spec["packages"]}
    cache_root = _cache_root()
    cache_folders = (spec["cache_folder"],) + tuple(spec.get("additional_cache_folders", ()))
    weight_files = []
    for folder in cache_folders:
        weight_files.extend(_checkpoint_files(cache_root/folder))
    return {"id":key,"name":spec["name"],"model_id":spec["model_id"],"packages":installed,
        "packages_ready":all(installed.values()),"weights_cache_hint":bool(weight_files),
        "checkpoint_files_present":bool(weight_files),"checkpoint_file_count":len(weight_files),
        "weights_verified":False,"minimum_candles":spec["minimum_candles"],
        "device":os.getenv("TSL_FOUNDATION_DEVICE","cpu"),"requirements_file":spec["requirements_file"],
        "inference_tested_here":False,"execution":"research_only_no_broker_orders"}


ACTIVE_EIGHT_ENGINE_ARTIFACTS = (
    ("chronos_bolt_tiny", "chronos", "chronos-bolt-tiny"),
    ("chronos_2", "chronos", "chronos-2"),
    ("granite_ttm_r2", "granite", "granite-ttm-r2"),
    ("kronos_mini", "kronos", "kronos-mini"),
    ("toto_2_22m", "toto", "toto-2.0-22m"),
    ("toto_2_4m", "toto", "toto-2.0-4m"),
    ("tirex", "tirex", "tirex"),
    ("flowstate_r1", "granite", "granite-timeseries-flowstate-v1"),
)


def _active_eight_engine_artifacts() -> list[dict[str, Any]]:
    """Check the agreed on-disk environments/checkpoints without importing models."""
    app = Path("/app")
    env_root = app / "data" / "tsl-ml-runtime" / "model-envs"
    model_root = app / "data" / "models"
    rows = []
    for engine_id, environment, checkpoint_name in ACTIVE_EIGHT_ENGINE_ARTIFACTS:
        python = env_root / environment / "bin" / "python"
        checkpoint = model_root / checkpoint_name
        weight_suffixes = {".safetensors", ".bin", ".pt", ".pth", ".ckpt"}
        try:
            weight_count = sum(1 for item in checkpoint.rglob("*")
                               if item.is_file() and item.suffix.lower() in weight_suffixes
                               and item.stat().st_size > 0) if checkpoint.is_dir() else 0
            config_present = any((checkpoint / name).is_file() and
                                 (checkpoint / name).stat().st_size > 0
                                 for name in ("config.json", "model_config.json"))
        except OSError:
            weight_count, config_present = 0, False
        tokenizer_present = None
        if engine_id == "kronos_mini":
            tokenizer = model_root / "kronos-tokenizer"
            tokenizer_present = any((tokenizer / name).is_file() and
                                    (tokenizer / name).stat().st_size > 0
                                    for name in ("tokenizer.json", "tokenizer_config.json", "vocab.json"))
        artifacts_present = python.is_file() and weight_count > 0 and config_present
        if engine_id == "kronos_mini":
            artifacts_present = artifacts_present and bool(tokenizer_present)
        rows.append({
            "id": engine_id,
            "environment": str(python.parent.parent),
            "environment_python_present": python.is_file(),
            "checkpoint": str(checkpoint),
            "checkpoint_present": checkpoint.is_dir(),
            "weight_file_count": weight_count,
            "config_present": config_present,
            "tokenizer_present": tokenizer_present,
            "artifacts_present": artifacts_present,
            "inference_verified": False,
            "live_execution_enabled": False,
            "status": "ARTIFACTS_PRESENT_INFERENCE_UNVERIFIED" if artifacts_present else "ARTIFACTS_MISSING_OR_INCOMPLETE",
        })
    return rows

def model_runtime_status() -> dict[str, Any]:
    return {"runtime":{"python":platform.python_version(),"platform":platform.platform()},
        "models":[_row(k,v) for k,v in MODELS.items()],
        "active_eight_engines":_active_eight_engine_artifacts(),
        "active_eight_engine_policy":"Filesystem readiness only. Artifact presence does not prove inference, forecast quality, ensemble calibration, or Exness execution readiness.",
        "policy":"Offline preflight only: no package installation, network request, model download, or inference. Checkpoint cache hints are not verification.","execution":"research_only_no_broker_orders"}

def model_preflight(model_id: str, candle_count: int, timeframe: str) -> dict[str, Any]:
    if model_id not in MODELS: raise ValueError(f"model_id must be one of: {', '.join(MODELS)}")
    if candle_count < 0: raise ValueError("candle_count cannot be negative")
    if timeframe not in TIMEFRAMES: raise ValueError(f"Unsupported timeframe; use {', '.join(TIMEFRAMES)}")
    spec=MODELS[model_id]; row=_row(model_id,spec)
    missing=[p for p,ok in row["packages"].items() if not ok]
    enough=candle_count>=spec["minimum_candles"]
    ready = not missing and enough and row["checkpoint_files_present"]
    return {"model_id":model_id,"model_name":spec["name"],"ready_for_inference":ready,
        "packages":row["packages"],"missing_packages":missing,"candle_count":candle_count,
        "minimum_candles":spec["minimum_candles"],"enough_data":enough,"weights_cache_hint":row["weights_cache_hint"],
        "checkpoint_files_present":row["checkpoint_files_present"],"checkpoint_file_count":row["checkpoint_file_count"],
        "weights_verified":False,"requirements_file":spec["requirements_file"],"device":row["device"],
        "next_step":"Install the model-specific optional requirements, explicitly fetch the exact licensed checkpoint, then run real inference and chronological out-of-sample validation.",
        "readiness_note":"Ready means packages and likely checkpoint files are present; it does not verify checkpoint integrity or prove inference works.",
        "execution":"research_only_no_broker_orders","disclaimer":"Preflight is not an inference test. A cache-folder hint does not verify checkpoint integrity, provenance, license compliance, or forecast quality."}
