#!/usr/bin/env python3
"""Trade Signal Lab one-shot Blitz engine recovery.
Blitz only. CPU/sequential/paper-only. Reuses local checkpoints.
Never downloads model weights or changes the shared/base PyTorch installation.
"""
from __future__ import annotations
import os, sys, json, time, shutil, subprocess, traceback
from pathlib import Path
from datetime import datetime, timezone

DATA=Path('/app/data/tsl-ml-runtime')
STATE=DATA/'engine-state'
LOGS=DATA/'engine-logs'
ENVROOT=DATA/'model-envs'
MODELS=Path('/app/data/models')
BASE=DATA/'venv'
LOCK=STATE/'one-shot.lock'
REPORT=STATE/'one-shot-report.json'
TEXT=STATE/'one-shot-report.txt'
MIN_DISK=1_200_000_000
MIN_HEADROOM=450
TIMEOUT=900
LOCK_ACQUIRED=False

def now(): return datetime.now(timezone.utc).isoformat()
def readint(p):
    try:
        s=Path(p).read_text().strip()
        return int(s) if s.isdigit() else 0
    except Exception: return 0
def mem():
    lim=readint('/sys/fs/cgroup/memory.max'); cur=readint('/sys/fs/cgroup/memory.current')
    avail=0
    try:
        for x in Path('/proc/meminfo').read_text().splitlines():
            if x.startswith('MemAvailable:'): avail=int(x.split()[1])//1024
    except Exception: pass
    head=max(0,(lim-cur)//1048576) if lim and cur else avail
    return {'limit_mb':lim//1048576,'current_mb':cur//1048576,'headroom_mb':head,'memavailable_mb':avail}
def free_disk():
    try: return shutil.disk_usage(DATA).free
    except Exception: return shutil.disk_usage('/app/data').free
def save(path,obj):
    tmp=path.with_suffix(path.suffix+'.tmp')
    tmp.write_text(json.dumps(obj,indent=2,ensure_ascii=False))
    os.replace(tmp,path)
def app_root():
    for p in (Path('/app'),Path('/app/backend'),Path.cwd(),Path.cwd().parent):
        if (p/'main.py').is_file(): return p
        if (p/'backend'/'main.py').is_file(): return p/'backend'
    return None
def checkpoint(tokens):
    roots=[MODELS,Path(os.environ['HF_HOME'])/'hub']
    for root in roots:
        if not root.exists(): continue
        try:
            for p in [root]+[x for x in root.rglob('*') if x.is_dir() and len(x.relative_to(root).parts)<=5]:
                nm=p.name.lower().replace('_','-')
                if not all(t in nm for t in tokens): continue
                w=list(p.glob('*.safetensors'))+list(p.glob('*.bin'))+list(p.glob('*.pt'))+list(p.glob('*.pth'))
                if w and ((p/'config.json').exists() or 'snapshots' in str(p)): return p
        except Exception: pass
    hub=roots[1]
    if hub.exists():
        for p in hub.glob('models--*'):
            nm=p.name.lower()
            if all(t.replace('-','--') in nm or t in nm for t in tokens):
                snaps=p/'snapshots'
                if snaps.exists():
                    for s in snaps.iterdir():
                        if list(s.glob('*.safetensors'))+list(s.glob('*.bin'))+list(s.glob('*.pt')): return s
    return None
def run(cmd,timeout=600,env=None,log=None):
    p=subprocess.run(cmd,text=True,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=timeout,env=env)
    if log: Path(log).write_text(p.stdout[-200000:])
    return p.returncode,p.stdout
def finish(r):
    r['finished_utc']=now(); r['disk_free_bytes']=free_disk(); r['memory_final']=mem()
    save(REPORT,r)
    lines=['TRADE SIGNAL LAB — ONE SHOT BLITZ ENGINE REPORT',
      f"Started: {r.get('started_utc')}",f"App root: {r.get('app_root')}",
      f"Base torch: {r.get('base_torch')}",f"HF_HOME: {r.get('hf_home')}",
      'Execution: CPU / sequential / paper-only / no broker orders','Results:']
    for k,v in r.get('models',{}).items():
        lines.append(f"  {k}: {v.get('status')} — {v.get('detail','')}")
        if v.get('checkpoint'): lines.append(f"    checkpoint: {v['checkpoint']}")
        if v.get('inference_log'): lines.append(f"    log: {v['inference_log']}")
    lines += [f"Disk free: {r['disk_free_bytes']}",f"Memory: {r['memory_final']}",
              f"JSON: {REPORT}",'No live trades or broker orders were executed.']
    TEXT.write_text('\\n'.join(lines)+'\\n'); print('\\n'.join(lines))

WORKER = r'''
import sys, os, math, json, torch
assert torch.__version__ == "2.5.1+cpu", "Unexpected torch: "+torch.__version__
torch.set_num_threads(1)
name, ckpt=sys.argv[1],sys.argv[2]
if name=="chronos_bolt":
    import pandas as pd
    from chronos import BaseChronosPipeline
    pipe=BaseChronosPipeline.from_pretrained(ckpt,device_map="cpu")
    n=96
    df=pd.DataFrame({"item_id":["TSL"]*n,"timestamp":pd.date_range("2025-01-01",periods=n,freq="min"),
        "target":[1.1+0.0001*i+0.0002*math.sin(i/5) for i in range(n)]})
    out=pipe.predict_df(df,prediction_length=3,quantile_levels=[0.1,0.5,0.9],
        id_column="item_id",timestamp_column="timestamp",target="target")
    assert len(out)>=3
    vals=out.select_dtypes(include="number").to_numpy().reshape(-1)
elif name=="toto":
    from toto2 import Toto2Model
    model=Toto2Model.from_pretrained(ckpt).to("cpu").eval()
    target=torch.tensor([[[1.1+0.0001*i+0.0002*math.sin(i/5) for i in range(512)]]],dtype=torch.float32)
    mask=torch.ones_like(target,dtype=torch.bool); ids=torch.zeros((1,1),dtype=torch.long)
    with torch.inference_mode():
        out=model.forecast({"target":target,"target_mask":mask,"series_ids":ids},horizon=3,has_missing_values=False)
    vals=out.detach().float().cpu().reshape(-1).tolist()
elif name=="granite_ttm":
    from tsfm_public.toolkit.get_model import get_model
    model=get_model(model_path=ckpt,model_name="ttm",context_length=512,prediction_length=96,
        freq_prefix_tuning=False,prefer_longer_context=True,force_return=None).to("cpu").eval()
    hist=[1.1+0.0001*i+0.0002*math.sin(i/5) for i in range(512)]
    mean=sum(hist)/len(hist); scale=(sum((x-mean)**2 for x in hist)/len(hist))**0.5
    x=torch.tensor([[(v-mean)/scale] for v in hist],dtype=torch.float32).unsqueeze(0)
    with torch.inference_mode(): out=model(past_values=x,past_observed_mask=torch.ones_like(x,dtype=torch.bool),return_dict=True)
    pred=out.prediction_outputs if hasattr(out,"prediction_outputs") else out[0]
    vals=pred.detach().float().cpu().reshape(-1).tolist()
elif name=="kronos":
    import pandas as pd
    sys.path.insert(0,os.environ["KRONOS_REPO_PATH"])
    from model import Kronos,KronosTokenizer,KronosPredictor
    tok=KronosTokenizer.from_pretrained(os.environ["KRONOS_TOKENIZER_PATH"])
    net=Kronos.from_pretrained(ckpt).to("cpu").eval()
    pred=KronosPredictor(net,tok,device="cpu",max_context=512)
    n=96; c=[1.1+0.0001*i+0.0002*math.sin(i/5) for i in range(n)]
    df=pd.DataFrame({"open":c,"high":[x+0.0002 for x in c],"low":[x-0.0002 for x in c],"close":c,"volume":[100.]*n})
    xt=pd.Series(pd.date_range("2025-01-01",periods=n,freq="min"))
    yt=pd.Series(pd.date_range(xt.iloc[-1]+pd.Timedelta(minutes=1),periods=3,freq="min"))
    out=pred.predict(df=df,x_timestamp=xt,y_timestamp=yt,pred_len=3,T=1.0,top_p=0.9,sample_count=1)
    vals=out["close"].tolist()
else: raise RuntimeError("Unsupported model")
vals=[float(x) for x in vals]
assert vals and all(math.isfinite(x) for x in vals),"Invalid forecast values"
print(json.dumps({"model":name,"inference":"PASS","values_checked":len(vals),"torch":torch.__version__,"device":"cpu","broker_orders_sent":False}))
'''

def main():
    global LOCK_ACQUIRED
    for p in (STATE,LOGS,ENVROOT): p.mkdir(parents=True,exist_ok=True)
    try: fd=os.open(LOCK,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
    except FileExistsError:
        print('Another run is active (or stale lock exists); exiting safely.'); return 20
    os.write(fd,f'{os.getpid()} {now()}'.encode()); os.close(fd)
    LOCK_ACQUIRED=True
    hf=Path(os.getenv('HF_HOME',''))
    if not str(hf) or str(hf)=='.':
        hf=Path('/app/data/hf-cache') if Path('/app/data/hf-cache').exists() else Path('/app/data/huggingface')
    os.environ.update({'HF_HOME':str(hf),'HUGGINGFACE_HUB_CACHE':str(hf/'hub'),
      'TRANSFORMERS_CACHE':str(hf),'HF_HUB_OFFLINE':'1','TRANSFORMERS_OFFLINE':'1',
      'HF_HUB_DISABLE_TELEMETRY':'1','TOKENIZERS_PARALLELISM':'false',
      'OMP_NUM_THREADS':'1','MKL_NUM_THREADS':'1','OPENBLAS_NUM_THREADS':'1','PYTHONUNBUFFERED':'1'})
    r={'started_utc':now(),'server_only':True,'paper_only':True,'broker_orders_sent':False,
       'app_root':str(app_root()) if app_root() else None,'base_venv':str(BASE),'hf_home':str(hf),
       'models':{},'policy':'Local checkpoints only; no model-weight downloads; shared base Torch is protected.'}
    basepy=BASE/'bin/python'
    if not basepy.exists(): r['fatal']='Persistent base venv not found'; finish(r); return 3
    rc,out=run([str(basepy),'-c','import torch; print(torch.__version__)'],timeout=60)
    torchver=out.strip().splitlines()[-1] if rc==0 and out.strip() else 'missing'
    r['base_torch']=torchver
    if torchver!='2.5.1+cpu':
        r['fatal']='Expected existing torch 2.5.1+cpu; no installation/inference attempted.'; finish(r); return 4

    # Chronos Bolt Tiny is the cached compact Chronos model. TimesFM 2.5 is excluded.
    specs=[('chronos_bolt',['chronos','bolt','tiny'],'chronos-forecasting>=2.0,<3.0'),
           ('granite_ttm',['granite','ttm','r2'],'granite-tsfm>=0.3.12,<0.4'),
           ('kronos',['kronos','mini'],None),
           ('toto',['toto','2.0','22m'],'toto-models>=1.0.0')]
    for name,tokens,package in specs:
        row={'status':'PENDING','started_utc':now()}; r['models'][name]=row
        ck=checkpoint(tokens)
        if ck is None:
            row.update(status='SKIPPED_NO_LOCAL_CHECKPOINT',detail='No matching local checkpoint; model download disabled.'); continue
        row['checkpoint']=str(ck); m=mem(); row['memory_before']=m
        if free_disk()<MIN_DISK:
            row.update(status='SKIPPED_LOW_DISK',detail='Less than 1.2 GB free disk.'); continue
        if m['headroom_mb']<MIN_HEADROOM:
            row.update(status='SKIPPED_LOW_MEMORY',detail=f"Only {m['headroom_mb']} MB memory headroom."); continue
        if name=='granite_ttm':
            row.update(status='BLOCKED_TORCH_COMPATIBILITY',
              detail='Configured granite-tsfm>=0.3.12 requires torch>=2.10; server Torch 2.5.1+cpu is protected.'); continue
        if name=='kronos' and not (DATA/'upstream'/'Kronos'/'model'/'__init__.py').is_file():
            row.update(status='BLOCKED_KRONOS_SOURCE_MISSING',detail='Local Kronos weights exist but the upstream model source is absent; no blind clone or weight download attempted.')
            continue
        try:
            envdir=ENVROOT/name; py=envdir/'bin/python'
            if not py.exists():
                run([str(basepy),'-m','venv','--system-site-packages',str(envdir)],timeout=120)
            pe=os.environ.copy(); constraint=STATE/'torch-constraint.txt'
            constraint.write_text('torch==2.5.1+cpu\\n'); pe['PIP_CONSTRAINT']=str(constraint)
            pe['HF_HOME']=str(hf); pe['HF_HUB_OFFLINE']='1'; pe['TRANSFORMERS_OFFLINE']='1'
            if package:
                ilog=LOGS/f'{name}-install.log'
                irc,iout=run([str(py),'-m','pip','install','--disable-pip-version-check','--no-input',
                    '--no-cache-dir','--upgrade-strategy','only-if-needed',package],timeout=600,env=pe,log=ilog)
                row['install_log']=str(ilog)
                if irc:
                    row.update(status='FAILED_DEPENDENCY_INSTALL',detail=iout[-1600:]); continue
            worker=STATE/f'worker-{name}.py'; worker.write_text(WORKER)
            pe['KRONOS_REPO_PATH']=str(DATA/'upstream'/'Kronos')
            tok=checkpoint(['kronos','tokenizer']); pe['KRONOS_TOKENIZER_PATH']=str(tok or '')
            ilog=LOGS/f'{name}-inference.log'
            irc,iout=run([str(py),str(worker),name,str(ck)],timeout=TIMEOUT,env=pe,log=ilog)
            row['inference_log']=str(ilog)
            if irc==0:
                try: row.update(json.loads(iout.strip().splitlines()[-1]))
                except Exception: row['worker_output']=iout[-1000:]
                row['status']='INFERENCE_PASS'
            else: row.update(status='FAILED_INFERENCE',detail=iout[-1600:])
        except subprocess.TimeoutExpired: row.update(status='TIMEOUT',detail=f'Exceeded {TIMEOUT}s; process stopped.')
        except Exception as e: row.update(status='FAILED',detail=f'{type(e).__name__}: {e}')
        row['finished_utc']=now(); row['memory_after']=mem(); time.sleep(5)

    for name,toks in [('tirex',['tirex']),('moirai',['moirai','2.0']),('sundial',['sundial'])]:
        ck=checkpoint(toks)
        r['models'][name]={'status':'CHECKPOINT_FOUND_NOT_TESTED' if ck else 'SKIPPED_NO_LOCAL_CHECKPOINT',
          'checkpoint':str(ck) if ck else None,'detail':'Weights exist; deferred to next compatible pass.' if ck else 'No local weights; no download attempted.'}
    r['models']['timesfm']={'status':'EXCLUDED_BY_RESOURCE_DECISION','detail':'TimesFM 2.5 excluded for Blitz memory limits.'}
    finish(r); return 0

if __name__=='__main__':
    code=99
    try: code=main()
    except Exception: traceback.print_exc()
    finally:
        if LOCK_ACQUIRED:
            try: LOCK.unlink(missing_ok=True)
            except Exception: pass
    raise SystemExit(code)
