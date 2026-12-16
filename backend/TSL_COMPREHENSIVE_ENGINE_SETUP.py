#!/usr/bin/env python3
"""Trade Signal Lab: comprehensive, non-destructive setup audit for 8 engines + 6 strategies.

Run on Blitz only: python /app/backend/TSL_COMPREHENSIVE_ENGINE_SETUP.py
No installs, downloads, deletions, model imports, synthetic candles, historical tests,
broker/API requests, inference, or order execution. Writes only its own JSON/TXT reports.
"""
from __future__ import annotations
import ast, fcntl, importlib.metadata, json, os, shutil, subprocess, sys, time
from datetime import datetime, timezone
from pathlib import Path

APP = Path(os.getenv("TSL_APP_ROOT", "/app")).resolve()
DATA = APP / "data"
RUNTIME = DATA / "tsl-ml-runtime"
ENV_ROOT = RUNTIME / "model-envs"
MODEL_ROOT = DATA / "models"
SOURCE_ROOT = RUNTIME / "sources"
STATE = RUNTIME / "engine-state"
REPORT = STATE / "comprehensive-setup-report.json"
TEXT_REPORT = STATE / "comprehensive-setup-report.txt"
LOCK = STATE / "comprehensive-setup.lock"
EXPECTED_TORCH = "2.5.1+cpu"
MIN_HEADROOM_MB = int(os.getenv("TSL_SETUP_MIN_HEADROOM_MB", "450"))
MIN_DISK_MB = int(os.getenv("TSL_SETUP_MIN_DISK_MB", "500"))
ENGINES = (
    ("chronos_bolt_tiny","chronos","chronos-bolt-tiny",("chronos",)),
    ("chronos_2","chronos","chronos-2",("chronos",)),
    ("granite_ttm_r2","granite","granite-ttm-r2",("tsfm_public",)),
    ("kronos_mini","kronos","kronos-mini",("model","pandas","einops","safetensors")),
    ("toto_2_22m","toto","toto-2.0-22m",("toto2",)),
    ("toto_2_4m","toto","toto-2.0-4m",("toto2",)),
    ("tirex","tirex","tirex",("tirex",)),
    ("flowstate_r1","granite","granite-timeseries-flowstate-v1",("tsfm_public",)),
)
STRATEGIES = (
    "ema_directional_efficiency_trend",
    "donchian_atr_breakout",
    "bollinger_rsi_mean_reversion",
    "macd_roc_momentum",
    "volatility_expansion",
    "liquidity_sweep_reversal",
)

def utc():
    return datetime.now(timezone.utc).isoformat()

def memory_mb():
    try:
        lim = Path("/sys/fs/cgroup/memory.max").read_text().strip()
        cur = int(Path("/sys/fs/cgroup/memory.current").read_text().strip())
        if lim != "max":
            return max(0, (int(lim)-cur)//(1024*1024))
    except Exception:
        pass
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1])//1024
    except Exception:
        pass
    return None

def probe(python, code, extra_path=None):
    env = os.environ.copy()
    env.update({"HF_HUB_OFFLINE":"1","TRANSFORMERS_OFFLINE":"1","HF_DATASETS_OFFLINE":"1",
                "HF_HUB_DISABLE_TELEMETRY":"1","OMP_NUM_THREADS":"1","MKL_NUM_THREADS":"1",
                "OPENBLAS_NUM_THREADS":"1","TOKENIZERS_PARALLELISM":"false","PYTHONDONTWRITEBYTECODE":"1"})
    if extra_path:
        env["PYTHONPATH"] = str(extra_path) + (os.pathsep+env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    p = subprocess.run([str(python),"-c",code],capture_output=True,text=True,timeout=45,env=env)
    if p.returncode:
        raise RuntimeError((p.stdout+p.stderr)[-1800:])
    return p.stdout.strip().splitlines()[-1] if p.stdout.strip() else ""

def checkpoint_check(path, engine):
    if not path.is_dir():
        return {"ok":False,"reason":"checkpoint_directory_missing","weight_files":0}
    if engine == "tirex":
        f = path/"model.ckpt"
        return {"ok":f.is_file() and f.stat().st_size>0,"reason":"" if f.is_file() and f.stat().st_size>0 else "tirex_model_ckpt_missing","weight_files":int(f.is_file())}
    patterns = ("*.safetensors","*.bin","*.pt","*.pth","*.ckpt","*.msgpack")
    weights = [p for pat in patterns for p in path.rglob(pat) if p.is_file() and p.stat().st_size>0]
    config = any((path/n).is_file() and (path/n).stat().st_size>0 for n in ("config.json","model_config.json"))
    incomplete = any(path.rglob("*.incomplete"))
    ok = bool(weights) and config and not incomplete
    return {"ok":ok,"weight_files":len(weights),"config_present":config,"incomplete_markers":bool(incomplete),
            "reason":"" if ok else "checkpoint_weights_config_or_download_integrity_check_failed"}

def save(path, value):
    tmp = path.with_suffix(path.suffix+".tmp")
    tmp.write_text(json.dumps(value,indent=2,ensure_ascii=False)+"\n",encoding="utf-8")
    os.replace(tmp,path)

def main():
    STATE.mkdir(parents=True,exist_ok=True)
    with LOCK.open("a+",encoding="utf-8") as lock:
        try:
            fcntl.flock(lock.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            print("A comprehensive setup audit is already running.")
            return 20
        started = utc()
        report = {"version":"1.0.0","started_utc":started,"app_root":str(APP),
                  "scope":"8 approved CPU engines + 6 strategy families",
                  "policy":{"installs":False,"downloads":False,"deletions":False,"model_imports":False,
                            "synthetic_market_data":False,"historical_data":False,"broker_requests":False,
                            "inference_runs":False,"orders_sent":False,"live_trading_enabled":False},
                  "protected_torch_expected":EXPECTED_TORCH,"engines":{},"strategies":{},"checks":{}}
        try:
            base = RUNTIME/"venv"/"bin"/"python"
            if not base.is_file():
                raise RuntimeError("base_runtime_python_missing:"+str(base))
            report["checks"]["base_torch"] = probe(base,"import importlib.metadata as m; print(m.version('torch'))")
            if report["checks"]["base_torch"] != EXPECTED_TORCH:
                raise RuntimeError("protected_base_torch_mismatch:"+str(report["checks"]["base_torch"]))
            free_disk = shutil.disk_usage(DATA if DATA.exists() else APP).free//(1024*1024)
            headroom = memory_mb()
            report["checks"].update({"disk_free_mb":free_disk,"memory_headroom_mb":headroom,
                "disk_gate_pass":free_disk>=MIN_DISK_MB,
                "memory_gate_pass":headroom is not None and headroom>=MIN_HEADROOM_MB})
            if free_disk < MIN_DISK_MB:
                raise RuntimeError("disk_reserve_below_"+str(MIN_DISK_MB)+"MB")
            if headroom is None or headroom < MIN_HEADROOM_MB:
                raise RuntimeError("memory_headroom_below_"+str(MIN_HEADROOM_MB)+"MB_or_unavailable")

            runtime_file = APP/"backend"/"eight_engine_runtime.py"
            worker_file = APP/"backend"/"eight_engine_worker.py"
            strategy_file = APP/"backend"/"strategy_engine.py"
            fusion_file = APP/"backend"/"decision_fusion.py"
            for path in (runtime_file,worker_file,strategy_file,fusion_file):
                if not path.is_file():
                    raise RuntimeError("required_backend_file_missing:"+str(path))
            runtime_ast = ast.parse(runtime_file.read_text(encoding="utf-8"))
            worker_source = worker_file.read_text(encoding="utf-8")
            worker_ast = ast.parse(worker_source)
            strategy_ast = ast.parse(strategy_file.read_text(encoding="utf-8"))
            fusion_ast = ast.parse(fusion_file.read_text(encoding="utf-8"))
            report["checks"]["backend_python_syntax"] = "PASS"
            backend = APP/"backend"
            strategy_code = ("import json,strategy_engine as s,decision_fusion as f,eight_engine_runtime as r; "
                "print(json.dumps({'strategies':list(s.STRATEGIES),'runtime_engines':[x[0] for x in r.ENGINE_SPECS],"
                "'fusion_engines':sorted(f.APPROVED_ENGINE_IDS)}))")
            contract = json.loads(probe(base,strategy_code,backend))
            report["strategies"] = {"expected":list(STRATEGIES),"actual":contract["strategies"],
                "count":len(contract["strategies"]),"status":"PASS" if tuple(contract["strategies"])==STRATEGIES else "FAIL",
                "mode":"static module contract only; no candle data evaluated"}
            expected_ids = [x[0] for x in ENGINES]
            if contract["strategies"] != list(STRATEGIES):
                raise RuntimeError("six_strategy_contract_mismatch")
            if contract["runtime_engines"] != expected_ids or contract["fusion_engines"] != sorted(expected_ids):
                raise RuntimeError("engine_runtime_worker_fusion_inventory_mismatch")
            worker_dispatch = all(("\"" + engine_id + "\"") in worker_source for engine_id in expected_ids)
            report["checks"]["worker_dispatch_inventory"] = "PASS" if worker_dispatch else "FAIL"
            if not worker_dispatch:
                raise RuntimeError("worker_dispatch_missing_one_or_more_approved_engines")
            report["checks"]["runtime_worker_fusion_inventory"] = "PASS"

            manifest_path = STATE/"eight-engine-manifest.json"
            manifest = None
            if manifest_path.is_file():
                try: manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                except Exception as exc: report["checks"]["existing_manifest"] = "INVALID:"+str(exc)
            else:
                report["checks"]["existing_manifest"] = "NOT_FOUND (filesystem audit continues)"
            source = SOURCE_ROOT/"Kronos"
            for engine,env_name,folder,modules in ENGINES:
                env_python = ENV_ROOT/env_name/"bin"/"python"
                checkpoint = MODEL_ROOT/folder
                row = {"environment":str(env_python.parent.parent),"checkpoint":str(checkpoint)}
                try:
                    if not env_python.is_file():
                        raise RuntimeError("environment_python_missing")
                    torch_version = probe(env_python,"import importlib.metadata as m; print(m.version('torch'))")
                    row["torch"] = torch_version
                    if torch_version != EXPECTED_TORCH:
                        raise RuntimeError("protected_torch_mismatch:"+torch_version)
                    extra = source if engine=="kronos_mini" else None
                    code = "import importlib.util,json; names="+repr(list(modules))+"; print(json.dumps({n:bool(importlib.util.find_spec(n)) for n in names}))"
                    module_state = json.loads(probe(env_python,code,extra))
                    row["modules"] = module_state
                    missing = [n for n,v in module_state.items() if not v]
                    if missing:
                        raise RuntimeError("missing_modules:"+",".join(missing))
                    if engine=="kronos_mini":
                        if not all((source/"model"/n).is_file() for n in ("kronos.py","module.py")):
                            raise RuntimeError("kronos_source_tree_incomplete")
                        tok = MODEL_ROOT/"kronos-tokenizer"
                        if not tok.is_dir() or not any(tok.rglob("*.json")):
                            raise RuntimeError("kronos_tokenizer_missing")
                        row["tokenizer"] = "PRESENT"
                    row["checkpoint"] = checkpoint_check(checkpoint,engine)
                    if not row["checkpoint"]["ok"]:
                        raise RuntimeError(row["checkpoint"]["reason"])
                    if manifest is not None:
                        entry = manifest.get("engines",{}).get(engine,{})
                        row["manifest_status"] = entry.get("status","MISSING_ENTRY")
                        row["manifest_paths_match"] = (entry.get("environment")==str(env_python.parent.parent)
                            and entry.get("checkpoint")==str(checkpoint))
                        if row["manifest_status"] not in ("READY_ARTIFACTS_PRESENT","READY") or not row["manifest_paths_match"]:
                            raise RuntimeError("official_manifest_entry_missing_not_ready_or_path_mismatch")
                    row["status"] = "ARTIFACTS_AND_RUNTIME_READY_INFERENCE_UNVERIFIED"
                except Exception as exc:
                    row["status"] = "NOT_READY"
                    row["error"] = type(exc).__name__+": "+str(exc)[:1000]
                report["engines"][engine] = row

            ready = sum(1 for x in report["engines"].values() if x["status"]=="ARTIFACTS_AND_RUNTIME_READY_INFERENCE_UNVERIFIED")
            expected_engines = len(ENGINES)
            report["summary"] = {"engines_ready":ready,"engines_expected":expected_engines,
                "engines_not_ready":expected_engines-ready,
                "strategies_ready":report["strategies"]["status"]=="PASS",
                "overall_status":"SETUP_READY_INFERENCE_NOT_RUN" if ready==expected_engines else "SETUP_INCOMPLETE"}
            report["finished_utc"] = utc()
            save(REPORT,report)
            lines = ["TRADE SIGNAL LAB — COMPREHENSIVE ENGINE / STRATEGY SETUP",
                "Started: "+started,"Finished: "+report["finished_utc"],
                "Engine artifacts/runtime: "+str(ready)+"/"+str(len(ENGINES)),
                "Strategy contract: "+report["strategies"]["status"]+" (6/6)",
                "Overall: "+report["summary"]["overall_status"],""]
            lines += [k+": "+v["status"]+((" — "+v["error"]) if v.get("error") else "") for k,v in report["engines"].items()]
            lines += ["","Report: "+str(REPORT),
                "Inference: NOT RUN (requires a fresh live Exness candle snapshot)",
                "Historical/synthetic candles, downloads, installs, broker requests, orders: NONE"]
            TEXT_REPORT.write_text("\n".join(lines)+"\n",encoding="utf-8")
            print("\n".join(lines),flush=True)
            return 0 if ready==len(ENGINES) and report["strategies"]["status"]=="PASS" else 2
        except Exception as exc:
            report["fatal_error"] = type(exc).__name__+": "+str(exc)[:1500]
            report["finished_utc"] = utc()
            save(REPORT,report)
            print("SETUP AUDIT FAILED: "+report["fatal_error"],flush=True)
            return 10
        finally:
            fcntl.flock(lock.fileno(),fcntl.LOCK_UN)

if __name__=="__main__":
    raise SystemExit(main())
