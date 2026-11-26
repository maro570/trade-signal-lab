#!/usr/bin/env python3
"""Trade Signal Lab read-only Blitz audit. No installs, downloads, imports of ML stacks, or writes."""
from __future__ import annotations
import os, sys, json, time, platform, pathlib, shutil, re
from datetime import datetime, timezone

APP_CANDIDATES = [pathlib.Path(os.getenv('TSL_APP_ROOT', '/app')), pathlib.Path.cwd()]
DATA = pathlib.Path('/app/data/tsl-ml-runtime')
HF = pathlib.Path(os.getenv('HF_HOME', '/app/data/huggingface'))
MODELS = {
 'chronos2': {'dists':['chronos-forecasting','torch','pandas'], 'modules':['chronos','torch','pandas'], 'weights':'models--amazon--chronos-2'},
 'granite_ttm': {'dists':['granite-tsfm','torch','transformers'], 'modules':['tsfm_public','torch','transformers'], 'weights':'models--ibm-granite--granite-timeseries-ttm-r2'},
 'kronos': {'dists':['torch','pandas'], 'modules':['torch','pandas'], 'weights':'models--NeoQuasar--Kronos-small', 'extra_weights':['models--NeoQuasar--Kronos-Tokenizer-base']},
 'timesfm': {'dists':['timesfm','torch'], 'modules':['timesfm','torch'], 'weights':'models--google--timesfm-2.5-200m-pytorch'},
 'tirex': {'dists':['tirex-ts','torch'], 'modules':['tirex','torch'], 'weights':'models--NX-AI--TiRex'},
 'moirai': {'dists':['uni2ts','gluonts','torch'], 'modules':['uni2ts','gluonts','torch'], 'weights':'models--Salesforce--moirai-2.0-R-small'},
 'sundial': {'dists':['transformers','torch'], 'modules':['transformers','torch'], 'weights':'models--thuml--sundial-base-128m'},
 'toto': {'dists':['toto-models','torch'], 'modules':['toto2','torch'], 'weights':'models--Datadog--Toto-2.0-22m'},
}

def line(k,v): print(f'{k}: {v}')
def read_text(p, limit=12000):
    try: return pathlib.Path(p).read_text(errors='replace')[:limit]
    except Exception: return ''
def norm(s): return re.sub(r'[-_.]+','-',s).lower()
def dist_names(site):
    out=set()
    try:
        for p in pathlib.Path(site).glob('*.dist-info'):
            n=p.name[:-10].rsplit('-',1)[0]
            out.add(norm(n))
        for p in pathlib.Path(site).glob('*.egg-info'):
            out.add(norm(p.name[:-9].rsplit('-',1)[0]))
    except Exception: pass
    return out
def env_site_dirs(env):
    p=pathlib.Path(env)
    return list(p.glob('lib/python*/site-packages')) + list(p.glob('Lib/site-packages'))
def env_report(env):
    p=pathlib.Path(env)
    cfg=read_text(p/'pyvenv.cfg',3000).strip().replace('\n','; ')
    py=p/'bin/python'
    if not py.exists(): py=p/'Scripts/python.exe'
    try: resolved=str(py.resolve()) if py.exists() else 'MISSING'
    except Exception: resolved='UNRESOLVED'
    sites=env_site_dirs(p)
    dists=set()
    for site in sites: dists |= dist_names(site)
    if 'include-system-site-packages = true' in cfg.lower():
        for pattern in ['/usr/local/lib/python*/site-packages','/usr/lib/python*/site-packages','/usr/lib64/python*/site-packages','/opt/venv/lib/python*/site-packages']:
            for site in pathlib.Path('/').glob(pattern.lstrip('/')):
                dists |= dist_names(site)
    line(f'  ENV {p}', f'python={resolved}; cfg={cfg or "MISSING"}')
    line('    detected_distributions', ', '.join(sorted(dists)) if dists else '(none found)')
    return dists

def cgroup_value(paths):
    for p in paths:
        s=read_text(p,100).strip()
        if s and s != 'max':
            try: return int(s)
            except Exception: pass
    return None

def weights_info(folder):
    p=HF/'hub'/folder
    if not p.is_dir(): return 'cache folder absent'
    suffixes={'.safetensors','.bin','.pt','.pth','.ckpt','.msgpack'}
    found=[]
    try:
        scanned=0
        for root,dirs,files in os.walk(p):
            scanned += 1
            if scanned > 2500: break
            dirs[:] = dirs[:80]
            for f in files:
                if pathlib.Path(f).suffix.lower() in suffixes:
                    found.append(str(pathlib.Path(root)/f))
                    if len(found)>=6: return f'{len(found)}+ weight file(s); examples='+'; '.join(found[:3])
    except Exception as e: return f'cache scan error: {type(e).__name__}'
    return ('weight files found: '+'; '.join(found)) if found else 'folder exists but no recognized weight file found'

def main():
    print('=== TRADE SIGNAL LAB: READ-ONLY SERVER AUDIT ===')
    line('timestamp_utc', datetime.now(timezone.utc).isoformat())
    line('python_running_audit', sys.version.replace('\n',' '))
    line('platform', platform.platform())
    line('cwd', pathlib.Path.cwd())
    app=None
    for c in APP_CANDIDATES:
        if (c/'backend'/'main.py').is_file(): app=c; break
        if c.name=='backend' and (c/'main.py').is_file(): app=c.parent; break
    line('app_root_detected', app or 'NOT FOUND at /app or current directory')
    if app:
        backend=app/'backend'
        line('backend_main_py', (backend/'main.py').is_file())
        for f in ['chronos2_research.py','ttm_research.py','foundation_models_research.py','model_runtime_diagnostics.py']:
            line('backend_file_'+f, (backend/f).is_file())
        for f in ['requirements-ml-chronos2.txt','requirements-ml-ttm.txt','requirements-ml-timesfm.txt','requirements-ml-tirex.txt','requirements-ml-moirai.txt','requirements-ml-sundial.txt','requirements-ml-toto.txt','requirements-ml-kronos.txt']:
            p=backend/f
            if p.exists():
                content=read_text(p,4000)
                line('requirements_'+f, 'PRESENT; '+ ' | '.join(x.strip() for x in content.splitlines() if x.strip() and not x.lstrip().startswith('#')))
            else: line('requirements_'+f,'MISSING')
        head=read_text(app/'.git'/'HEAD',500).strip()
        line('git_head',head or 'not available in deployment')
    else: backend=None
    line('runtime_data_root', f'{DATA} exists={DATA.exists()}')
    if DATA.exists():
        try:
            du=shutil.disk_usage(DATA)
            line('disk_total_free_bytes', f'{du.total} / {du.free}')
        except Exception as e: line('disk_usage_error',type(e).__name__)
    else:
        try:
            du=shutil.disk_usage('/app/data'); line('disk_app_data_total_free_bytes',f'{du.total} / {du.free}')
        except Exception as e: line('disk_usage_error',type(e).__name__)
    memtotal=memavail=None
    for row in read_text('/proc/meminfo',10000).splitlines():
        if row.startswith('MemTotal:'): memtotal=row
        if row.startswith('MemAvailable:'): memavail=row
    line('proc_meminfo_total',memtotal or 'unavailable')
    line('proc_meminfo_available',memavail or 'unavailable')
    lim=cgroup_value(['/sys/fs/cgroup/memory.max','/sys/fs/cgroup/memory/memory.limit_in_bytes'])
    cur=cgroup_value(['/sys/fs/cgroup/memory.current','/sys/fs/cgroup/memory/memory.usage_in_bytes'])
    line('cgroup_memory_limit_bytes',lim if lim is not None else 'unavailable')
    line('cgroup_memory_current_bytes',cur if cur is not None else 'unavailable')
    line('cgroup_memory_headroom_bytes',lim-cur if lim is not None and cur is not None else 'unavailable')
    line('HF_HOME',f'{HF} exists={HF.exists()}')
    envs=[]
    if DATA.exists():
        for candidate in [DATA/'venv',DATA/'model-envs']:
            if candidate.is_dir():
                if (candidate/'pyvenv.cfg').is_file(): envs.append(candidate)
                else:
                    try: envs.extend(x.parent for x in candidate.glob('*/pyvenv.cfg'))
                    except Exception: pass
        for candidate in DATA.glob('env-*'):
            if (candidate/'pyvenv.cfg').is_file(): envs.append(candidate)
    # Known legacy locations from previous server diagnostics.
    for candidate in [DATA/'model-envs'/'chronos2',DATA/'model-envs'/'granite_ttm',DATA/'model-envs'/'env-granite_ttm']:
        if candidate.exists(): envs.append(candidate)
    unique=[]
    seen=set()
    for e in envs:
        try: key=str(e.resolve())
        except Exception: key=str(e)
        if key not in seen: seen.add(key); unique.append(e)
    line('virtual_environment_count',len(unique))
    env_dists={}
    for e in unique: env_dists[str(e)]=env_report(e)
    # Base interpreter metadata is read from the venv's site-packages; no package is imported.
    for model,spec in MODELS.items():
        print(f'--- MODEL {model} ---')
        for env,dists in env_dists.items():
            present=[x for x in spec['dists'] if norm(x) in dists]
            line('  '+pathlib.Path(env).name, f'distributions={present or "none"}; complete={len(present)==len(spec["dists"])}')
        line('  HF_checkpoint_cache',weights_info(spec['weights']))
        for extra in spec.get('extra_weights',[]): line('  HF_extra_cache',weights_info(extra))
    kronos=DATA/'upstream'/'Kronos'
    line('Kronos_upstream_path',f'{kronos} exists={kronos.exists()} model.py={(kronos/"model.py").is_file()} model/__init__.py={(kronos/"model"/"__init__.py").is_file()}')
    state=DATA/'engine-state'
    line('engine_state_dir',f'{state} exists={state.exists()}')
    if state.is_dir():
        for p in sorted(state.glob('*.state')):
            s=read_text(p,1500).strip().replace('\n',' | ')
            line('  state_'+p.name,s)
    logs=DATA/'engine-logs'
    line('engine_logs_dir',f'{logs} exists={logs.exists()}')
    if logs.is_dir():
        for p in sorted(logs.glob('*.log')):
            try: line('  log_'+p.name,f'bytes={p.stat().st_size}; modified={datetime.fromtimestamp(p.stat().st_mtime,timezone.utc).isoformat()}')
            except Exception: pass
    # Identify backend process without dumping its full command line or environment.
    proc_hits=[]
    try:
        for p in pathlib.Path('/proc').iterdir():
            if not p.name.isdigit(): continue
            cmd=read_text(p/'cmdline',2000).replace('\x00',' ')
            if 'uvicorn' in cmd or ('main:app' in cmd): proc_hits.append(f'pid={p.name}; process={cmd[:180]}')
    except Exception: pass
    line('backend_processes', ' | '.join(proc_hits[:8]) if proc_hits else 'no uvicorn/main:app process visible')
    print('=== AUDIT END ===')
    print('READ_ONLY=true | INSTALLS=0 | DOWNLOADS=0 | FILE_WRITES=0 | MODEL_IMPORTS=0 | INFERENCE_RUNS=0 | BROKER_ORDERS=0')

if __name__=='__main__': main()
