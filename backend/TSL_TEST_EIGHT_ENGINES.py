#!/usr/bin/env python3
"""Trade Signal Lab: offline, local-checkpoint inference validation for 8 engines.
Run only on Blitz. Sequential child processes; no installs, downloads, broker calls,
live trading, model-file mutation, or changes to the protected base Torch runtime.
"""
from __future__ import annotations
import os, sys, json, time, fcntl, shutil, subprocess, traceback
from pathlib import Path
from datetime import datetime, timezone

ROOT = Path("/app/data/tsl-ml-runtime")
STATE = ROOT / "engine-state"
MANIFEST = STATE / "prepared-engines.json"
REPORT = STATE / "eight-engine-inference-test.json"
LOG = STATE / "eight-engine-inference-test.log"
LOCK = STATE / "eight-engine-inference-test.lock"
MODELS = Path("/app/data/models")
EXPECTED_TORCH = "2.5.1+cpu"
DISK_RESERVE = 500 * 1024 * 1024
MIN_MEMORY_MB = 450
TIMEOUT = 900
ACTIVE = [
    "chronos_bolt_tiny", "chronos_2", "granite_ttm_r2", "kronos_mini",
    "toto_2_22m", "toto_2_4m", "tirex", "sundial_base_128m",
]

WORKER = r'''
import os, sys, json, math, time, resource
import torch
torch.set_num_threads(1)
torch.set_num_interop_threads(1)
if torch.__version__ != "2.5.1+cpu":
    raise RuntimeError("Protected Torch mismatch: " + torch.__version__)
name, ckpt = sys.argv[1], sys.argv[2]
tokenizer = sys.argv[3] if len(sys.argv) > 3 else ""
source = sys.argv[4] if len(sys.argv) > 4 else ""
n = 512
history = [1.08 + 0.000002*i + 0.00008*math.sin(i/7.0) for i in range(n)]
values = []
started = time.monotonic()

if name == "chronos_bolt_tiny":
    import pandas as pd
    from chronos import BaseChronosPipeline
    pipe = BaseChronosPipeline.from_pretrained(ckpt, device_map="cpu", local_files_only=True)
    df = pd.DataFrame({"item_id":["TSL"]*n, "timestamp":pd.date_range("2025-01-01", periods=n, freq="min"), "target":history})
    out = pipe.predict_df(df, prediction_length=3, quantile_levels=[0.1,0.5,0.9], id_column="item_id", timestamp_column="timestamp", target="target")
    numeric = out.select_dtypes(include="number")
    if numeric.empty or len(numeric) < 3: raise RuntimeError("Chronos-Bolt returned no complete numeric forecast")
    cols = [c for c in numeric.columns if "0.5" in str(c) or "median" in str(c).lower()]
    values = numeric[cols[0]].tail(3).tolist() if cols else numeric.tail(3).to_numpy().reshape(-1).tolist()[-3:]
elif name == "chronos_2":
    import pandas as pd
    from chronos import Chronos2Pipeline
    pipe = Chronos2Pipeline.from_pretrained(ckpt, device_map="cpu", local_files_only=True)
    df = pd.DataFrame({"id":["TSL"]*n, "timestamp":pd.date_range("2025-01-01", periods=n, freq="min"), "target":history})
    out = pipe.predict_df(df, prediction_length=3, quantile_levels=[0.1,0.5,0.9], id_column="id", timestamp_column="timestamp", target="target")
    numeric = out.select_dtypes(include="number")
    cols = [c for c in numeric.columns if "0.5" in str(c) or "median" in str(c).lower()]
    values = numeric[cols[0]].tail(3).tolist() if cols else numeric.tail(3).to_numpy().reshape(-1).tolist()[-3:]
elif name == "granite_ttm_r2":
    from tsfm_public.toolkit.get_model import get_model
    model = get_model(model_path=ckpt, model_name="ttm", context_length=512, prediction_length=96, model_revision="512-96-r2", local_files_only=True).to("cpu").eval()
    mean = sum(history)/len(history)
    scale = (sum((x-mean)**2 for x in history)/len(history))**0.5
    if scale <= 1e-12: raise RuntimeError("Synthetic input unexpectedly constant")
    x = torch.tensor([[(v-mean)/scale] for v in history], dtype=torch.float32).unsqueeze(0)
    with torch.inference_mode():
        out = model(past_values=x, past_observed_mask=torch.ones_like(x,dtype=torch.bool), return_dict=True)
    pred = out.prediction_outputs if hasattr(out,"prediction_outputs") else out[0]
    values = (pred.detach().float().cpu().reshape(-1)[:3]*scale+mean).tolist()
elif name == "kronos_mini":
    import pandas as pd
    sys.path.insert(0, source)
    from model import Kronos, KronosTokenizer, KronosPredictor
    tok = KronosTokenizer.from_pretrained(tokenizer, local_files_only=True)
    net = Kronos.from_pretrained(ckpt, local_files_only=True).to("cpu").eval()
    predictor = KronosPredictor(net, tok, device="cpu", max_context=512)
    close = history[-96:]
    frame = pd.DataFrame({"open":close,"high":[x+0.0002 for x in close],"low":[x-0.0002 for x in close],"close":close,"volume":[100.0]*len(close)})
    xt = pd.Series(pd.date_range("2025-01-01", periods=len(close), freq="min"))
    yt = pd.Series(pd.date_range(xt.iloc[-1]+pd.Timedelta(minutes=1), periods=3, freq="min"))
    out = predictor.predict(df=frame, x_timestamp=xt, y_timestamp=yt, pred_len=3, T=1.0, top_p=0.9, sample_count=1)
    values = out["close"].tail(3).tolist()
elif name in ("toto_2_22m","toto_2_4m"):
    from toto2 import Toto2Model
    model = Toto2Model.from_pretrained(ckpt, local_files_only=True).to("cpu").eval()
    target = torch.tensor([history], dtype=torch.float32).unsqueeze(0)
    mask = torch.ones_like(target, dtype=torch.bool)
    ids = torch.zeros((1,1), dtype=torch.long)
    with torch.inference_mode():
        out = model.forecast({"target":target,"target_mask":mask,"series_ids":ids}, horizon=3, decode_block_size=None, has_missing_values=False)
    values = out[4,0,0,:3].detach().float().cpu().tolist()
elif name == "tirex":
    from tirex.models.tirex import TiRexZero
    checkpoint = os.path.join(ckpt, "model.ckpt")
    if not os.path.isfile(checkpoint): raise FileNotFoundError("TiRex model.ckpt missing in local checkpoint directory")
    model = TiRexZero.from_pretrained(checkpoint, backend="torch", device="cpu").eval()
    context = torch.tensor([history], dtype=torch.float32)
    with torch.inference_mode():
        quantiles, mean = model.forecast(context=context, prediction_length=3, dynamic_padding=True)
    values = mean.detach().float().cpu().reshape(-1)[:3].tolist()
elif name == "sundial_base_128m":
    from transformers import AutoModelForCausalLM
    model = AutoModelForCausalLM.from_pretrained(ckpt, trust_remote_code=True, local_files_only=True).to("cpu").eval()
    mean = sum(history)/len(history)
    scale = (sum((x-mean)**2 for x in history)/len(history))**0.5
    x = torch.tensor([[(v-mean)/scale for v in history]], dtype=torch.float32)
    with torch.inference_mode():
        out = model.generate(x, max_new_tokens=3, num_samples=4)
    sample = out[0]
    future = sample[..., -3:] if sample.ndim > 1 else sample[-3:].unsqueeze(0)
    values = (future.float().mean(dim=0).cpu()*scale+mean).tolist()
else:
    raise ValueError("Unknown engine: " + name)

values = [float(v) for v in values]
if len(values) != 3 or any(not math.isfinite(v) or v <= 0 for v in values):
    raise RuntimeError("Forecast must contain exactly 3 finite positive prices; got " + repr(values))
print(json.dumps({"engine":name,"inference":"PASS","forecast":values,"torch":torch.__version__,"device":"cpu","elapsed_seconds":round(time.monotonic()-started,3),"max_rss_mb":round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1024,1),"broker_orders_sent":False}, allow_nan=False))
'''

def now():
    return datetime.now(timezone.utc).isoformat()

def memory_status():
    limit = current = None
    try:
        a = Path("/sys/fs/cgroup/memory.max").read_text().strip()
        b = Path("/sys/fs/cgroup/memory.current").read_text().strip()
        if a != "max":
            limit, current = int(a), int(b)
    except Exception:
        pass
    available = None
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                available = int(line.split()[1]) // 1024
                break
    except Exception:
        pass
    headroom = max(0, (limit-current)//(1024*1024)) if limit is not None else available
    return {"limit_mb":limit//(1024*1024) if limit is not None else None,
            "current_mb":current//(1024*1024) if current is not None else None,
            "headroom_mb":headroom,"memavailable_mb":available}

def free_disk():
    return shutil.disk_usage("/app/data").free

def save(path, obj):
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)

def log(msg):
    line = f"[{now()}] {msg}"
    print(line, flush=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(line + "\n")

def checkpoint_ok(path, engine):
    p = Path(path)
    if not p.is_dir():
        return False, "Local model directory missing"
    if engine == "tirex":
        return ((p/"model.ckpt").is_file(), "TiRex model.ckpt missing")
    weights = [x for pattern in ("*.safetensors","*.bin","*.pt","*.pth","*.ckpt") for x in p.rglob(pattern) if x.is_file() and x.stat().st_size > 0]
    config = any((p/name).is_file() for name in ("config.json","model_config.json"))
    if not weights or not config:
        return False, f"Checkpoint incomplete (weights={len(weights)}, config={config})"
    return True, "OK"

def main():
    STATE.mkdir(parents=True, exist_ok=True)
    with LOCK.open("a+", encoding="utf-8") as lock_handle:
        try:
            fcntl.flock(lock_handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("Another eight-engine inference test is active; exiting safely.")
            return 20
        if not MANIFEST.is_file():
            print(f"Preparation manifest missing: {MANIFEST}")
            return 2
        manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
        engines = manifest.get("engines", {})
        report = {"script_version":"1.0.0","started_utc":now(),"manifest":str(MANIFEST),
                  "protected_torch_expected":EXPECTED_TORCH,"execution":"CPU / sequential / local-only / paper-only",
                  "downloads_allowed":False,"installations_allowed":False,"broker_orders_sent":False,
                  "live_trading":False,"models":{}}
        base_free = free_disk()
        base_mem = memory_status()
        report["initial_disk_free_bytes"] = base_free
        report["initial_memory"] = base_mem
        if manifest.get("protected_torch") != EXPECTED_TORCH:
            report["fatal"] = "Manifest protected_torch does not match expected version"
            save(REPORT, report)
            return 3
        if base_free < DISK_RESERVE:
            report["fatal"] = f"Disk reserve gate: only {base_free} bytes free"
            save(REPORT, report)
            return 4
        hf_home = manifest.get("hf_cache", "/app/data/hf-cache")
        kronos_source = manifest.get("kronos_source", "/app/data/tsl-ml-runtime/sources/Kronos")
        common_env = os.environ.copy()
        common_env.update({"HF_HOME":hf_home,"HUGGINGFACE_HUB_CACHE":str(Path(hf_home)/"hub"),
            "TRANSFORMERS_CACHE":hf_home,"HF_HUB_OFFLINE":"1","TRANSFORMERS_OFFLINE":"1",
            "HF_DATASETS_OFFLINE":"1","HF_HUB_DISABLE_TELEMETRY":"1","TIREX_NO_CUDA":"1",
            "TOKENIZERS_PARALLELISM":"false","OMP_NUM_THREADS":"1","MKL_NUM_THREADS":"1",
            "OPENBLAS_NUM_THREADS":"1","PYTHONUNBUFFERED":"1"})
        for engine in ACTIVE:
            row = {"status":"PENDING","started_utc":now()}
            report["models"][engine] = row
            spec = engines.get(engine)
            if not isinstance(spec, dict):
                row.update(status="SKIPPED_MANIFEST_ENTRY_MISSING")
                continue
            if spec.get("status") != "PREPARED":
                row.update(status="SKIPPED_NOT_PREPARED", detail=str(spec.get("status")))
                continue
            model_path = spec.get("model_path","")
            ok, reason = checkpoint_ok(model_path, engine)
            row["model_path"] = model_path
            if not ok:
                row.update(status="SKIPPED_CHECKPOINT_INVALID", detail=reason)
                continue
            python = Path(spec.get("python",""))
            if not python.is_file():
                row.update(status="SKIPPED_PYTHON_MISSING", detail=str(python))
                continue
            if engine == "kronos_mini":
                tokenizer = MODELS/"kronos-tokenizer"
                if not tokenizer.is_dir() or not any(tokenizer.rglob("*.json")):
                    row.update(status="SKIPPED_TOKENIZER_MISSING", detail=str(tokenizer))
                    continue
                if not (Path(kronos_source)/"model"/"kronos.py").is_file():
                    row.update(status="SKIPPED_KRONOS_SOURCE_MISSING", detail=str(kronos_source))
                    continue
            mem = memory_status()
            row["memory_before"] = mem
            row["disk_free_before_bytes"] = free_disk()
            if row["disk_free_before_bytes"] < DISK_RESERVE:
                row.update(status="SKIPPED_DISK_RESERVE", detail="Disk reserve reached; remaining engines not started")
                for later in ACTIVE[ACTIVE.index(engine)+1:]:
                    report["models"][later] = {"status":"SKIPPED_DISK_RESERVE"}
                break
            if mem["headroom_mb"] is not None and mem["headroom_mb"] < MIN_MEMORY_MB:
                row.update(status="SKIPPED_LOW_MEMORY", detail=f"Headroom below {MIN_MEMORY_MB} MB; remaining engines not started")
                for later in ACTIVE[ACTIVE.index(engine)+1:]:
                    report["models"][later] = {"status":"SKIPPED_LOW_MEMORY"}
                break
            env = common_env.copy()
            env.update({"TSL_ENGINE":engine,"TSL_MODEL_PATH":str(model_path)})
            start = time.monotonic()
            try:
                cmd = [str(python), "-c", WORKER, engine, str(model_path)]
                if engine == "kronos_mini":
                    cmd += [str(MODELS/"kronos-tokenizer"), str(kronos_source)]
                p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                   timeout=TIMEOUT, env=env, check=False)
                row["elapsed_seconds"] = round(time.monotonic()-start,3)
                row["worker_output_tail"] = p.stdout[-8000:]
                if p.returncode != 0:
                    row.update(status="INFERENCE_FAILED", exit_code=p.returncode)
                else:
                    lines = [line.strip() for line in p.stdout.splitlines() if line.strip().startswith("{") and line.strip().endswith("}")]
                    result = json.loads(lines[-1]) if lines else None
                    if not isinstance(result,dict) or result.get("inference") != "PASS" or result.get("torch") != EXPECTED_TORCH:
                        row.update(status="INVALID_WORKER_RESULT")
                    else:
                        row.update(status="INFERENCE_PASSED", result=result)
            except subprocess.TimeoutExpired as exc:
                output = exc.stdout or ""
                if isinstance(output,bytes): output = output.decode(errors="replace")
                row.update(status="TIMEOUT", elapsed_seconds=round(time.monotonic()-start,3), worker_output_tail=str(output)[-4000:])
            except Exception as exc:
                row.update(status="INFERENCE_FAILED", error=f"{type(exc).__name__}: {exc}")
            row["finished_utc"] = now()
            report["models"][engine] = row
            log(f"{engine}: {row['status']}")
            report["updated_utc"] = now()
            save(REPORT, report)
        report["finished_utc"] = now()
        report["final_disk_free_bytes"] = free_disk()
        report["final_memory"] = memory_status()
        report["summary"] = {status:sum(1 for v in report["models"].values() if v.get("status")==status)
                             for status in sorted({v.get("status","UNKNOWN") for v in report["models"].values()})}
        save(REPORT, report)
        log("Finished. Report: " + str(REPORT))
        print(json.dumps({"report":str(REPORT),"summary":report["summary"],"broker_orders_sent":False},ensure_ascii=False))
        return 0

if __name__ == "__main__":
    raise SystemExit(main())
