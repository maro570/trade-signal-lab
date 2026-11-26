#!/usr/bin/env python3
"""Trade Signal Lab: safe, resumable preparation-only model setup for Blitz.

This script installs isolated optional dependencies and downloads checkpoints.
It NEVER imports model adapters, runs inference/benchmarks, or places orders.
"""
from __future__ import annotations

import fcntl
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
from datetime import datetime, timezone
from pathlib import Path

APP = Path(os.getenv("TSL_APP_ROOT", "/app"))
BACKEND = APP / "backend"
DATA = Path("/app/data/tsl-ml-runtime")
BASE_PY = DATA / "venv" / "bin" / "python"
ENV_ROOT = DATA / "model-envs"
STATE = DATA / "engine-state"
HF_HOME = Path(os.getenv("HF_HOME", "/app/data/huggingface"))
LOCK = STATE / "nine-engine-preparation.lock"
STATE_JSON = STATE / "nine-engine-preparation.json"
LOG = STATE / "nine-engine-preparation.log"
MIN_FREE = 900 * 1024 * 1024
TORCH_REQUIRED = "2.5.1+cpu"

MODELS = [
    ("chronos_bolt_tiny", "chronos", "amazon/chronos-bolt-tiny", "requirements-ml-chronos2.txt"),
    ("chronos_2", "chronos", "amazon/chronos-2", "requirements-ml-chronos2.txt"),
    ("granite_ttm_r2", "granite", "ibm-granite/granite-timeseries-ttm-r2", "requirements-ml-ttm.txt"),
    ("kronos_mini", "kronos", "NeoQuasar/Kronos-mini", None),
    ("toto_2_22m", "toto", "Datadog/Toto-2.0-22m", "requirements-ml-toto.txt"),
    ("toto_2_4m", "toto", "Datadog/Toto-2.0-4m", "requirements-ml-toto.txt"),
    ("tirex", "tirex", "NX-AI/TiRex", "requirements-ml-tirex.txt"),
    ("time_moe_50m", "time_moe", "Maple728/TimeMoE-50M", "requirements-ml-time-moe.txt"),
    ("sundial_base_128m", "sundial", "thuml/sundial-base-128m", "requirements-ml-sundial.txt"),
]
BLOCKED = {
    "toto_2_22m": ("BLOCKED_METADATA_REVIEW", "Upstream toto-models package metadata previously failed version parsing; no resolver bypass allowed."),
    "toto_2_4m": ("BLOCKED_METADATA_REVIEW", "Shares the Toto environment; package metadata must be repaired and reviewed before installation."),
    "tirex": ("BLOCKED_LICENSE_REVIEW", "NX-AI Community License requires explicit review; checkpoint download withheld."),
    "kronos_mini": ("BLOCKED_DEPENDENCY_REVIEW", "Kronos source may be fetched separately, but dependency installation is withheld pending upstream requirements audit."),
}


def now():
    return datetime.now(timezone.utc).isoformat()


def log(message):
    line = f"[{now()}] {message}"
    print(line, flush=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def save_state(states):
    payload = {"version": "1.0.0", "updated_at": now(), "mode": "PREPARATION_ONLY",
               "inference": False, "trading": False, "torch_required": TORCH_REQUIRED,
               "engines": states}
    STATE.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix="preparation.", suffix=".tmp", dir=STATE)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, STATE_JSON)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def run(args, timeout=1800):
    log("RUN " + " ".join(map(str, args)))
    subprocess.run(list(map(str, args)), check=True, timeout=timeout,
                   env={**os.environ, "PIP_DISABLE_PIP_VERSION_CHECK": "1",
                        "PIP_NO_INPUT": "1", "HF_HOME": str(HF_HOME),
                        "HUGGINGFACE_HUB_CACHE": str(HF_HOME / "hub"),
                        "HF_HUB_DISABLE_TELEMETRY": "1",
                        "TOKENIZERS_PARALLELISM": "false",
                        "OMP_NUM_THREADS": "1", "MKL_NUM_THREADS": "1"})


def checkpoint_ok(path):
    p = Path(path)
    if not p.is_dir():
        return False
    weight_suffixes = (".safetensors", ".bin", ".pt", ".pth")
    return any(x.is_file() and x.stat().st_size > 1024 for x in p.rglob("*")
               if x.name.endswith(weight_suffixes))


def main():
    DATA.mkdir(parents=True, exist_ok=True)
    ENV_ROOT.mkdir(parents=True, exist_ok=True)
    STATE.mkdir(parents=True, exist_ok=True)
    HF_HOME.mkdir(parents=True, exist_ok=True)
    lock_file = LOCK.open("a+")
    try:
        fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        log("Another preparation process holds the OS lock; exiting without changing state.")
        return 20

    if not BASE_PY.is_file() or not os.access(BASE_PY, os.X_OK):
        log(f"FATAL: base Python missing: {BASE_PY}")
        return 2
    probe = subprocess.run([str(BASE_PY), "-c",
        "import torch; print(torch.__version__)"], capture_output=True, text=True)
    torch_version = probe.stdout.strip()
    if probe.returncode or torch_version != TORCH_REQUIRED:
        log(f"FATAL: protected base torch must be {TORCH_REQUIRED}; found {torch_version or 'missing'}. No installs started.")
        return 3
    if not (BACKEND / "requirements-ml-time-moe.txt").is_file():
        log(f"FATAL: expected deployed backend directory/files not found under {BACKEND}")
        return 4

    os.environ["HF_HOME"] = str(HF_HOME)
    os.environ["HUGGINGFACE_HUB_CACHE"] = str(HF_HOME / "hub")
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    states = {}
    if STATE_JSON.is_file():
        try:
            old = json.loads(STATE_JSON.read_text(encoding="utf-8"))
            states.update(old.get("engines", {}))
        except Exception:
            log("Previous JSON state unreadable; starting a fresh report without deleting files.")
    log("TRADE SIGNAL LAB — NINE ENGINE PREPARATION ONLY")
    log(f"Python={sys.version.split()[0]} torch={torch_version} disk_free={shutil.disk_usage(DATA).free}")
    log("No inference, benchmark, signal generation, paper orders, or live orders will run.")

    for engine, env_name, model_id, req_name in MODELS:
        if engine in BLOCKED:
            status, reason = BLOCKED[engine]
            states[engine] = {"status": status, "detail": reason, "updated_at": now()}
            log(f"{engine}: {status} — {reason}")
            save_state(states)
            continue

        env_dir = ENV_ROOT / env_name
        env_py = env_dir / "bin" / "python"
        try:
            if shutil.disk_usage(DATA).free < MIN_FREE:
                raise RuntimeError("Less than 900 MiB free disk; deferred safely.")
            if not env_py.is_file():
                run([BASE_PY, "-m", "venv", "--system-site-packages", env_dir], timeout=300)
            check = subprocess.run([str(env_py), "-c",
                "import torch; print(torch.__version__)"], capture_output=True, text=True)
            if check.returncode or check.stdout.strip() != TORCH_REQUIRED:
                raise RuntimeError("Isolated environment does not inherit the protected base PyTorch.")
            if req_name:
                req = BACKEND / req_name
                if not req.is_file():
                    raise RuntimeError(f"Requirements file missing: {req}")
                # Install into this engine's isolated venv only. Never use --no-deps.
                stamp = STATE / f"{env_name}.requirements.sha256"
                import hashlib
                digest = hashlib.sha256(req.read_bytes()).hexdigest()
                if not stamp.is_file() or stamp.read_text().strip() != digest:
                    run([env_py, "-m", "pip", "install", "--disable-pip-version-check",
                         "--no-input", "--upgrade-strategy", "only-if-needed", "-r", req], timeout=2400)
                    stamp.write_text(digest, encoding="ascii")
                # Ensure pip did not replace the inherited Torch.
                check = subprocess.run([str(env_py), "-c",
                    "import torch; print(torch.__version__)"], capture_output=True, text=True)
                if check.returncode or check.stdout.strip() != TORCH_REQUIRED:
                    raise RuntimeError("Torch version changed or became unavailable; stopping this engine.")
            # Download through the isolated environment; do not assume the base venv's hub version.
            downloader = "from huggingface_hub import snapshot_download; print(snapshot_download(repo_id=" + repr(model_id) + ", cache_dir=" + repr(str(HF_HOME / "hub")) + ", resume_download=True))"
            downloaded = subprocess.run([str(env_py), "-c", downloader], capture_output=True, text=True,
                                        check=True, timeout=3600,
                                        env={**os.environ, "HF_HOME": str(HF_HOME),
                                             "HUGGINGFACE_HUB_CACHE": str(HF_HOME / "hub"),
                                             "HF_HUB_DISABLE_TELEMETRY": "1"})
            target = downloaded.stdout.strip().splitlines()[-1]
            if not checkpoint_ok(target):
                raise RuntimeError(f"Downloaded snapshot has no recognized non-empty weight file: {target}")
            states[engine] = {"status": "PREPARED", "model_id": model_id,
                              "snapshot_path": str(target), "environment": str(env_dir),
                              "detail": "Dependencies installed (where applicable); checkpoint files verified; no inference run.",
                              "updated_at": now()}
            log(f"{engine}: PREPARED — checkpoint verified at {target}")
        except Exception as exc:
            states[engine] = {"status": "FAILED_OR_DEFERRED",
                              "model_id": model_id, "detail": f"{type(exc).__name__}: {exc}",
                              "updated_at": now()}
            log(f"{engine}: FAILED_OR_DEFERRED — {type(exc).__name__}: {exc}")
        save_state(states)

    prepared = sum(1 for x in states.values() if x.get("status") == "PREPARED")
    log(f"PREPARATION FINISHED: {prepared}/9 verified prepared.")
    log("Blocked engines require separate dependency/license review; they were not falsely marked ready.")
    log(f"State JSON: {STATE_JSON}")
    log(f"Log: {LOG}")
    log("No inference or trading was performed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
