#!/usr/bin/env python3
"""Read-only Trade Signal Lab audit for the nine-engine Blitz runtime.

No installs, downloads, model imports, inference, broker requests, or file writes.
"""
from __future__ import annotations
import os, sys, json, platform, pathlib, shutil, re
from datetime import datetime, timezone

APP_CANDIDATES = [pathlib.Path(os.getenv("TSL_APP_ROOT", "/app")), pathlib.Path.cwd()]
DATA = pathlib.Path(os.getenv("TSL_DATA_ROOT", "/app/data"))
RUNTIME = DATA / "tsl-ml-runtime"
ENV_ROOT = RUNTIME / "model-envs"
MODEL_ROOT = DATA / "models"
HF_ROOT = pathlib.Path(os.getenv("HF_HOME", str(DATA / "hf-cache")))
HUB_ROOT = HF_ROOT / "hub"
WEIGHT_SUFFIXES = {".safetensors", ".bin", ".pt", ".pth", ".ckpt", ".msgpack"}

# Mirrors TSL_PREPARE_NINE_ENGINES.py: nine model artifacts across seven isolated envs.
ENGINES = [
    {"key":"chronos_bolt_tiny","env":"chronos","model":"amazon/chronos-bolt-tiny","folder":"chronos-bolt-tiny","dists":["chronos-forecasting","pandas","huggingface-hub"]},
    {"key":"chronos_2","env":"chronos","model":"amazon/chronos-2","folder":"chronos-2","dists":["chronos-forecasting","pandas","huggingface-hub"]},
    {"key":"granite_ttm_r2","env":"granite","model":"ibm-granite/granite-timeseries-ttm-r2","folder":"granite-ttm-r2","dists":["granite-tsfm","transformers","huggingface-hub"]},
    {"key":"kronos_mini","env":"kronos","model":"NeoQuasar/Kronos-mini","folder":"kronos-mini","dists":["torch","pandas","einops","huggingface-hub","safetensors"],"tokenizer":"NeoQuasar/Kronos-Tokenizer-2k","tokenizer_folder":"kronos-tokenizer"},
    {"key":"toto_2_22m","env":"toto","model":"Datadog/Toto-2.0-22m","folder":"toto-2.0-22m","dists":["toto-models","huggingface-hub"]},
    {"key":"toto_2_4m","env":"toto","model":"Datadog/Toto-2.0-4m","folder":"toto-2.0-4m","dists":["toto-models","huggingface-hub"]},
    {"key":"tirex","env":"tirex","model":"NX-AI/TiRex","folder":"tirex","dists":["tirex-ts","huggingface-hub"]},
    {"key":"moirai_2_r_small","env":"moirai","model":"Salesforce/moirai-2.0-R-small","folder":"moirai-2.0-r-small","dists":["uni2ts","gluonts","huggingface-hub"]},
    {"key":"sundial_base_128m","env":"sundial","model":"thuml/sundial-base-128m","folder":"sundial-base-128m","dists":["transformers","huggingface-hub"]},
]

def emit(key, value):
    print(f"{key}: {value}")

def read_text(path, limit=12000):
    try:
        return pathlib.Path(path).read_text(errors="replace")[:limit]
    except Exception:
        return ""

def normalized(name):
    return re.sub(r"[-_.]+", "-", name).lower()

def distributions(site):
    found = set()
    if not site.is_dir():
        return found
    for p in list(site.glob("*.dist-info")) + list(site.glob("*.egg-info")):
        name = p.name.rsplit(".", 1)[0]
        name = re.sub(r"-[0-9][^-]*$", "", name)
        found.add(normalized(name))
    return found

def environment_sites(env):
    p = pathlib.Path(env)
    return list(p.glob("lib/python*/site-packages")) + list(p.glob("Lib/site-packages"))

def env_distributions(env):
    result = set()
    for site in environment_sites(env):
        result |= distributions(site)
    cfg = read_text(pathlib.Path(env) / "pyvenv.cfg", 2000)
    if "include-system-site-packages = true" in cfg.lower():
        for pattern in ("/usr/local/lib/python*/site-packages", "/usr/lib/python*/site-packages", "/opt/venv/lib/python*/site-packages"):
            for site in pathlib.Path("/").glob(pattern.lstrip("/")):
                result |= distributions(site)
    return result

def find_envs():
    candidates = []
    if ENV_ROOT.is_dir():
        candidates.extend(p for p in ENV_ROOT.iterdir() if (p / "pyvenv.cfg").is_file())
    return {p.name: p for p in candidates}

def weight_report(folder, model_id):
    candidates = [MODEL_ROOT / folder, HUB_ROOT / ("models--" + model_id.replace("/", "--"))]
    for base in candidates:
        if not base.is_dir():
            continue
        hits = []
        scanned = 0
        try:
            for root, dirs, files in os.walk(base):
                scanned += 1
                if scanned > 1200:
                    break
                dirs[:] = dirs[:60]
                for filename in files:
                    if pathlib.Path(filename).suffix.lower() in WEIGHT_SUFFIXES:
                        hits.append(str(pathlib.Path(root) / filename))
                        if len(hits) >= 4:
                            return f"PRESENT ({len(hits)}+ weight files); " + "; ".join(hits[:3])
        except Exception as exc:
            return f"SCAN_ERROR={type(exc).__name__}"
        if hits:
            return "PRESENT; " + "; ".join(hits[:3])
        return f"DIRECTORY_PRESENT_BUT_NO_RECOGNIZED_WEIGHTS={base}"
    return "MISSING from both /app/data/models and HF_HOME/hub"

def memory_value(paths):
    for path in paths:
        value = read_text(path, 100).strip()
        if value and value != "max":
            try:
                return int(value)
            except ValueError:
                pass
    return None

def main():
    print("=== TRADE SIGNAL LAB: READ-ONLY NINE-ENGINE AUDIT ===")
    emit("timestamp_utc", datetime.now(timezone.utc).isoformat())
    emit("python", sys.version.replace("\n", " "))
    emit("platform", platform.platform())
    emit("cwd", pathlib.Path.cwd())
    app = next((p for p in APP_CANDIDATES if (p / "backend" / "main.py").is_file()), None)
    if app is None and pathlib.Path.cwd().name == "backend" and (pathlib.Path.cwd() / "main.py").is_file():
        app = pathlib.Path.cwd().parent
    emit("app_root", app or "NOT_FOUND")
    if app:
        emit("backend_main_py", (app / "backend" / "main.py").is_file())
        emit("prepare_script", (app / "backend" / "TSL_PREPARE_NINE_ENGINES.py").is_file())
        emit("audit_script", (app / "backend" / "TSL_READONLY_AUDIT.py").is_file())
        emit("git_head", read_text(app / ".git" / "HEAD", 300).strip() or "not_available")
    emit("runtime_root", f"{RUNTIME} exists={RUNTIME.is_dir()}")
    emit("model_root", f"{MODEL_ROOT} exists={MODEL_ROOT.is_dir()}")
    emit("hf_home", f"{HF_ROOT} exists={HF_ROOT.is_dir()}")
    try:
        disk = shutil.disk_usage(DATA if DATA.exists() else "/app")
        emit("disk_total_bytes", disk.total)
        emit("disk_free_bytes", disk.free)
    except Exception as exc:
        emit("disk_usage", f"UNAVAILABLE={type(exc).__name__}")
    mem_total = mem_available = None
    for line in read_text("/proc/meminfo", 10000).splitlines():
        if line.startswith("MemTotal:"): mem_total = line
        if line.startswith("MemAvailable:"): mem_available = line
    emit("proc_mem_total", mem_total or "unavailable")
    emit("proc_mem_available", mem_available or "unavailable")
    limit = memory_value(["/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory/memory.limit_in_bytes"])
    current = memory_value(["/sys/fs/cgroup/memory.current", "/sys/fs/cgroup/memory/memory.usage_in_bytes"])
    emit("cgroup_memory_limit_bytes", limit if limit is not None else "unavailable")
    emit("cgroup_memory_current_bytes", current if current is not None else "unavailable")
    emit("cgroup_memory_headroom_bytes", limit-current if limit is not None and current is not None else "unavailable")
    envs = find_envs()
    emit("isolated_environment_count", len(envs))
    for name, path in sorted(envs.items()):
        py = path / "bin" / "python"
        emit("environment_" + name, f"path={path}; python_exists={py.is_file()}")
    for spec in ENGINES:
        print(f"--- ENGINE {spec['key']} ---")
        env = envs.get(spec["env"])
        if env is None:
            emit("environment", f"MISSING: {ENV_ROOT / spec['env']}")
            installed = set()
        else:
            installed = env_distributions(env)
            missing = [m for m in spec["dists"] if normalized(m) not in installed]
            emit("environment", str(env))
            emit("required_distributions", ", ".join(spec["dists"]))
            emit("missing_distributions", ", ".join(missing) if missing else "none_detected")
        emit("checkpoint", weight_report(spec["folder"], spec["model"]))
        if "tokenizer" in spec:
            emit("tokenizer_checkpoint", weight_report(spec["tokenizer_folder"], spec["tokenizer"]))
    manifest = RUNTIME / "engine-state" / "prepared-engines.json"
    emit("preparation_manifest", f"{manifest} exists={manifest.is_file()}")
    if manifest.is_file():
        emit("preparation_manifest_content", read_text(manifest, 8000).replace("\n", " "))
    state = RUNTIME / "engine-state"
    if state.is_dir():
        for p in sorted(state.glob("*.state")):
            emit("state_" + p.name, read_text(p, 1200).strip().replace("\n", " | "))
    logs = RUNTIME / "engine-logs"
    if logs.is_dir():
        for p in sorted(logs.glob("*.log")):
            try: emit("log_" + p.name, f"bytes={p.stat().st_size}; mtime_utc={datetime.fromtimestamp(p.stat().st_mtime, timezone.utc).isoformat()}")
            except Exception: pass
    print("=== AUDIT END ===")
    print("READ_ONLY=true | INSTALLS=0 | DOWNLOADS=0 | FILE_WRITES=0 | MODEL_IMPORTS=0 | INFERENCE_RUNS=0 | BROKER_ORDERS=0")

if __name__ == "__main__":
    main()
