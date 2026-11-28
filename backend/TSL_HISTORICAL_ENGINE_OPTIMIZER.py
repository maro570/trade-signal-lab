#!/usr/bin/env python3
"""Historical, cost-aware optimizer for the eight prepared TSL engines.
Run on Blitz only. Writes versioned research settings; never enables live trading.
"""
from __future__ import annotations
import os,sys,json,csv,math,time,fcntl,shutil,subprocess,tempfile,statistics
from pathlib import Path
from datetime import datetime,timezone,timedelta
from collections import defaultdict

APP=Path("/app")
DATA=APP/"data"
ROOT=DATA/"tsl-ml-runtime"
STATE=ROOT/"engine-state"
MANIFEST=STATE/"prepared-engines.json"
MODEL_ROOT=DATA/"models"
SOURCE=APP/"TSL_HISTORICAL_ENGINE_OPTIMIZER.py"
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
payload = json.load(open(sys.argv[5], encoding='utf-8'))
history = [float(x) for x in payload['history']]
n = len(history)
if n < 512: raise RuntimeError('Historical context must contain at least 512 closes')
values = []
started = time.monotonic()

if name == "chronos_bolt_tiny":
    from chronos import BaseChronosPipeline
    pipe = BaseChronosPipeline.from_pretrained(ckpt, device_map="cpu", local_files_only=True)
    context = torch.tensor(history, dtype=torch.float32)
    with torch.inference_mode():
        quantiles, _ = pipe.predict_quantiles(inputs=[context], prediction_length=3, quantile_levels=[0.1,0.5,0.9])
    values = quantiles[0, :, 1].detach().float().cpu().tolist()
elif name == "chronos_2":
    from chronos import Chronos2Pipeline
    pipe = Chronos2Pipeline.from_pretrained(ckpt, device_map="cpu", local_files_only=True)
    context = torch.tensor(history, dtype=torch.float32)
    with torch.inference_mode():
        quantiles, _ = pipe.predict_quantiles(inputs=[context], prediction_length=3, quantile_levels=[0.1,0.5,0.9])
    values = quantiles[0][0, :, 1].detach().float().cpu().tolist()
elif name == "granite_ttm_r2":
    from tsfm_public.toolkit.get_model import get_model
    model = get_model(model_path=ckpt, model_name="ttm", context_length=512, prediction_length=96, local_files_only=True).to("cpu").eval()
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
    tok = KronosTokenizer.from_pretrained(tokenizer)
    net = Kronos.from_pretrained(ckpt).to("cpu").eval()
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
        quantiles, mean = model.forecast(context=context, prediction_length=3)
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
print(json.dumps({"engine":name,"inference":"PASS","forecast":values,"torch":torch.__version__,"device":"cpu","elapsed_seconds":round(time.monotonic()-started,3),"max_rss_mb":round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1024,1),"broker_orders_sent":False}, allow_nan=False))'''

ENGINES=["chronos_bolt_tiny","chronos_2","granite_ttm_r2","kronos_mini","toto_2_22m","toto_2_4m","tirex","sundial_base_128m"]
ALL_TIMEFRAMES={"1m":1,"5m":5,"15m":15,"1h":60}
SELECTED_TIMEFRAMES=os.getenv("TSL_RESEARCH_TIMEFRAMES","5m").replace(" ","").split(",")
if not SELECTED_TIMEFRAMES or any(tf not in ALL_TIMEFRAMES for tf in SELECTED_TIMEFRAMES): raise ValueError("TSL_RESEARCH_TIMEFRAMES must contain 1m,5m,15m,1h")
TIMEFRAMES={tf:ALL_TIMEFRAMES[tf] for tf in SELECTED_TIMEFRAMES}
MIN_SAMPLES=10
ORIGINS=int(os.getenv("TSL_RESEARCH_ORIGINS","12"))
if not 10 <= ORIGINS <= 30: raise ValueError("TSL_RESEARCH_ORIGINS must be between 10 and 30")
SYMBOL=os.getenv("TSL_RESEARCH_SYMBOL","eurusd").lower()
YEARS=int(os.getenv("TSL_RESEARCH_YEARS","2"))
SPREAD_PIPS=float(os.getenv("TSL_SPREAD_PIPS","1.0"))
COMMISSION_PER_LOT=float(os.getenv("TSL_COMMISSION_PER_LOT","0.0"))
SLIPPAGE_PIPS=float(os.getenv("TSL_SLIPPAGE_PIPS","0.2"))
STOP_AVG_MOVE=float(os.getenv("TSL_STOP_AVG_MOVE_MULT","1.0"))
TARGET_AVG_MOVE=float(os.getenv("TSL_TARGET_AVG_MOVE_MULT","1.5"))
PIP=0.0001 if SYMBOL.endswith("usd") or "jpy" not in SYMBOL else 0.01
RESERVE=550*1024*1024
TIMEOUT=900
LOCK=STATE/"historical-optimizer.lock"
LOG_FILE=STATE/"historical-optimizer.log"
DATA_DIR=ROOT/"historical-data"/SYMBOL
RESULTS=STATE/"historical-optimizer"
CONFIG_DIR=STATE/"optimized-settings"
CONFIG=CONFIG_DIR/"optimized-engine-settings.json"
WORKER_TIMEOUT=int(os.getenv("TSL_ENGINE_TIMEOUT","900"))

# Empirical peak RSS observed in the prior eight-engine Blitz inference audit.
# Require measured peak plus a safety margin before launching an isolated worker.
ENGINE_PEAK_RSS_MB = {
    "chronos_bolt_tiny": 822,
    "chronos_2": 1253,
    "granite_ttm_r2": 920,
    "kronos_mini": 635,
    "toto_2_22m": 995,
    "toto_2_4m": 842,
    "tirex": 971,
    "sundial_base_128m": 1634,
}
MEMORY_SAFETY_MARGIN_MB = max(128, int(os.getenv("TSL_ENGINE_MEMORY_MARGIN_MB", "256")))

def required_engine_headroom_mb(engine):
    if engine not in ENGINE_PEAK_RSS_MB:
        raise RuntimeError("No measured memory profile for engine; refusing worker launch")
    return ENGINE_PEAK_RSS_MB[engine] + MEMORY_SAFETY_MARGIN_MB

def now(): return datetime.now(timezone.utc).isoformat()
def atomic(path,obj):
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_suffix(path.suffix+".tmp")
    tmp.write_text(json.dumps(obj,indent=2,ensure_ascii=False,allow_nan=False),encoding="utf-8")
    os.replace(tmp,path)
def log(msg):
    line="["+now()+"] "+msg
    print(line,flush=True)
    STATE.mkdir(parents=True,exist_ok=True)
    with LOG_FILE.open("a",encoding="utf-8") as f: f.write(line+"\n")
def disk_ok():
    free=shutil.disk_usage(DATA).free
    if free<RESERVE: raise RuntimeError("Disk safety reserve reached; refusing further work")
    return free
def parse_time(v):
    s=str(v).strip()
    try: return int(float(s))
    except: return int(datetime.fromisoformat(s.replace("Z","+00:00")).timestamp()*1000)
def read_csv(path):
    rows=[]
    with open(path,newline="",encoding="utf-8-sig") as f:
        reader=csv.DictReader(f)
        for r in reader:
            k={str(a).strip().lower():b for a,b in r.items()}
            def pick(*names):
                for n in names:
                    if n in k and k[n] not in (None,""): return float(k[n])
                raise ValueError("Missing CSV column "+"/".join(names))
            t=next((k[x] for x in ("timestamp","time","date","datetime") if x in k),None)
            if t is None: raise ValueError("CSV timestamp column missing")
            rows.append((parse_time(t),pick("open","openprice"),pick("high","highprice"),pick("low","lowprice"),pick("close","closeprice")))
    rows.sort()
    return rows
def download():
    DATA_DIR.mkdir(parents=True,exist_ok=True)
    start_date=(datetime.now(timezone.utc)-timedelta(days=365*YEARS)).date()
    end_date=datetime.now(timezone.utc).date()
    bid=DATA_DIR/f"{SYMBOL}-bid-m1.csv"; ask=DATA_DIR/f"{SYMBOL}-ask-m1.csv"
    bid_tmp=DATA_DIR/f".{SYMBOL}-bid-m1.download.tmp.csv"; ask_tmp=DATA_DIR/f".{SYMBOL}-ask-m1.download.tmp.csv"
    # Reuse the validated local archive instead of downloading the same tick history again.
    if bid.is_file() and ask.is_file():
        try:
            cached_bid=read_csv(bid); cached_ask=read_csv(ask)
            bm={x[0]:x[1:] for x in cached_bid}; am={x[0]:x[1:] for x in cached_ask}
            common=sorted(set(bm)&set(am))
            if len(common)>=512+ORIGINS*20:
                candles=[]
                for t in common:
                    br=bm[t]; ar=am[t]
                    candles.append({"t":t,"bo":br[0],"bh":br[1],"bl":br[2],"bc":br[3],
                        "ao":ar[0],"ah":ar[1],"al":ar[2],"ac":ar[3],
                        "o":(br[0]+ar[0])/2,"h":(br[1]+ar[1])/2,
                        "l":(br[2]+ar[2])/2,"c":(br[3]+ar[3])/2,
                        "spread":max(0.0,ar[3]-br[3])})
                log("Reusing validated local bid/ask archive: "+str(len(candles))+" aligned M1 bars; no download")
                return candles
            log("Cached bid/ask archive is incomplete; refreshing from source")
        except Exception as exc:
            log("Cached bid/ask archive failed validation ("+type(exc).__name__+"); refreshing from source")
    # Dukascopy's current candle endpoint may return HTTP 403 from cloud hosts.
    # Use HistData's public bid/ask tick archive and aggregate real quotes to M1.
    import importlib.util
    # Keep data-download dependencies out of the protected application/Torch runtime.
    tools_root=ROOT/"data-tools"
    tools_python=tools_root/"bin"/"python"
    if not tools_python.is_file():
        disk_ok()
        log("Creating isolated HistData data-tools environment; protected engine environments are untouched")
        created=subprocess.run([sys.executable,"-m","venv",str(tools_root)],stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,timeout=180)
        if created.returncode: raise RuntimeError("Could not create isolated data-tools environment: "+created.stdout[-1800:])
    tool_site=next(tools_root.glob("lib/python*/site-packages"),None)
    if tool_site is None: raise RuntimeError("Isolated data-tools site-packages directory is missing")
    if str(tool_site) not in sys.path: sys.path.insert(0,str(tool_site))
    if importlib.util.find_spec("histdata_fetcher") is None:
        disk_ok()
        log("Installing HistData fetcher only inside isolated data-tools environment")
        install=subprocess.run([str(tools_python),"-m","pip","install","--disable-pip-version-check","--no-input","histdata-fetcher"],stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,timeout=900)
        if install.returncode: raise RuntimeError("Isolated HistData fetcher installation failed: "+install.stdout[-2500:])
        disk_ok()
    from histdata_fetcher import fetch_data
    import pandas as pd
    bid_tmp.write_text("timestamp,open,high,low,close\n",encoding="utf-8")
    ask_tmp.write_text("timestamp,open,high,low,close\n",encoding="utf-8")
    month=start_date.replace(day=1)
    months_done=0
    while month<=end_date:
        next_month=(month.replace(day=28)+timedelta(days=4)).replace(day=1)
        period_end=min(end_date,next_month-timedelta(days=1))
        log("Downloading HistData bid/ask ticks: "+month.strftime("%Y-%m"))
        result=fetch_data(SYMBOL,month.isoformat(),period_end.isoformat(),"tick",output_format=None,max_workers=2)
        if getattr(result,"failed_periods",None):
            raise RuntimeError("HistData period failures for "+month.strftime("%Y-%m")+": "+repr(result.failed_periods)[:1800])
        frame=result.data
        if frame is not None and not frame.empty:
            required={"datetime","bid","ask"}
            if not required.issubset(set(frame.columns)):
                raise RuntimeError("HistData tick schema mismatch: "+repr(list(frame.columns)))
            frame=frame.copy()
            frame["datetime"]=pd.to_datetime(frame["datetime"],errors="coerce")
            frame=frame.dropna(subset=["datetime","bid","ask"])
            frame["datetime"]=frame["datetime"].dt.tz_localize("Etc/GMT+5").dt.tz_convert("UTC")
            frame["minute"]=frame["datetime"].dt.floor("min")
            grouped=frame.groupby("minute",sort=True).agg(
                bo=("bid","first"),bh=("bid","max"),bl=("bid","min"),bc=("bid","last"),
                ao=("ask","first"),ah=("ask","max"),al=("ask","min"),ac=("ask","last"))
            with bid_tmp.open("a",encoding="utf-8",newline="") as bf, ask_tmp.open("a",encoding="utf-8",newline="") as af:
                bw=csv.writer(bf); aw=csv.writer(af)
                for stamp,row in grouped.iterrows():
                    ts=int(stamp.timestamp()*1000)
                    bw.writerow([ts,row.bo,row.bh,row.bl,row.bc])
                    aw.writerow([ts,row.ao,row.ah,row.al,row.ac])
            months_done+=1
            del frame,grouped,result
        month=next_month
    if months_done==0: raise RuntimeError("HistData returned no usable EURUSD bid/ask tick months")
    b=read_csv(bid_tmp); a=read_csv(ask_tmp)
    bm={x[0]:x[1:] for x in b}; am={x[0]:x[1:] for x in a}
    common=sorted(set(bm)&set(am))
    if len(common)<512+ORIGINS*20: raise RuntimeError("Insufficient aligned HistData bid/ask M1 history: "+str(len(common)))
    candles=[]
    for t in common:
        br=bm[t]; ar=am[t]
        candles.append({"t":t,"bo":br[0],"bh":br[1],"bl":br[2],"bc":br[3],"ao":ar[0],"ah":ar[1],"al":ar[2],"ac":ar[3],
                        "o":(br[0]+ar[0])/2,"h":(br[1]+ar[1])/2,"l":(br[2]+ar[2])/2,"c":(br[3]+ar[3])/2,
                        "spread":max(0.0,ar[3]-br[3])})
    if len(candles)<512+ORIGINS*20: raise RuntimeError("Aligned HistData history failed final minimum-size validation")
    os.replace(bid_tmp,bid); os.replace(ask_tmp,ask)
    log("HistData aligned bid/ask M1 bars: "+str(len(candles))+" across "+str(months_done)+" months; validated files committed atomically")
    return candles
def aggregate(rows,mins):
    if mins==1:return rows
    step=mins*60000; groups={}
    for r in rows:
        bucket=(r["t"]//step)*step
        if bucket not in groups: groups[bucket]=[]
        groups[bucket].append(r)
    out=[]
    for t,g in sorted(groups.items()):
        if len(g)<mins*0.8: continue
        out.append({"t":t,"o":g[0]["o"],"h":max(x["h"] for x in g),"l":min(x["l"] for x in g),"c":g[-1]["c"],
                    "bo":g[0]["bo"],"bc":g[-1]["bc"],"ao":g[0]["ao"],"ac":g[-1]["ac"],
                    "spread":statistics.mean(x["spread"] for x in g)})
    return out
def memory_headroom_mb():
    try:
        lim=Path("/sys/fs/cgroup/memory.max").read_text().strip()
        cur=int(Path("/sys/fs/cgroup/memory.current").read_text().strip())
        if lim!="max": return max(0,(int(lim)-cur)//(1024*1024))
    except Exception: pass
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"): return int(line.split()[1])//1024
    except Exception: pass
    return None
def worker_forecast(engine,spec,history,tokenizer,source):
    headroom=memory_headroom_mb()
    required=required_engine_headroom_mb(engine)
    if headroom is None:
        raise RuntimeError("Memory headroom unavailable; refusing model worker launch")
    if headroom<required:
        raise RuntimeError(f"Memory safety gate: {engine} requires {required} MB headroom (measured peak plus margin); available {headroom} MB")
    py=Path(spec.get("python",""))
    if not py.is_file(): raise RuntimeError("Prepared engine Python missing")
    payload=RESULTS/"worker-input.json"
    payload.parent.mkdir(parents=True,exist_ok=True)
    payload.write_text(json.dumps({"history":history}),encoding="utf-8")
    cmd=[str(py),"-c",WORKER,engine,str(spec["model_path"])]
    cmd += [str(tokenizer),str(source),str(payload)]
    env=os.environ.copy()
    hf= str(ROOT.parent/"hf-cache")
    env.update({"HF_HOME":hf,"HUGGINGFACE_HUB_CACHE":str(Path(hf)/"hub"),"TRANSFORMERS_CACHE":hf,
      "HF_HUB_OFFLINE":"1","TRANSFORMERS_OFFLINE":"1","HF_DATASETS_OFFLINE":"1","HF_HUB_DISABLE_TELEMETRY":"1",
      "TOKENIZERS_PARALLELISM":"false","OMP_NUM_THREADS":"1","MKL_NUM_THREADS":"1","OPENBLAS_NUM_THREADS":"1","PYTHONUNBUFFERED":"1"})
    p=subprocess.run(cmd,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,timeout=WORKER_TIMEOUT,env=env)
    if p.returncode: raise RuntimeError(p.stdout[-1800:])
    lines=[x.strip() for x in p.stdout.splitlines() if x.strip().startswith("{") and x.strip().endswith("}")]
    if not lines: raise RuntimeError("Worker returned no JSON: "+p.stdout[-1000:])
    obj=json.loads(lines[-1])
    if obj.get("inference")!="PASS": raise RuntimeError("Engine forecast did not pass validation")
    return [float(x) for x in obj["forecast"]]
def trade_sim(rows,origin,predicted,horizon):
    exit_i=origin+horizon-1
    if exit_i>=len(rows): return None
    direction=1 if predicted>rows[origin-1]["c"] else -1
    avg_move=statistics.mean(abs(rows[j]["c"]-rows[j-1]["c"]) for j in range(max(1,origin-20),origin))
    if avg_move<=0: return 0.0
    stop_distance=avg_move*STOP_AVG_MOVE
    target_distance=avg_move*TARGET_AVG_MOVE
    if direction>0:
        entry=rows[origin]["ao"]
        stop=entry-stop_distance
        target=entry+target_distance
        exit_price=rows[exit_i]["bc"]
        for j in range(origin,exit_i+1):
            if rows[j]["bl"]<=stop: exit_price=stop; break
            if rows[j]["bh"]>=target: exit_price=target; break
        gross=exit_price-entry
    else:
        entry=rows[origin]["bo"]
        stop=entry+stop_distance
        target=entry-target_distance
        exit_price=rows[exit_i]["ac"]
        for j in range(origin,exit_i+1):
            if rows[j]["ah"]>=stop: exit_price=stop; break
            if rows[j]["al"]<=target: exit_price=target; break
        gross=entry-exit_price
    # Bid/ask candles include observed spread; charge slippage on both sides.
    net=gross-(2*SLIPPAGE_PIPS*PIP)-(COMMISSION_PER_LOT/100000.0)
    return net/PIP
def metrics(actual,pred,origin):
    errors=[abs(p-a) for p,a in zip(pred,actual)]
    sm=[200*abs(p-a)/(abs(p)+abs(a)) for p,a in zip(pred,actual) if abs(p)+abs(a)>1e-15]
    dirs=[(p>=o)==(a>=o) for p,a,o in zip(pred,actual,origin)]
    return {"samples":len(errors),"mae":statistics.mean(errors),"smape_pct":statistics.mean(sm) if sm else 0.0,
      "directional_accuracy_pct":100*sum(dirs)/len(dirs) if dirs else 0.0}
def main():
    STATE.mkdir(parents=True,exist_ok=True)
    with LOCK.open("a+") as lk:
        try: fcntl.flock(lk.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError: log("Optimizer already running; stop."); return 20
        disk_ok()
        manifest=json.loads(MANIFEST.read_text())
        if manifest.get("protected_torch")!="2.5.1+cpu": raise RuntimeError("Protected Torch manifest mismatch")
        rows=download()
        results={}; settings={}
        for tf,mins in TIMEFRAMES.items():
            candles=aggregate(rows,mins)
            if len(candles)<700: log(tf+": insufficient bars, skipped"); continue
            n=len(candles); train_end=int(n*.60); val_end=int(n*.80)
            # Fixed, chronological origins; test is never used to select parameters.
            tune_idx=sorted(set(int(train_end*.55)+i*(train_end-int(train_end*.55)-1)//max(1,ORIGINS-1) for i in range(ORIGINS)))
            val_idx=sorted(set(train_end+i*(val_end-train_end-1)//max(1,ORIGINS-1) for i in range(ORIGINS)))
            test_idx=sorted(set(val_end+i*(n-val_end-4)//max(1,ORIGINS-1) for i in range(ORIGINS)))
            spec_by=manifest.get("engines",{})
            tokenizer=MODEL_ROOT/"kronos-tokenizer"; kronos_source=ROOT/"sources"/"Kronos"
            engine_rows={}
            forecast_cache={split:{} for split in ("tuning","validation","test")}
            for engine in ENGINES:
                spec=spec_by.get(engine,{})
                if spec.get("status")!="PREPARED": engine_rows[engine]={"status":"NOT_PREPARED"}; continue
                per_split={}
                for split,indices in (("tuning",tune_idx),("validation",val_idx),("test",test_idx)):
                    forecast_cache[split][engine]={}
                    preds=[]; actual=[]; origins=[]; pnl=[]
                    for idx in indices:
                        disk_ok()
                        if idx<512 or idx+3>=n: continue
                        hist=[x["c"] for x in candles[idx-512:idx]]
                        try: forecast=worker_forecast(engine,spec,hist,tokenizer,kronos_source)
                        except Exception as e:
                            per_split[split]={"error":str(e)[:1200],"samples":len(preds)}; break
                        h=3
                        preds.append(forecast[2]); actual.append(candles[idx+h-1]["c"]); origins.append(candles[idx-1]["c"])
                        pnl.append(trade_sim(candles,idx,forecast[2],h))
                        forecast_cache[split][engine][idx]=(forecast,candles[idx-1]["c"])
                    if preds:
                        mm=metrics(actual,preds,origins)
                        valid_pnl=[x for x in pnl if x is not None]
                        wins=sum(x>0 for x in valid_pnl)
                        losses=abs(sum(x for x in valid_pnl if x<0))
                        mm.update({"net_pips":sum(valid_pnl),"win_rate_pct":100*wins/len(valid_pnl) if valid_pnl else 0.0,
                          "profit_factor":sum(x for x in valid_pnl if x>0)/losses if losses else (999.0 if wins else 0.0)})
                        per_split[split]=mm
                    elif split not in per_split: per_split[split]={"samples":0,"error":"No scored origins"}
                engine_rows[engine]={"status":"EVALUATED" if per_split.get("validation",{}).get("samples",0)>=MIN_SAMPLES else "INSUFFICIENT_OR_FAILED","splits":per_split,
                    "fixed_context":512,"tested_horizons":[3],"tested_move_thresholds":[0.0,0.05,0.10,0.20]}
                log(tf+" "+engine+" "+engine_rows[engine]["status"])
            # Ensemble weights are fitted only on tuning split; validation gates them.
            tune_scores={}
            for e,v in engine_rows.items():
                t=v.get("splits",{}).get("tuning",{})
                if t.get("samples",0)>=MIN_SAMPLES and t.get("directional_accuracy_pct",0)>50 and t.get("net_pips",0)>0:
                    tune_scores[e]=max(.01,(t["directional_accuracy_pct"]-50)/50)
            total=sum(tune_scores.values())
            weights={e:w/total for e,w in tune_scores.items()} if total else {}
            val_members=[e for e in weights if engine_rows[e].get("splits",{}).get("validation",{}).get("samples",0)>=MIN_SAMPLES]
            test_members=[e for e in val_members if engine_rows[e].get("splits",{}).get("test",{}).get("samples",0)>=MIN_SAMPLES]
            def score_ensemble(split,members,horizon,threshold):
                maps=forecast_cache[split]
                usable=[e for e in members if maps.get(e)]
                if not usable: return {"samples":0,"error":"No eligible engine forecasts"}
                common=set.intersection(*(set(maps[e]) for e in usable))
                common={ix for ix in common if ix+horizon<=n and len(maps[usable[0]][ix][0])>=horizon}
                if len(common)<MIN_SAMPLES: return {"samples":len(common),"error":f"Fewer than {MIN_SAMPLES} common forecast origins"}
                pp=[]; aa=[]; oo=[]; pn=[]
                for ix in sorted(common):
                    active=[e for e in usable if ix in maps[e]]
                    denom=sum(weights[e] for e in active)
                    if denom<=0: continue
                    pred=sum(weights[e]*maps[e][ix][0][horizon-1] for e in active)/denom
                    origin_value=maps[active[0]][ix][1]
                    actual_value=candles[ix+horizon-1]["c"]
                    pp.append(pred); aa.append(actual_value); oo.append(origin_value)
                    recent_move=statistics.mean(abs(candles[j]["c"]-candles[j-1]["c"]) for j in range(max(1,ix-20),ix))
                    if recent_move>0 and abs(pred-origin_value)/recent_move>=threshold:
                        trade=trade_sim(candles,ix,pred,horizon)
                        if trade is not None: pn.append(trade)
                result=metrics(aa,pp,oo)
                wins=sum(x>0 for x in pn); losses=abs(sum(x for x in pn if x<0))
                result.update({"net_pips":sum(pn),"win_rate_pct":100*wins/len(pn) if pn else 0.0,
                    "profit_factor":sum(x for x in pn if x>0)/losses if losses else (999.0 if wins else 0.0)})
                return result
            tune_members=[e for e in weights if engine_rows[e].get("splits",{}).get("tuning",{}).get("samples",0)>=MIN_SAMPLES]
            candidates=[(h,t,score_ensemble("tuning",tune_members,h,t)) for h in (1,2,3) for t in (0.0,0.05,0.10,0.20)]
            best_horizon,best_threshold,_=max(candidates,key=lambda z:(z[2].get("net_pips",-1e12),z[2].get("directional_accuracy_pct",0),-z[0])) if candidates else (3,0.0,{})
            val_eval=score_ensemble("validation",val_members,best_horizon,best_threshold)
            test_eval=score_ensemble("test",test_members,best_horizon,best_threshold)
            accepted=bool(val_eval.get("samples",0)>=MIN_SAMPLES and test_eval.get("samples",0)>=MIN_SAMPLES and
                val_eval.get("directional_accuracy_pct",0)>50 and test_eval.get("directional_accuracy_pct",0)>50 and
                val_eval.get("net_pips",0)>0 and test_eval.get("net_pips",0)>0)
            tf_result={"bars":n,"split_indices":{"train_end":train_end,"validation_end":val_end},"engines":engine_rows,
                "ensemble":{"weights":weights,"validation":val_eval,"test":test_eval,
                "validation_members":val_members,"test_members":test_members,"accepted":accepted}}
            results[tf]=tf_result
            if accepted:
                settings[tf]={"symbol":SYMBOL.upper(),"engine_weights":{e:weights[e] for e in test_members},
                    "context_length":512,"forecast_horizon_bars":best_horizon,"minimum_move_to_avg_bar_change_ratio":best_threshold,
                    "spread_pips_assumption":SPREAD_PIPS,"slippage_pips_assumption":SLIPPAGE_PIPS,
                    "commission_per_lot_assumption":COMMISSION_PER_LOT,"stop_loss_avg_move_multiplier":STOP_AVG_MOVE,"take_profit_avg_move_multiplier":TARGET_AVG_MOVE,"validation_directional_accuracy_pct":val_eval.get("directional_accuracy_pct"),
                    "holdout_test_directional_accuracy_pct":test_eval.get("directional_accuracy_pct"),"paper_only":True,"live_trading_enabled":False}
        stamp=datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        report={"schema_version":1,"created_utc":now(),"symbol":SYMBOL.upper(),"source":"HistData bid/ask ticks aggregated to M1; external research benchmark, not Exness execution feed","timeframes":results,
          "execution":"CPU sequential local checkpoints; historical paper simulation only","cost_model":{"spread_pips":SPREAD_PIPS,"slippage_pips":SLIPPAGE_PIPS,"commission_per_lot":COMMISSION_PER_LOT,"stop_loss_avg_move_multiplier":STOP_AVG_MOVE,"take_profit_avg_move_multiplier":TARGET_AVG_MOVE},
          "live_trading_enabled":False,"broker_orders_sent":False,"not_exness_live_calibration":True,"selected_timeframes":list(TIMEFRAMES),"minimum_samples_per_split":MIN_SAMPLES,"origins_per_split":ORIGINS,"accepted_settings_timeframes":sorted(settings)}
        RESULTS.mkdir(parents=True,exist_ok=True)
        report_path=RESULTS/("optimization-"+stamp+".json"); atomic(report_path,report)
        previous={}
        if CONFIG.exists():
            try: previous=json.loads(CONFIG.read_text())
            except Exception: previous={}
        version=int(previous.get("version",0))+1
        new={"schema_version":1,"version":version,"updated_utc":now(),"source_report":str(report_path),
             "status":"VALIDATED" if settings else "NO_QUALIFIED_SETTINGS","symbol":SYMBOL.upper(),
             "timeframes":settings,"fallback":{"engine_weights":{},"context_length":512,"forecast_horizon_bars":3,
             "minimum_directional_confidence":0.60,"paper_only":True,"live_trading_enabled":False},
             "note":"Only timeframes passing validation and chronological holdout are activated. Missing timeframes use fallback; never auto-enable live trading."}
        atomic(CONFIG,new)
        log("Saved version "+str(version)+" settings to "+str(CONFIG))
        log("Report: "+str(report_path))
        print(json.dumps({"report":str(report_path),"settings":str(CONFIG),"version":version,"accepted_timeframes":sorted(settings),"live_trading_enabled":False},ensure_ascii=False))
        return 0
if __name__=="__main__":
    try: raise SystemExit(main())
    except Exception as exc:
        print("FATAL: "+type(exc).__name__+": "+str(exc),file=sys.stderr)
        raise
