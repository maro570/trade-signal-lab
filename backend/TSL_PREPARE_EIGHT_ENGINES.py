#!/usr/bin/env python3
"""Trade Signal Lab: safe eight-engine readiness preparation.

Run on Blitz only. This script is intentionally non-destructive:
- never installs packages or downloads model files;
- never deletes or overwrites model weights/environments;
- never imports model runtimes or runs inference;
- never sends broker requests or trades.
It verifies the eight agreed engines and writes only its own report/manifest.
"""
from __future__ import annotations

import fcntl
import importlib.util
import json
import os
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

APP = Path("/app")
DATA = APP / "data"
RUNTIME = DATA / "tsl-ml-runtime"
STATE = RUNTIME / "engine-state"
ENV_ROOT = RUNTIME / "model-envs"
MODEL_ROOT = DATA / "models"
SOURCE_ROOT = RUNTIME / "sources"
BASE_PYTHON = RUNTIME / "venv" / "bin" / "python"
TORCH_EXPECTED = "2.5.1+cpu"
SCRIPT_VERSION = "1.0.0"
LOCK = STATE / "eight-engine-readiness.lock"
REPORT_JSON = STATE / "eight-engine-readiness.json"
REPORT_TXT = STATE / "eight-engine-readiness.txt"
MANIFEST = STATE / "eight-engine-manifest.json"

ENGINES = [
    {"id": "chronos_bolt_tiny", "env": "chronos", "folder": "chronos-bolt-tiny", "modules": ["chronos", "pandas", "huggingface_hub"]},
    {"id": "chronos_2", "env": "chronos", "folder": "chronos-2", "module": "chronos"},
    {"id": "granite_ttm_r2", "env": "granite", "folder": "granite-ttm-r2", "modules": ["tsfm_public", "transformers", "huggingface_hub"]},
    {"id": "kronos_mini", "env": "kronos", "folder": "kronos-mini", "modules": ["model", "torch", "pandas", "einops", "huggingface_hub", "safetensors"], "source": "Kronos"},
    {"id": "toto_2_22m", "env": "toto", "folder": "toto-2.0-22m", "modules": ["toto2", "huggingface_hub"]},
    {"id": "toto_2_4m", "env": "toto", "folder": "toto-2.0-4m", "module": "toto2"},
    {"id": "tirex", "env": "tirex", "folder": "tirex", "modules": ["tirex", "huggingface_hub"], "allow_no_config": True},
    {"id": "flowstate_r1", "env": "granite", "folder": "granite-timeseries-flowstate-v1", "modules": ["tsfm_public", "huggingface_hub"]},
]

def utc_now():
    return datetime.now(timezone.utc).isoformat()

def run_probe(python: Path, code: str, extra_path: Path | None = None):
    import subprocess
    env = os.environ.copy()
    env.update({"OMP_NUM_THREADS": "1", "MKL_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1"})
    if extra_path:
        prior = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = str(extra_path) + (os.pathsep + prior if prior else "")
    proc = subprocess.run([str(python), "-c", code], stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True, timeout=90, env=env)
    if proc.returncode:
        raise RuntimeError(proc.stdout[-2500:])
    return proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else ""

def checkpoint_status(folder: Path, allow_no_config: bool):
    if not folder.is_dir():
        return {"ok": False, "reason": "checkpoint directory missing", "weight_files": 0}
    patterns = ("*.safetensors", "*.bin", "*.pt", "*.pth", "*.ckpt")
    weights = [p for pattern in patterns for p in folder.rglob(pattern)
               if p.is_file() and p.stat().st_size > 0]
    config = any((folder / name).is_file() and (folder / name).stat().st_size > 0
                 for name in ("config.json", "model_config.json"))
    if allow_no_config and (folder / "model.ckpt").is_file():
        config = True
    incomplete = any(folder.rglob("*.incomplete"))
    ok = bool(weights) and config and not incomplete
    return {"ok": ok, "weight_files": len(weights), "config_present": config,
            "incomplete_files_present": incomplete,
            "reason": "" if ok else "weights/config missing or incomplete download markers present"}

def main():
    STATE.mkdir(parents=True, exist_ok=True)
    with LOCK.open("a+", encoding="utf-8") as lock_handle:
        try:
            fcntl.flock(lock_handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("Another eight-engine readiness run is active; exiting safely.")
            return 20

        started = utc_now()
        report = {
            "application": "Trade Signal Lab",
            "script_version": SCRIPT_VERSION,
            "started_utc": started,
            "updated_utc": None,
            "scope": "eight agreed engines; Exness project",
            "python": sys.version,
            "protected_torch_expected": TORCH_EXPECTED,
            "engines": {},
            "excluded": {
                "moirai_2_r_small": "excluded by agreed compatibility/resource decision; retained files are untouched",
                "timesfm": "excluded by agreed resource decision",
            },
            "actions": {"package_installs": 0, "downloads": 0, "deletions": 0,
                        "model_imports": 0, "inference_runs": 0, "broker_requests": 0,
                        "orders_sent": 0},
        }
        try:
            if not BASE_PYTHON.is_file():
                raise RuntimeError(f"Base runtime Python missing: {BASE_PYTHON}")
            base_torch = run_probe(BASE_PYTHON, "import torch; print(torch.__version__)")
            report["base_torch"] = base_torch
            if base_torch != TORCH_EXPECTED:
                raise RuntimeError(f"Protected base Torch mismatch: expected {TORCH_EXPECTED}, found {base_torch}")

            for spec in ENGINES:
                env_python = ENV_ROOT / spec["env"] / "bin" / "python"
                checkpoint = MODEL_ROOT / spec["folder"]
                source = SOURCE_ROOT / spec["source"] if spec.get("source") else None
                row = {"environment": str(env_python.parent.parent),
                       "checkpoint": str(checkpoint),
                       "modules": spec.get("modules", [spec["module"]] if "module" in spec else [])}
                try:
                    if not env_python.is_file():
                        raise RuntimeError(f"environment Python missing: {env_python}")
                    torch_version = run_probe(env_python, "import torch; print(torch.__version__)")
                    row["torch"] = torch_version
                    if torch_version != TORCH_EXPECTED:
                        raise RuntimeError(f"protected Torch mismatch: {torch_version}")
                    modules = spec["modules"]
                    code = ("import importlib.util,json; mods=" + repr(modules) +
                            "; print(json.dumps({m:bool(importlib.util.find_spec(m)) for m in mods}))")
                    module_state = json.loads(run_probe(env_python, code, source))
                    row["module_status"] = module_state
                    missing_modules = [name for name, present in module_state.items() if not present]
                    if missing_modules:
                        raise RuntimeError("required modules unavailable: " + ", ".join(missing_modules))
                    if source:
                        required = [source / "model" / "kronos.py",
                                    source / "model" / "module.py",
                                    source / "requirements.txt"]
                        missing = [str(p) for p in required if not p.is_file()]
                        row["source_files_missing"] = missing
                        if missing:
                            raise RuntimeError("Kronos source incomplete: " + ", ".join(missing))
                    weights = checkpoint_status(checkpoint, spec.get("allow_no_config", False))
                    row["checkpoint_status"] = weights
                    if not weights["ok"]:
                        raise RuntimeError(weights["reason"])
                    if spec["id"] == "kronos_mini":
                        tokenizer_dir = MODEL_ROOT / "kronos-tokenizer"
                        tokenizer_files = [tokenizer_dir / name for name in
                                           ("tokenizer.json", "tokenizer_config.json", "vocab.json")]
                        tokenizer_present = any(path.is_file() and path.stat().st_size > 0
                                                for path in tokenizer_files)
                        row["tokenizer_status"] = {"ok": tokenizer_present,
                                                   "path": str(tokenizer_dir)}
                        if not tokenizer_present:
                            raise RuntimeError("Kronos tokenizer files are missing")
                    row["status"] = "READY_ARTIFACTS_PRESENT"
                except Exception as exc:
                    row["status"] = "NOT_READY"
                    row["error"] = f"{type(exc).__name__}: {exc}"
                report["engines"][spec["id"]] = row

            ready = sum(1 for row in report["engines"].values()
                        if row["status"] == "READY_ARTIFACTS_PRESENT")
            report["summary"] = {"ready": ready, "total": len(ENGINES),
                                 "not_ready": len(ENGINES) - ready,
                                 "status": "READY" if ready == len(ENGINES) else "NEEDS_ATTENTION"}
            report["updated_utc"] = utc_now()

            manifest = {
                "version": 1, "script_version": SCRIPT_VERSION,
                "created_utc": report["updated_utc"], "device": "cpu",
                "protected_torch": TORCH_EXPECTED,
                "engines": {key: {"status": value["status"],
                                  "environment": value["environment"],
                                  "checkpoint": value["checkpoint"]}
                            for key, value in report["engines"].items()},
                "inference_enabled_by_this_script": False,
                "live_trading_enabled_by_this_script": False,
            }
            for path, data in ((REPORT_JSON, report), (MANIFEST, manifest)):
                temp = path.with_suffix(path.suffix + ".tmp")
                temp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
                os.replace(temp, path)
            lines = ["TRADE SIGNAL LAB — EIGHT ENGINE READINESS",
                     f"Started: {started}", f"Updated: {report['updated_utc']}",
                     f"Summary: {ready}/{len(ENGINES)} READY", ""]
            lines.extend(f"{key}: {value['status']}" +
                         (f" — {value['error']}" if value.get("error") else "")
                         for key, value in report["engines"].items())
            lines += ["", f"JSON report: {REPORT_JSON}", f"Manifest: {MANIFEST}",
                      "Downloads/installs/deletions/inference/trading: NONE"]
            REPORT_TXT.write_text("\n".join(lines) + "\n", encoding="utf-8")
            print("\n".join(lines), flush=True)
            return 0 if ready == len(ENGINES) else 2
        except Exception as exc:
            report["fatal_error"] = f"{type(exc).__name__}: {exc}"
            report["updated_utc"] = utc_now()
            temp = REPORT_JSON.with_suffix(".json.tmp")
            temp.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            os.replace(temp, REPORT_JSON)
            print(f"FATAL: {report['fatal_error']}", flush=True)
            return 10
        finally:
            fcntl.flock(lock_handle.fileno(), fcntl.LOCK_UN)

if __name__ == "__main__":
    raise SystemExit(main())
