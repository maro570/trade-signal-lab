import os
import sys
import json
import shutil
import pathlib
import subprocess
import traceback
import datetime
import urllib.request
import zipfile
import io

ROOT = pathlib.Path("/app/data/tsl-ml-runtime")
DATA = pathlib.Path("/app/data")
MODELS = DATA / "models"
CACHE = DATA / "hf-cache"
REPORT = ROOT / "all-engines-status.json"
LOG = ROOT / "all-engines.log"
MIN_FREE = 2 * 1024**3
BASE_PY = sys.executable

os.environ.update({
    "HF_HOME": str(CACHE),
    "HF_HUB_CACHE": str(CACHE),
    "HF_HUB_DISABLE_TELEMETRY": "1",
    "PIP_NO_CACHE_DIR": "1",
    "TOKENIZERS_PARALLELISM": "false",
})
ROOT.mkdir(parents=True, exist_ok=True)
MODELS.mkdir(parents=True, exist_ok=True)
CACHE.mkdir(parents=True, exist_ok=True)

def log(message):
    line = datetime.datetime.now(datetime.timezone.utc).isoformat() + " " + str(message)
    print(line, flush=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(line + "\n")

def free_space():
    return shutil.disk_usage(DATA).free

def save():
    REPORT.write_text(json.dumps(STATE, indent=2, ensure_ascii=False), encoding="utf-8")

def run(args, timeout=2400):
    log("RUN " + " ".join(map(str, args)))
    p = subprocess.run(
        list(map(str, args)),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=timeout,
        env=os.environ.copy()
    )
    output = p.stdout or ""
    if output:
        with LOG.open("a", encoding="utf-8") as f:
            f.write(output[-10000:] + "\n")
    if p.returncode:
        raise RuntimeError("COMMAND_FAILED " + str(p.returncode) + ": " + output[-1800:])
    return output

ENGINES = {
    "kronos": {
        "requirements": "requirements-ml-kronos.txt",
        "imports": ["model"],
        "repos": ["NeoQuasar/Kronos-mini", "NeoQuasar/Kronos-Tokenizer-2k"],
    },
    "granite_ttm": {
        "requirements": "requirements-ml-ttm.txt",
        "imports": ["tsfm_public"],
        "repos": ["ibm-granite/granite-timeseries-ttm-r2"],
    },
    "toto": {
        "requirements": "requirements-ml-toto.txt",
        "imports": ["toto2"],
        "repos": ["Datadog/Toto-2.0-22m"],
    },
    "chronos2": {
        "requirements": "requirements-ml-chronos2.txt",
        "imports": ["chronos"],
        "repos": ["amazon/chronos-2"],
    },
    "tirex": {
        "requirements": "requirements-ml-tirex.txt",
        "imports": ["tirex"],
        "repos": ["NX-AI/TiRex"],
    },
    "sundial": {
        "requirements": "requirements-ml-sundial.txt",
        "imports": ["transformers"],
        "repos": ["thuml/sundial-base-128m"],
    },
    "moirai": {
        "requirements": "requirements-ml-moirai.txt",
        "imports": ["uni2ts"],
        "repos": ["Salesforce/moirai-2.0-R-small"],
    },
    "timesfm": {
        "requirements": "requirements-ml-timesfm.txt",
        "imports": ["timesfm"],
        "repos": ["google/timesfm-2.5-200m-pytorch"],
    },
}

def find_requirement(filename):
    candidates = [
        pathlib.Path("/app/backend") / filename,
        pathlib.Path("/app/backend/legacy/optional-model-requirements") / filename,
        pathlib.Path("/app") / filename,
        pathlib.Path.cwd() / "backend" / filename,
    ]
    for item in candidates:
        if item.is_file():
            return item
    raise FileNotFoundError("Missing requirements file: " + filename)

def hf_snapshot(env_python, repo, local_only=False):
    code = (
        "from huggingface_hub import snapshot_download; "
        "print(snapshot_download(repo_id=" + repr(repo) +
        ", cache_dir=" + repr(str(CACHE)) +
        (", local_files_only=True" if local_only else "") + "))"
    )
    output = run([env_python, "-c", code], timeout=2400)
    lines = [x.strip() for x in output.splitlines() if x.strip()]
    if not lines:
        raise RuntimeError("snapshot_download returned no path for " + repo)
    return lines[-1]

def install_kronos_source(env_python):
    source = DATA / "kronos-source"
    source.mkdir(exist_ok=True)
    repo = None
    for candidate in source.rglob("model.py"):
        repo = candidate.parent
        break
    if repo is None:
        urls = [
            "https://codeload.github.com/shiyu-coder/Kronos/zip/refs/heads/main",
            "https://codeload.github.com/shiyu-coder/Kronos/zip/refs/heads/master",
        ]
        last_error = None
        for url in urls:
            try:
                raw = urllib.request.urlopen(url, timeout=120).read()
                with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                    archive.extractall(source)
                break
            except Exception as exc:
                last_error = exc
        for candidate in source.rglob("model.py"):
            repo = candidate.parent
            break
        if repo is None:
            raise RuntimeError("Could not locate Kronos model.py: " + repr(last_error))
    site_output = run([env_python, "-c", "import site; print(site.getsitepackages()[0])"])
    site_path = [x.strip() for x in site_output.splitlines() if x.strip()][-1]
    pathlib.Path(site_path, "trade_signal_lab_kronos.pth").write_text(str(repo), encoding="utf-8")
    req = repo / "requirements.txt"
    if req.is_file():
        run([env_python, "-m", "pip", "install", "--no-cache-dir", "-r", req], timeout=1800)
    return str(repo)

def process_engine(name, spec):
    result = {
        "state": "starting",
        "weights": {},
        "imports": {},
        "inference_tested": False,
        "inference_status": "not_tested",
    }
    STATE["models"][name] = result
    save()

    if free_space() < MIN_FREE:
        raise RuntimeError("Safety stop: free disk space below 2 GiB")

    env_dir = ROOT / ("env-" + name)
    env_python = env_dir / "bin" / "python"
    if not env_python.exists():
        run([BASE_PY, "-m", "venv", "--system-site-packages", env_dir], timeout=300)

    run([env_python, "-m", "pip", "install", "--no-cache-dir", "huggingface_hub>=0.26"], timeout=600)
    req = find_requirement(spec["requirements"])
    if name != "kronos":
        run([env_python, "-m", "pip", "install", "--no-cache-dir", "-r", req], timeout=2400)
    else:
        result["kronos_source"] = install_kronos_source(env_python)

    for repo in spec["repos"]:
        if free_space() < MIN_FREE:
            raise RuntimeError("Safety stop before checkpoint download: less than 2 GiB free")
        log("Checking Hugging Face cache: " + repo)
        try:
            path = hf_snapshot(env_python, repo, local_only=True)
            status = "reused_hf_cache"
        except Exception:
            log("Downloading checkpoint: " + repo)
            path = hf_snapshot(env_python, repo, local_only=False)
            status = "downloaded_or_resumed"
        result["weights"][repo] = {"state": status, "path": path}
        save()

    for module in spec["imports"]:
        try:
            run([env_python, "-c",
                 "import importlib; importlib.import_module(" + repr(module) + ")"],
                timeout=300)
            result["imports"][module] = "passed"
        except Exception as exc:
            result["imports"][module] = "failed: " + repr(exc)

    failed = [key for key, value in result["imports"].items() if value != "passed"]
    result["state"] = "installed_imports_passed" if not failed else "installed_imports_failed"
    result["environment"] = str(env_dir)
    save()
    return result

STATE = {
    "state": "running",
    "execution": "research_only_no_broker_orders",
    "started_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    "base_python": BASE_PY,
    "models": {},
    "inference_policy": {
        "all_inference_tests": "not_performed_by_this_installer",
        "timesfm": "inference_deferred_due_to_1.5GB_server_memory_limit",
    },
    "warnings": [
        "Installation and import checks do not prove forecasting readiness.",
        "TimesFM inference is deferred due to server memory constraints.",
        "Moirai 2.0-R-Small is licensed CC-BY-NC-4.0; non-commercial use only.",
        "Existing /app/data/models folders are inventoried but are not assumed to be valid Hugging Face cache snapshots.",
        "Live trading is not enabled or modified.",
    ],
}

LOG.write_text("", encoding="utf-8")
log("Starting eight-engine worker; execution=research_only_no_broker_orders")
try:
    check = subprocess.run(
        [BASE_PY, "-c", "import torch; print(torch.__version__)"],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
    )
    if check.returncode != 0:
        raise RuntimeError("Base Python cannot import torch; refusing to reinstall base torch")
    STATE["base_torch"] = check.stdout.strip()
    STATE["initial_free_bytes"] = free_space()
    STATE["existing_model_directories"] = {
        p.name: {
            "files": sum(1 for f in p.rglob("*") if f.is_file()),
            "bytes": sum(f.stat().st_size for f in p.rglob("*") if f.is_file()),
        }
        for p in MODELS.iterdir() if p.is_dir()
    }
    save()

    for engine_name, engine_spec in ENGINES.items():
        try:
            log("ENGINE START " + engine_name)
            process_engine(engine_name, engine_spec)
            log("ENGINE FINISHED " + engine_name)
        except Exception as exc:
            STATE["models"].setdefault(engine_name, {})
            STATE["models"][engine_name].update({
                "state": "failed_or_stopped",
                "error": repr(exc),
                "traceback": traceback.format_exc()[-5000:],
            })
            log("ENGINE FAILED " + engine_name + ": " + repr(exc))
            save()
            if free_space() < MIN_FREE:
                STATE["state"] = "stopped_low_disk"
                break

    if STATE["state"] == "running":
        states = [v.get("state") for v in STATE["models"].values()]
        STATE["state"] = (
            "installation_finished_with_warnings"
            if any(value != "installed_imports_passed" for value in states)
            else "installation_and_import_checks_finished"
        )
except Exception as exc:
    STATE["state"] = "failed"
    STATE["error"] = repr(exc)
    STATE["traceback"] = traceback.format_exc()[-7000:]
    log("FATAL " + repr(exc))

STATE["finished_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
STATE["final_free_bytes"] = free_space()
save()
log("WORKER FINISHED: " + STATE["state"])
