#!/usr/bin/env python3
"""Read-only runtime audit for TSL_PREPARE_NINE_ENGINES.py v1.40.3.

No network, installs, downloads, ML imports, inference, broker calls, or writes.
Run on Blitz: cd /app && python backend/TSL_AUDIT_NINE_ENGINES_READONLY.py
"""
from __future__ import annotations
import os, sys, json, re, shutil, pathlib, platform, subprocess
from datetime import datetime, timezone

APP = pathlib.Path("/app")
DATA = APP / "data"
RUNTIME = DATA / "tsl-ml-runtime"
ENV_ROOT = RUNTIME / "model-envs"
BASE_PY = RUNTIME / "venv" / "bin" / "python"
MODEL_ROOT = DATA / "models"
HF_ROOT = DATA / "hf-cache"
HUB_ROOT = HF_ROOT / "hub"
WEIGHT_EXT = {".safetensors", ".bin", ".pt", ".pth", ".ckpt", ".msgpack"}
PROTECTED_TORCH = "2.5.1+cpu"

# Exact engine/model/environment/package mapping from preparation script v1.40.3.
ENGINES = [
 {"key":"chronos_bolt_tiny","env":"chronos","model":"amazon/chronos-bolt-tiny","folder":"chronos-bolt-tiny","dists":["chronos-forecasting","pandas","huggingface-hub"]},
 {"key":"chronos_2","env":"chronos","model":"amazon/chronos-2","folder":"chronos-2","dists":["chronos-forecasting","pandas","huggingface-hub"]},
 {"key":"granite_ttm_r2","env":"granite","model":"ibm-granite/granite-timeseries-ttm-r2","folder":"granite-ttm-r2","revision":"512-96-r2","dists":["granite-tsfm","transformers","huggingface-hub"]},
 {"key":"kronos_mini","env":"kronos","model":"NeoQuasar/Kronos-mini","folder":"kronos-mini","dists":["torch","pandas","einops","huggingface-hub","safetensors"],"tokenizer":"NeoQuasar/Kronos-Tokenizer-2k","tokenizer_folder":"kronos-tokenizer"},
 {"key":"toto_2_22m","env":"toto","model":"Datadog/Toto-2.0-22m","folder":"toto-2.0-22m","dists":["toto-models","huggingface-hub"]},
 {"key":"toto_2_4m","env":"toto","model":"Datadog/Toto-2.0-4m","folder":"toto-2.0-4m","dists":["toto-models","huggingface-hub"]},
 {"key":"tirex","env":"tirex","model":"NX-AI/TiRex","folder":"tirex","dists":["tirex-ts","huggingface-hub"]},
 {"key":"moirai_2_r_small","env":"moirai","model":"Salesforce/moirai-2.0-R-small","folder":"moirai-2.0-r-small","dists":["uni2ts","gluonts","huggingface-hub"]},
 {"key":"sundial_base_128m","env":"sundial","model":"thuml/sundial-base-128m","folder":"sundial-base-128m","dists":["transformers","huggingface-hub"]},
]

def out(k,v): print(f"{k}: {v}")
def norm(s): return re.sub(r"[-_.]+","-",s).lower()
def read(p, limit=8000):
 try: return pathlib.Path(p).read_text(errors="replace")[:limit]
 except Exception: return ""
def cgroup(paths):
 for p in paths:
  v=read(p,100).strip()
  if v and v!="max":
   try: return int(v)
   except ValueError: pass
 return None
def inspect_python(python):
 if not python.is_file(): return None
 code=("import sys,json,importlib.metadata as m;"
       "d={};"
       "[(d.__setitem__(x.metadata.get('Name','').lower().replace('_','-'),x.version)) "
       "for x in m.distributions() if x.metadata.get('Name')];"
       "print(json.dumps({'version':list(sys.version_info[:3]),'sys_path':sys.path,'dists':d}))")
 try:
  p=subprocess.run([str(python),'-c',code],stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,timeout=45,check=False)
  if p.returncode: return {'error':p.stdout[-2000:]}
  return json.loads(p.stdout.strip().splitlines()[-1])
 except Exception as e: return {'error':type(e).__name__+': '+str(e)}
def weights_at(base):
 if not base.is_dir(): return {"status":"MISSING","path":str(base),"weight_files":0}
 found=[]; scanned=0
 try:
  for root,dirs,files in os.walk(base):
   scanned+=1
   if scanned>1800: break
   dirs[:]=dirs[:80]
   for f in files:
    if pathlib.Path(f).suffix.lower() in WEIGHT_EXT:
     p=pathlib.Path(root)/f
     try:
      if p.stat().st_size>0: found.append(str(p))
     except OSError: pass
     if len(found)>=5: return {"status":"PRESENT_5_PLUS","path":str(base),"weight_files_at_least":len(found),"examples":found[:3]}
 except Exception as e: return {"status":"SCAN_ERROR","error":type(e).__name__}
 return {"status":"PRESENT" if found else "NO_RECOGNIZED_WEIGHTS","path":str(base),"weight_files":len(found),"examples":found[:3]}
def model_report(folder, model):
 direct=weights_at(MODEL_ROOT/folder)
 if direct["status"] in ("PRESENT","PRESENT_5_PLUS"): return direct
 hub=weights_at(HUB_ROOT/("models--"+model.replace("/","--")))
 if hub["status"] in ("PRESENT","PRESENT_5_PLUS"): return hub
 return {"status":"MISSING_OR_INCOMPLETE","direct":direct,"hub":hub}
def main():
 print("=== TSL NINE ENGINE READ-ONLY AUDIT ===")
 out("timestamp_utc",datetime.now(timezone.utc).isoformat())
 out("script_target","TSL_PREPARE_NINE_ENGINES.py v1.40.3")
 out("python_runtime",sys.version.replace("\n"," "))
 out("platform",platform.platform())
 out("app_root_exists",APP.is_dir())
 out("prepare_script_exists",(APP/"backend"/"TSL_PREPARE_NINE_ENGINES.py").is_file())
 out("audit_script_exists",(APP/"backend"/"TSL_AUDIT_NINE_ENGINES_READONLY.py").is_file())
 out("base_python_exists",BASE_PY.is_file())
 out("runtime_root_exists",RUNTIME.is_dir())
 out("model_root_exists",MODEL_ROOT.is_dir())
 out("hf_cache_exists",HF_ROOT.is_dir())
 try:
  d=shutil.disk_usage(DATA if DATA.exists() else APP)
  out("disk_total_bytes",d.total); out("disk_free_bytes",d.free)
 except Exception as e: out("disk_usage_error",type(e).__name__)
 lim=cgroup(["/sys/fs/cgroup/memory.max","/sys/fs/cgroup/memory/memory.limit_in_bytes"])
 cur=cgroup(["/sys/fs/cgroup/memory.current","/sys/fs/cgroup/memory/memory.usage_in_bytes"])
 out("cgroup_memory_limit_bytes",lim if lim is not None else "unavailable")
 out("cgroup_memory_current_bytes",cur if cur is not None else "unavailable")
 out("cgroup_memory_headroom_bytes",max(0,lim-cur) if lim is not None and cur is not None else "unavailable")
 out("meminfo", " | ".join(x for x in read("/proc/meminfo",5000).splitlines() if x.startswith(("MemTotal:","MemAvailable:"))))
 base_info=inspect_python(BASE_PY)
 out('base_python_info',json.dumps({'version':base_info.get('version'),'error':base_info.get('error')} if base_info else 'MISSING',ensure_ascii=False))
 base_dists=base_info.get('dists',{}) if base_info else {}
 out('base_torch_version',base_dists.get('torch','MISSING'))
 out('base_torch_matches_protected',base_dists.get('torch') == PROTECTED_TORCH)
 envs={p.name:p for p in ENV_ROOT.iterdir() if p.is_dir()} if ENV_ROOT.is_dir() else {}
 out('environment_count',len(envs))
 env_infos={}
 for name in sorted({e['env'] for e in ENGINES}):
  p=envs.get(name)
  if not p:
   out('environment_'+name,'MISSING')
   continue
  info=inspect_python(p/'bin'/'python')
  env_infos[name]=info or {}
  if not info:
   out('environment_'+name,'PYTHON_MISSING')
   continue
  out('environment_'+name,'PRESENT')
  out('environment_'+name+'_python_version',info.get('version','unknown'))
  out('environment_'+name+'_torch_version',info.get('dists',{}).get('torch','NOT_VISIBLE'))
  out('environment_'+name+'_torch_matches_protected',info.get('dists',{}).get('torch') == PROTECTED_TORCH)
 for spec in ENGINES:
  print("--- "+spec["key"]+" ---")
  env=envs.get(spec["env"])
  info=env_infos.get(spec["env"],{})
  dists={norm(k):v for k,v in info.get("dists",{}).items()}
  missing=[x for x in spec["dists"] if norm(x) not in dists]
  if "torch" in spec["dists"] and dists.get("torch") != PROTECTED_TORCH:
   missing.append("torch=="+PROTECTED_TORCH+" (actual="+str(dists.get("torch","missing"))+")")
  out("environment",spec["env"])
  if spec.get("revision"): out("model_revision",spec["revision"])
  out("missing_distributions",", ".join(missing) if missing else "none_detected")
  out("checkpoint",json.dumps(model_report(spec["folder"],spec["model"]),ensure_ascii=False))
  if "tokenizer" in spec:
   out("tokenizer_checkpoint",json.dumps(model_report(spec["tokenizer_folder"],spec["tokenizer"]),ensure_ascii=False))
 state=RUNTIME/"engine-state"
 for name in ("nine-engine-preparation.json","nine-engine-preparation.txt","prepared-engines.json","nine-engine-preparation.lock"):
  p=state/name
  out("state_"+name, "exists" if p.exists() else "missing")
  if p.is_file() and p.suffix==".json":
   out("state_"+name+"_content",read(p,10000).replace("\n"," "))
 report_path=state/"nine-engine-preparation.json"
 try:
  prep_report=json.loads(read(report_path,200000))
  granite=prep_report.get("models",{}).get("granite_ttm_r2",{})
  resolution=granite.get("granite_dependency_resolution",{})
  selected=resolution.get("selected_packages",[])
  out("granite_selected_packages",json.dumps(selected,ensure_ascii=False) if selected else "NOT_RECORDED")
  out("granite_dependency_status",resolution.get("status","NOT_RECORDED"))
  out("preparation_report_version",prep_report.get("script_version","UNKNOWN"))
 except Exception as e:
  out("granite_dependency_report_error",type(e).__name__+": "+str(e))
 print("=== END READ-ONLY AUDIT ===")
 print("NETWORK=0 INSTALLS=0 DOWNLOADS=0 MODEL_IMPORTS=0 INFERENCE=0 TRADING=0 FILE_WRITES=0")
if __name__=="__main__": main()
