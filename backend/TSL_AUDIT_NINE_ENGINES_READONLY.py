#!/usr/bin/env python3
"""Read-only runtime audit for TSL_PREPARE_NINE_ENGINES.py v1.40.0.

No network, installs, downloads, ML imports, inference, broker calls, or writes.
Run on Blitz: cd /app && python backend/TSL_AUDIT_NINE_ENGINES_READONLY.py
"""
from __future__ import annotations
import os, sys, json, re, shutil, pathlib, platform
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

# Exact engine/model/environment/package mapping from preparation script v1.40.0.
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
def dist_names(site_dirs):
 found=set()
 for site in site_dirs:
  if not site.is_dir(): continue
  for p in list(site.glob("*.dist-info"))+list(site.glob("*.egg-info")):
   n=p.name.rsplit(".",1)[0]
   n=re.sub(r"-[0-9][^-]*$","",n)
   found.add(norm(n))
 return found
def env_sites(p):
 return list(p.glob("lib/python*/site-packages"))+list(p.glob("Lib/site-packages"))
def package_inventory(env):
 sites=env_sites(env)
 cfg=read(env/"pyvenv.cfg",2000).lower()
 if "include-system-site-packages = true" in cfg:
  for pattern in ("/usr/local/lib/python*/site-packages","/usr/lib/python*/site-packages","/opt/venv/lib/python*/site-packages"):
   sites.extend(pathlib.Path("/").glob(pattern.lstrip("/")))
 return dist_names(sites),sites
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
 out("script_target","TSL_PREPARE_NINE_ENGINES.py v1.40.0")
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
 base_dists,base_sites=package_inventory(RUNTIME/"venv")
 out("base_environment_site_packages",", ".join(map(str,base_sites)) or "none")
 out("base_torch_distribution", "torch" in base_dists)
 envs={p.name:p for p in ENV_ROOT.iterdir() if p.is_dir()} if ENV_ROOT.is_dir() else {}
 out("environment_count",len(envs))
 for name in sorted({e["env"] for e in ENGINES}):
  p=envs.get(name)
  if not p:
   out("environment_"+name,"MISSING")
   continue
  dists,sites=package_inventory(p)
  out("environment_"+name,"present")
  out("environment_"+name+"_python", (p/"bin"/"python").is_file())
  out("environment_"+name+"_missing_base_torch","torch" not in dists and "torch" not in base_dists)
  out("environment_"+name+"_site_packages",", ".join(map(str,sites)) or "none")
 for spec in ENGINES:
  print("--- "+spec["key"]+" ---")
  env=envs.get(spec["env"])
  dists,_=package_inventory(env) if env else (set(),[])
  missing=[x for x in spec["dists"] if norm(x) not in dists and not (x=="torch" and "torch" in base_dists)]
  out("environment",spec["env"])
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
 print("=== END READ-ONLY AUDIT ===")
 print("NETWORK=0 INSTALLS=0 DOWNLOADS=0 MODEL_IMPORTS=0 INFERENCE=0 TRADING=0 FILE_WRITES=0")
if __name__=="__main__": main()
