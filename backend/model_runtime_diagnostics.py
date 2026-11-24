"""Offline preflight diagnostics for optional foundation-model runtimes.
No imports of heavyweight packages, network calls, downloads, or inference occur.
"""
from __future__ import annotations
import importlib.util, os, platform, shutil
from pathlib import Path
from typing import Any

MODELS = {
    "chronos2": {"name":"Amazon Chronos-2","model_id":"amazon/chronos-2","packages":("chronos","torch","pandas"),"requirements_file":"requirements-ml-chronos2.txt","minimum_candles":64,"cache_folder":"models--amazon--chronos-2"},
    "granite_ttm": {"name":"IBM Granite TTM-r2","model_id":"ibm-granite/granite-timeseries-ttm-r2","packages":("tsfm_public","torch"),"requirements_file":"requirements-ml-ttm.txt","minimum_candles":512,"cache_folder":"models--ibm-granite--granite-timeseries-ttm-r2"},
    "kronos": {"name":"Kronos-mini (financial K-line)","model_id":"NeoQuasar/Kronos-mini","packages":("kronos_repo","torch","pandas"),"requirements_file":"requirements-ml-kronos.txt","minimum_candles":64,"cache_folder":"models--NeoQuasar--Kronos-mini","additional_cache_folders":("models--NeoQuasar--Kronos-Tokenizer-2k",)},
    "timesfm": {"name":"Google TimesFM 2.5","model_id":"google/timesfm-2.5-200m-pytorch","packages":("timesfm","torch"),"requirements_file":"requirements-ml-timesfm.txt","minimum_candles":64,"cache_folder":"models--google--timesfm-2.5-200m-pytorch"},
    "tirex": {"name":"NX-AI TiRex","model_id":"NX-AI/TiRex","packages":("tirex","torch"),"requirements_file":"requirements-ml-tirex.txt","minimum_candles":64,"cache_folder":"models--NX-AI--TiRex"},
    "moirai": {"name":"Salesforce Moirai 2.0-R-small","model_id":"Salesforce/moirai-2.0-R-small","packages":("uni2ts","torch","gluonts"),"requirements_file":"requirements-ml-moirai.txt","minimum_candles":64,"cache_folder":"models--Salesforce--moirai-2.0-R-small"},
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

LOCAL_MODEL_DIRS = {
    "chronos2": ("chronos-2",),
    "granite_ttm": ("granite-ttm-r2",),
    "kronos": ("kronos-mini", "kronos-tokenizer"),
    "timesfm": ("timesfm-2.5",),
    "tirex": ("tirex",),
    "moirai": ("moirai-2.0-r-small",),
    "sundial": ("sundial-base-128m",),
    "toto": ("toto-2.0-22m",),
}

def _row(key: str, spec: dict[str, Any]) -> dict[str, Any]:
    installed = {p: _package_state(p) for p in spec["packages"]}
    cache_root = _cache_root()
    cache_folders = (spec["cache_folder"],) + tuple(spec.get("additional_cache_folders", ()))
    weight_files = []
    for folder in cache_folders:
        weight_files.extend(_checkpoint_files(cache_root / folder))

    data_root = Path(os.getenv("TSL_DATA_DIR", "/app/data")).expanduser()
    local_folders = LOCAL_MODEL_DIRS.get(key, ())
    for folder in local_folders:
        weight_files.extend(_checkpoint_files(data_root / "models" / folder))

    locations = sorted({str(Path(item).parent) for item in weight_files})
    return {"id": key, "name": spec["name"], "model_id": spec["model_id"], "packages": installed,
        "packages_ready": all(installed.values()), "weights_cache_hint": bool(weight_files),
        "checkpoint_files_present": bool(weight_files), "checkpoint_file_count": len(weight_files),
        "checkpoint_locations": locations[:12], "weights_verified": False,
        "minimum_candles": spec["minimum_candles"],
        "device": os.getenv("TSL_FOUNDATION_DEVICE", "cpu"),
        "requirements_file": spec["requirements_file"],
        "inference_tested_here": False, "execution": "paper_only"}

def _read_int(path: Path) -> int | None:
    try:
        raw = path.read_text(encoding="utf-8").strip()
        if raw == "max":
            return None
        value = int(raw)
        return value if value >= 0 else None
    except (OSError, ValueError):
        return None


def _runtime_resources() -> dict[str, Any]:
    """Container-aware resource inspection; standard library only."""
    meminfo = {}
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            key, _, rest = line.partition(":")
            parts = rest.strip().split()
            if parts and parts[0].isdigit():
                meminfo[key] = int(parts[0]) * (
                    1024 if len(parts) > 1 and parts[1] == "kB" else 1
                )
    except OSError:
        pass

    memory_limit = _read_int(Path("/sys/fs/cgroup/memory.max"))
    memory_current = _read_int(Path("/sys/fs/cgroup/memory.current"))

    if memory_limit is None:
        memory_limit = _read_int(
            Path("/sys/fs/cgroup/memory/memory.limit_in_bytes")
        )
        memory_current = _read_int(
            Path("/sys/fs/cgroup/memory/memory.usage_in_bytes")
        )

    cpu_quota = None
    try:
        quota, period = Path("/sys/fs/cgroup/cpu.max").read_text().split()[:2]
        if quota != "max" and int(period) > 0:
            cpu_quota = round(int(quota) / int(period), 3)
    except (OSError, ValueError, IndexError):
        try:
            quota = int(Path(
                "/sys/fs/cgroup/cpu/cpu.cfs_quota_us"
            ).read_text())
            period = int(Path(
                "/sys/fs/cgroup/cpu/cpu.cfs_period_us"
            ).read_text())
            if quota > 0 and period > 0:
                cpu_quota = round(quota / period, 3)
        except (OSError, ValueError):
            pass

    try:
        disk = shutil.disk_usage(Path(__file__).resolve().parent)
        disk_info = {
            "total_bytes": disk.total,
            "used_bytes": disk.used,
            "free_bytes": disk.free
        }
    except OSError:
        disk_info = {
            "total_bytes": None,
            "used_bytes": None,
            "free_bytes": None
        }

    return {
        "cpu_logical_count": os.cpu_count(),
        "cpu_quota_cores": cpu_quota,
        "memory_total_bytes": meminfo.get("MemTotal"),
        "memory_available_bytes": meminfo.get("MemAvailable"),
        "container_memory_limit_bytes": memory_limit,
        "container_memory_current_bytes": memory_current,
        "disk": disk_info,
        "source": "container_proc_cgroup_and_disk_usage",
        "note": "Container limits are preferred over host totals when available."
    }


def model_runtime_status() -> dict[str, Any]:
    return {
        "runtime": {
            "python": platform.python_version(),
            "platform": platform.platform()
        },
        "resources": _runtime_resources(),
        "models": [_row(k, v) for k, v in MODELS.items()],
        "policy": "Offline preflight only: no package installation, network request, model download, or inference. Checkpoint cache hints are not verification.",
        "execution": "paper_only"
    }

def model_preflight(model_id: str, candle_count: int, timeframe: str) -> dict[str, Any]:
    if model_id not in MODELS: raise ValueError(f"model_id must be one of: {', '.join(MODELS)}")
    if candle_count < 0: raise ValueError("candle_count cannot be negative")
    if timeframe not in {"1m","5m","15m","1h"}: raise ValueError("Unsupported timeframe; use 1m, 5m, 15m or 1h")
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
        "execution":"paper_only","disclaimer":"Preflight is not an inference test. A cache-folder hint does not verify checkpoint integrity, provenance, license compliance, or forecast quality."}
