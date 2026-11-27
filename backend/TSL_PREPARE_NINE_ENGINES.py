#!/usr/bin/env python3
# ================================================================
# TRADE SIGNAL LAB — NINE ENGINE PREPARATION
# Version: 1.40.6
#
# Run ONLY on Blitz server.
# Python 3.12 / protected torch 2.5.1+cpu
# CPU only / sequential installation / sequential resumable downloads.
#
# This script PREPARES dependencies, source code and model weights.
# It DOES NOT load models, run forecasts, benchmark, or trade.
# ================================================================

from __future__ import annotations

import os
import sys
import fcntl
import json
import time
import shutil
import subprocess
import traceback
from pathlib import Path
from datetime import datetime, timezone

# -------------------- FIXED SERVER PATHS --------------------

APP = Path("/app")
DATA = APP / "data"
RUNTIME = DATA / "tsl-ml-runtime"
STATE = RUNTIME / "engine-state"
ENV_ROOT = RUNTIME / "model-envs"
SOURCE_ROOT = RUNTIME / "sources"
MODEL_ROOT = DATA / "models"
HF_ROOT = DATA / "hf-cache"

BASE_PYTHON = RUNTIME / "venv" / "bin" / "python"

REPORT_JSON = STATE / "nine-engine-preparation.json"
REPORT_TXT = STATE / "nine-engine-preparation.txt"
LOG_FILE = STATE / "nine-engine-preparation.log"
LOCK_FILE = STATE / "nine-engine-preparation.lock"
TORCH_CONSTRAINT = STATE / "torch-constraint.txt"
MANIFEST = STATE / "prepared-engines.json"

PROTECTED_TORCH = "2.5.1+cpu"
REQUIRED_PYTHON = (3, 12)

# Preserve at least this much free disk space.
DISK_RESERVE = 650 * 1024 * 1024

# Do not start another large operation below this memory headroom.
MIN_MEMORY_MB = 350

# One operation at a time.
PIP_TIMEOUT = 1800
DOWNLOAD_TIMEOUT = 3600

LOCKED = False
RESULTS = {}
ENV_STATUS = {}
STARTED = datetime.now(timezone.utc).isoformat()


# -------------------- MODEL DEFINITIONS --------------------

ENGINES = [
    {
        "key": "chronos_bolt_tiny",
        "environment": "chronos",
        "model_id": "amazon/chronos-bolt-tiny",
        "folder": "chronos-bolt-tiny",
        "packages": [
            "chronos-forecasting>=2.0,<3.0",
            "pandas>=2,<4",
            "huggingface_hub>=0.30,<2",
        ],
        "modules": ["chronos", "pandas", "huggingface_hub"],
        "license": "Apache-2.0",
    },
    {
        "key": "chronos_2",
        "environment": "chronos",
        "model_id": "amazon/chronos-2",
        "folder": "chronos-2",
        "packages": [
            "chronos-forecasting>=2.0,<3.0",
            "pandas>=2,<4",
            "huggingface_hub>=0.30,<2",
        ],
        "modules": ["chronos", "pandas", "huggingface_hub"],
        "license": "Apache-2.0",
    },
    {
        "key": "granite_ttm_r2",
        "environment": "granite",
        "model_id": "ibm-granite/granite-timeseries-ttm-r2",
        "revision": "512-96-r2",
        "folder": "granite-ttm-r2",
        "packages": [],
        "modules": ["tsfm_public", "transformers", "huggingface_hub"],
        "license": "Apache-2.0",
        "granite": True,
    },
    {
        "key": "kronos_mini",
        "environment": "kronos",
        "model_id": "NeoQuasar/Kronos-mini",
        "folder": "kronos-mini",
        "packages": [
            "numpy",
            "pandas==2.2.2",
            "einops==0.8.1",
            "huggingface_hub==0.33.1",
            "matplotlib==3.9.3",
            "tqdm==4.67.1",
            "safetensors==0.6.2",
        ],
        "modules": ["torch", "pandas", "einops", "huggingface_hub", "safetensors"],
        "license": "MIT",
        "tokenizer": {
            "model_id": "NeoQuasar/Kronos-Tokenizer-2k",
            "folder": "kronos-tokenizer",
        },
    },
    {
        "key": "toto_2_22m",
        "environment": "toto",
        "model_id": "Datadog/Toto-2.0-22m",
        "folder": "toto-2.0-22m",
        "packages": [
            "toto-models==1.0.0",
            "huggingface_hub>=0.30,<2",
        ],
        "modules": ["toto2", "huggingface_hub"],
        "license": "Apache-2.0",
    },
    {
        "key": "toto_2_4m",
        "environment": "toto",
        "model_id": "Datadog/Toto-2.0-4m",
        "folder": "toto-2.0-4m",
        "packages": [
            "toto-models==1.0.0",
            "huggingface_hub>=0.30,<2",
        ],
        "modules": ["toto2", "huggingface_hub"],
        "license": "Apache-2.0",
    },
    {
        "key": "tirex",
        "environment": "tirex",
        "model_id": "NX-AI/TiRex",
        "folder": "tirex",
        "packages": [
            "tirex-ts>=0.1.0",
            "huggingface_hub>=0.30,<2",
        ],
        "modules": ["tirex", "huggingface_hub"],
        "license": "NX-AI Community License",
    },
    {
        "key": "moirai_2_r_small",
        "environment": "moirai",
        "model_id": "Salesforce/moirai-2.0-R-small",
        "folder": "moirai-2.0-r-small",
        "packages": [
            "uni2ts>=2.0.0",
            "gluonts>=0.14",
            "huggingface_hub>=0.30,<2",
        ],
        "modules": ["uni2ts", "gluonts", "huggingface_hub"],
        "license": "CC-BY-NC-4.0; non-commercial use only",
    },
    {
        "key": "sundial_base_128m",
        "environment": "sundial",
        "model_id": "thuml/sundial-base-128m",
        "folder": "sundial-base-128m",
        "packages": [
            "transformers==4.40.1",
            "huggingface_hub>=0.30,<2",
        ],
        "modules": ["transformers", "huggingface_hub"],
        "license": "Apache-2.0",
        "conditional_memory": True,
    },
]

# Granite candidates are checked sequentially by pip resolver against protected Torch.
GRANITE_CANDIDATES = [
    ["granite-tsfm==0.3.4", "transformers==4.56.0", "huggingface_hub>=0.30,<2"],
    ["granite-tsfm==0.3.3", "transformers==4.56.0", "huggingface_hub>=0.30,<2"],
    ["granite-tsfm==0.3.2", "transformers==4.56.0", "huggingface_hub>=0.30,<2"],
]


# -------------------- GENERAL UTILITIES --------------------

def now():
    return datetime.now(timezone.utc).isoformat()


def log(message):
    line = f"[{now()}] {message}"
    print(line, flush=True)
    STATE.mkdir(parents=True, exist_ok=True)
    with LOG_FILE.open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def save_json(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(
        json.dumps(obj, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    os.replace(temp, path)


def run(command, timeout=900, env=None):
    try:
        p = subprocess.run(
            [str(x) for x in command],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=timeout,
            env=env,
            check=False,
        )
        return p.returncode, p.stdout[-16000:]
    except subprocess.TimeoutExpired as exc:
        output = exc.stdout or ""
        if isinstance(output, bytes):
            output = output.decode(errors="replace")
        return 124, str(output)[-5000:] + "\nTIMEOUT"
    except Exception as exc:
        return 125, repr(exc)


def free_disk_bytes():
    return shutil.disk_usage(DATA).free


def memory_status():
    limit = None
    current = None
    available = None

    try:
        limit_text = Path("/sys/fs/cgroup/memory.max").read_text().strip()
        current_text = Path("/sys/fs/cgroup/memory.current").read_text().strip()
        if limit_text != "max":
            limit = int(limit_text)
            current = int(current_text)
    except Exception:
        pass

    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                available = int(line.split()[1]) // 1024
                break
    except Exception:
        pass

    if limit is not None and current is not None:
        headroom = max(0, (limit - current) // (1024 * 1024))
    elif available is not None:
        headroom = available
    else:
        headroom = None

    return {
        "limit_mb": limit // (1024 * 1024) if limit is not None else None,
        "current_mb": current // (1024 * 1024) if current is not None else None,
        "headroom_mb": headroom,
        "memavailable_mb": available,
    }


def resource_gate(operation):
    disk = free_disk_bytes()
    memory = memory_status()

    if disk < DISK_RESERVE:
        raise RuntimeError(
            f"{operation}: disk reserve reached; "
            f"free={disk // (1024 * 1024)} MB"
        )

    if memory["headroom_mb"] is not None and memory["headroom_mb"] < MIN_MEMORY_MB:
        raise RuntimeError(
            f"{operation}: insufficient memory headroom; "
            f"available={memory['headroom_mb']} MB"
        )


def environment_path(name):
    return ENV_ROOT / name


def environment_python(name):
    return environment_path(name) / "bin" / "python"


def create_environment(name):
    py = environment_python(name)
    env_dir = environment_path(name)

    if not py.exists():
        log(f"Creating isolated environment: {name}")
        rc, output = run(
            [
                BASE_PYTHON,
                "-m",
                "venv",
                "--system-site-packages",
                env_dir,
            ],
            timeout=300,
        )
        if rc != 0 or not py.exists():
            raise RuntimeError(
                f"Environment creation failed for {name}: {output[-3000:]}"
            )

    # A venv created by another venv does NOT automatically inherit the
    # parent venv's site-packages. Expose the persistent base runtime through
    # a local .pth file so protected Torch 2.5.1+cpu is visible without
    # reinstalling or copying the large Torch wheel into every child env.
    # Resolve the directory that actually provides Torch. sysconfig's
    # purelib can differ when the base runtime imports Torch through an
    # injected PYTHONPATH, which caused child venvs to miss the protected wheel.
    rc, output = run(
        [
            BASE_PYTHON,
            "-c",
            "import pathlib,torch; print(pathlib.Path(torch.__file__).resolve().parent.parent)",
        ],
        timeout=90,
    )
    if rc != 0:
        raise RuntimeError("Cannot locate the installed Torch package: " + output[-2000:])
    base_site = Path(output.strip().splitlines()[-1]).resolve()
    if not base_site.is_dir() or not (base_site / "torch").is_dir():
        raise RuntimeError(f"Actual Torch site-packages directory missing: {base_site}")

    child_sites = list((env_dir / "lib").glob("python*/site-packages"))
    if len(child_sites) != 1 or not child_sites[0].is_dir():
        raise RuntimeError(
            f"Cannot uniquely locate child site-packages for {name}: {child_sites}"
        )

    link_file = child_sites[0] / "tsl-base-runtime.pth"
    expected = str(base_site) + "\n"
    # This is our dedicated .pth file; refresh it when a previous failed run
    # recorded the wrong site-packages path.
    if not link_file.exists() or link_file.read_text(encoding="utf-8") != expected:
        link_file.write_text(expected, encoding="utf-8")

    if link_file.read_text(encoding="utf-8") != expected:
        raise RuntimeError(f"Base-runtime link verification failed: {link_file}")

    # Verify from the child interpreter before returning the environment.
    rc, output = run(
        [py, "-c", "import torch; print(torch.__version__)"],
        timeout=90,
    )
    if rc != 0 or output.strip().splitlines()[-1] != PROTECTED_TORCH:
        raise RuntimeError(
            f"Child environment cannot import protected Torch {PROTECTED_TORCH}: "
            + output[-2000:]
        )

    log(f"Environment ready with isolated packages + shared base runtime: {name}")
    return py


def make_constraint():
    STATE.mkdir(parents=True, exist_ok=True)

    TORCH_CONSTRAINT.write_text(
        f"torch=={PROTECTED_TORCH}\n",
        encoding="utf-8",
    )

    expected = f"torch=={PROTECTED_TORCH}\n"
    if TORCH_CONSTRAINT.read_text(encoding="utf-8") != expected:
        raise RuntimeError("Torch constraint verification failed.")

    log("Protected Torch constraint created and verified.")


def verify_torch(python):
    rc, output = run(
        [
            python,
            "-c",
            "import torch; print(torch.__version__)",
        ],
        timeout=90,
    )

    if rc != 0:
        raise RuntimeError("Cannot import Torch: " + output[-2000:])

    version = output.strip().splitlines()[-1]

    if version != PROTECTED_TORCH:
        raise RuntimeError(
            f"Torch protection violation: expected {PROTECTED_TORCH}, "
            f"found {version}"
        )

    return version


# -------------------- DEPENDENCY INSTALLATION --------------------

def pip_environment():
    env = os.environ.copy()
    env.update({
        "PIP_CONSTRAINT": str(TORCH_CONSTRAINT),
        "HF_HOME": str(HF_ROOT),
        "HUGGINGFACE_HUB_CACHE": str(HF_ROOT / "hub"),
        "HF_HUB_DISABLE_TELEMETRY": "1",
        "TOKENIZERS_PARALLELISM": "false",
        "OMP_NUM_THREADS": "1",
        "MKL_NUM_THREADS": "1",
        "OPENBLAS_NUM_THREADS": "1",
        "PYTHONUNBUFFERED": "1",
    })
    return env


def resolve_and_install(python, packages, label):
    if not packages:
        return

    resource_gate("Dependency installation")

    env = pip_environment()

    command = [
        python,
        "-m", "pip", "install",
        "--disable-pip-version-check",
        "--no-input",
        "--no-cache-dir",
        "--constraint", TORCH_CONSTRAINT,
    ]

    # First resolve without modifying the environment.
    rc, output = run(
        command + ["--dry-run"] + packages,
        timeout=PIP_TIMEOUT,
        env=env,
    )

    if rc != 0:
        raise RuntimeError(
            f"{label}: dependency resolution failed:\n{output[-5000:]}"
        )

    # Install sequentially only after successful dependency resolution.
    rc, output = run(
        command + packages,
        timeout=PIP_TIMEOUT,
        env=env,
    )

    if rc != 0:
        raise RuntimeError(
            f"{label}: installation failed:\n{output[-5000:]}"
        )

    verify_torch(python)
    log(f"{label}: dependencies installed; protected Torch unchanged.")


def prepare_granite(python):
    errors = []

    for candidate in GRANITE_CANDIDATES:
        log("Checking Granite compatibility: " + " ".join(candidate))

        try:
            resolve_and_install(python, candidate, "Granite TTM")
            return {
                "status": "DEPENDENCIES_READY",
                "selected_packages": candidate,
            }
        except Exception as exc:
            errors.append({
                "candidate": candidate,
                "error": str(exc)[-2500:],
            })

    raise RuntimeError(
        "No tested Granite release candidate resolved against "
        f"Torch {PROTECTED_TORCH}. Attempts: {json.dumps(errors)}"
    )


def prepare_kronos_source():
    repo = SOURCE_ROOT / "Kronos"
    repo_url = "https://github.com/shiyu-coder/Kronos.git"

    legacy_repo = DATA / "kronos-source" / "Kronos-master"
    required_relative = ("model/kronos.py", "model/module.py", "requirements.txt")
    legacy_complete = all((legacy_repo / item).is_file() for item in required_relative)
    target_complete = all((repo / item).is_file() for item in required_relative)

    # Prefer the already-downloaded, complete source even when an earlier
    # interrupted clone left a partial target directory behind.
    if legacy_complete and not target_complete:
        resource_gate("Kronos legacy source reuse")
        repo.parent.mkdir(parents=True, exist_ok=True)
        if repo.exists():
            shutil.rmtree(repo)
        shutil.copytree(legacy_repo, repo)
        log("Reused the verified local Kronos source; no Git executable required.")

    candidates = [
        repo / "model" / "kronos.py",
        repo / "model" / "module.py",
        repo / "requirements.txt",
    ]

    found = [str(p) for p in candidates if p.is_file()]

    # Support resuming/recovering if an earlier git clone was interrupted.
    if repo.exists() and not found:
        if (repo / ".git").is_dir():
            resource_gate("Kronos source resume")
            log("Resuming incomplete Kronos git checkout.")
            rc, output = run(
                ["git", "-C", repo, "fetch", "--depth", "1", "origin"],
                timeout=900,
            )
            if rc == 0:
                run(["git", "-C", repo, "reset", "--hard", "FETCH_HEAD"], timeout=120)
            found = [str(p) for p in candidates if p.is_file()]

        if not found:
            log("Removing broken partial Kronos source checkout before re-cloning.")
            shutil.rmtree(repo, ignore_errors=True)

    if not repo.exists():
        resource_gate("Kronos source download")
        log("Cloning official Kronos source.")

        rc, output = run(
            ["git", "clone", "--depth", "1", repo_url, repo],
            timeout=900,
        )

        if rc != 0:
            raise RuntimeError(
                "Kronos source clone failed: " + output[-4000:]
            )

    found = [str(p) for p in candidates if p.is_file()]

    required = [
        repo / "model" / "kronos.py",
        repo / "model" / "module.py",
        repo / "requirements.txt",
    ]
    missing = [str(x) for x in required if not x.is_file()]
    if missing:
        raise RuntimeError(
            "Official Kronos source checkout is incomplete; missing: "
            + ", ".join(missing)
        )

    return {
        "repository": str(repo),
        "source_files": [str(x) for x in required],
        "status": "OFFICIAL_SOURCE_AND_REQUIREMENTS_PRESENT",
    }


# -------------------- MODEL WEIGHT DOWNLOADS --------------------

def inspect_checkpoint_files(destination, allow_no_config=False):
    weights = []
    for pattern in (
        "*.safetensors",
        "*.bin",
        "*.pt",
        "*.pth",
        "*.ckpt",
    ):
        weights.extend(
            p for p in destination.rglob(pattern)
            if p.is_file() and p.stat().st_size > 0
        )

    incomplete = list(destination.rglob("*.incomplete"))

    config_path = None
    for candidate_name in ("config.json", "model_config.json"):
        cand = destination / candidate_name
        if cand.is_file() and cand.stat().st_size > 0:
            config_path = cand
            break

    config_exists = config_path is not None or (
        allow_no_config and (destination / "model.ckpt").is_file()
    )

    missing_custom_files = []
    if config_path is not None:
        try:
            cfg = json.loads(config_path.read_text(encoding="utf-8"))
            auto_map = cfg.get("auto_map")
            if isinstance(auto_map, dict):
                for target in auto_map.values():
                    if isinstance(target, str) and "." in target:
                        mod_file = target.split(".")[0] + ".py"
                        if not (destination / mod_file).is_file():
                            missing_custom_files.append(mod_file)
        except Exception:
            missing_custom_files.append("unreadable_config.json")

    return {
        "weights": weights,
        "incomplete": incomplete,
        "config_exists": config_exists,
        "missing_custom_files": missing_custom_files,
    }


def estimate_hf_repo_size(python, model_id, revision=None):
    code = (
        "import sys,json;"
        "from huggingface_hub import HfApi;"
        "info=HfApi().model_info(sys.argv[1],revision=(sys.argv[2] if len(sys.argv)>2 else None),files_metadata=True);"
        "rows=[(x.rfilename,"
        "(getattr(x,'size',None) if getattr(x,'size',None) is not None "
        "else getattr(getattr(x,'lfs',None),'size',None))) "
        "for x in info.siblings];"
        "unknown=[name for name,size in rows if size is None];"
        "total=sum(size for name,size in rows if isinstance(size,int));"
        "print(json.dumps({'files':len(rows),'unknown':unknown,"
        "'total_bytes':total}))"
    )
    rc, output = run([python, "-c", code, model_id] + ([revision] if revision else []), timeout=180)
    if rc != 0:
        raise RuntimeError(
            f"Cannot preflight Hugging Face repository {model_id}: {output[-3000:]}"
        )
    data = json.loads(output.strip().splitlines()[-1])
    if data["unknown"]:
        raise RuntimeError(
            f"Repository size metadata incomplete for {model_id}; "
            f"unknown files: {data['unknown'][:12]}"
        )
    return data


def download_snapshot(python, model_id, destination, label, revision=None):
    destination.mkdir(parents=True, exist_ok=True)

    resource_gate("Model download")

    pre_check = inspect_checkpoint_files(
        destination,
        allow_no_config=(model_id == "NX-AI/TiRex"),
    )
    already_complete = (
        bool(pre_check["weights"])
        and pre_check["config_exists"]
        and not pre_check["incomplete"]
        and not pre_check["missing_custom_files"]
    )

    if already_complete:
        log(f"{label}: existing complete checkpoint retained at {destination}")
        return {
            "status": "EXISTING_CHECKPOINT_RETAINED",
            "path": str(destination),
            "weight_files": len(pre_check["weights"]),
        }

    estimate = estimate_hf_repo_size(python, model_id, revision=revision)
    required_bytes = int(estimate["total_bytes"] * 1.25) + DISK_RESERVE
    available_bytes = free_disk_bytes()
    log(
        f"{label}: Hub preflight files={estimate['files']} "
        f"estimated={estimate['total_bytes']} bytes "
        f"free={available_bytes} bytes"
    )
    if available_bytes < required_bytes:
        raise RuntimeError(
            f"{label}: insufficient disk for safe download; "
            f"estimated={estimate['total_bytes']} bytes, "
            f"25% safety margin plus reserve required={required_bytes} bytes, "
            f"free={available_bytes} bytes. No download started."
        )

    log(f"{label}: downloading/resuming {model_id} (sequential, max_workers=1)")

    # max_workers=1 guarantees strictly sequential downloads (no parallel workers)
    # while preserving Hugging Face automatic byte-range resume on existing partial files.
    code = (
        "import sys,json;"
        "from huggingface_hub import snapshot_download;"
        "p=snapshot_download("
        "repo_id=sys.argv[1],"
        "local_dir=sys.argv[2],"
        "revision=(sys.argv[3] if len(sys.argv)>3 else None),"
        "max_workers=1"
        ");"
        "print(json.dumps({'snapshot':p}))"
    )

    env = os.environ.copy()
    env.update({
        "HF_HOME": str(HF_ROOT),
        "HUGGINGFACE_HUB_CACHE": str(HF_ROOT / "hub"),
        "HF_HUB_DISABLE_TELEMETRY": "1",
        "TOKENIZERS_PARALLELISM": "false",
    })

    rc, output = run(
        [python, "-c", code, model_id, destination] + ([revision] if revision else []),
        timeout=DOWNLOAD_TIMEOUT,
        env=env,
    )

    if rc != 0:
        raise RuntimeError(
            f"{label}: Hugging Face download failed: {output[-5000:]}"
        )

    post_check = inspect_checkpoint_files(
        destination,
        allow_no_config=(model_id == "NX-AI/TiRex"),
    )

    if (
        not post_check["weights"]
        or not post_check["config_exists"]
        or post_check["incomplete"]
        or post_check["missing_custom_files"]
    ):
        raise RuntimeError(
            f"{label}: download returned but checkpoint files are incomplete "
            f"(weights={len(post_check['weights'])}, "
            f"config={post_check['config_exists']}, "
            f"incomplete={len(post_check['incomplete'])}, "
            f"missing_custom={post_check['missing_custom_files']})."
        )

    return {
        "status": "DOWNLOADED_AND_FILES_PRESENT",
        "path": str(destination),
        "weight_files": len(post_check["weights"]),
    }


def prepare_kronos_tokenizer(python, spec):
    tokenizer = spec["tokenizer"]
    destination = MODEL_ROOT / tokenizer["folder"]

    return download_snapshot(
        python,
        tokenizer["model_id"],
        destination,
        "Kronos tokenizer",
    )


# -------------------- MODULE PRESENCE CHECKS --------------------

def module_presence(python, modules, extra_path=None):
    code = (
        "import importlib.util,json,sys;"
        "mods=sys.argv[1:];"
        "out={};"
        "[(out.__setitem__(m,"
        "bool(importlib.util.find_spec(m)))) for m in mods];"
        "print(json.dumps(out))"
    )

    env = os.environ.copy()
    if extra_path:
        prior = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = str(extra_path) + (os.pathsep + prior if prior else "")
    rc, output = run(
        [python, "-c", code] + list(modules),
        timeout=90,
        env=env,
    )

    if rc != 0:
        raise RuntimeError("Module inspection failed: " + output[-2000:])

    return json.loads(output.strip().splitlines()[-1])


# -------------------- ENGINE PREPARATION --------------------

def prepare_engine(spec, env_pythons):
    key = spec["key"]
    name = spec["environment"]

    log("=" * 60)
    log("PREPARING ENGINE: " + key)

    result = {
        "engine": key,
        "model_id": spec["model_id"],
        "environment": name,
        "license": spec["license"],
        "started_utc": now(),
        "status": "PENDING",
    }

    RESULTS[key] = result

    try:
        resource_gate("Engine preparation")

        python = env_pythons[name]
        verify_torch(python)

        # Granite dependencies are resolved here once.
        if spec.get("granite"):
            granite_res = prepare_granite(python)
            result["granite_dependency_resolution"] = granite_res
            ENV_STATUS[name] = granite_res

        # Kronos source is separate from the model weights.
        if key == "kronos_mini":
            result["source"] = prepare_kronos_source()

        # Download the model into the persistent model directory.
        destination = MODEL_ROOT / spec["folder"]

        result["weights"] = download_snapshot(
            python,
            spec["model_id"],
            destination,
            key,
            revision=spec.get("revision"),
        )

        # Kronos requires a separate tokenizer repository.
        if spec.get("tokenizer"):
            result["tokenizer"] = prepare_kronos_tokenizer(
                python,
                spec,
            )

        source_path = SOURCE_ROOT / "Kronos" if key == "kronos_mini" else None
        module_list = list(spec["modules"])
        if key == "kronos_mini":
            module_list.append("model")

        result["modules"] = module_presence(
            python,
            module_list,
            extra_path=source_path,
        )

        missing = [
            module
            for module, present in result["modules"].items()
            if not present
        ]

        if missing:
            raise RuntimeError(
                "Required Python modules are missing: "
                + ", ".join(missing)
            )

        result["torch"] = verify_torch(python)
        result["status"] = "PREPARED"
        result["finished_utc"] = now()

        log(f"{key}: PREPARED")

    except Exception as exc:
        result["status"] = "PREPARATION_FAILED"
        result["error"] = f"{type(exc).__name__}: {exc}"
        result["finished_utc"] = now()

        log(f"{key}: FAILED — {result['error']}")

    save_json(REPORT_JSON, build_report())
    return result


# -------------------- MANIFEST AND REPORT --------------------

def build_report():
    return {
        "application": "Trade Signal Lab",
        "script_version": "1.40.6",
        "started_utc": STARTED,
        "updated_utc": now(),
        "app_root": str(APP),
        "python": sys.version,
        "base_python": str(BASE_PYTHON),
        "protected_torch": PROTECTED_TORCH,
        "execution": "CPU / sequential / preparation-only",
        "inference_executed": False,
        "benchmark_executed": False,
        "trading_executed": False,
        "broker_orders_executed": False,
        "free_disk_bytes": free_disk_bytes(),
        "memory": memory_status(),
        "environments": ENV_STATUS,
        "models": RESULTS,
        "timesfm": {
            "status": "EXCLUDED",
            "reason": "TimesFM 2.5 excluded by the agreed resource decision.",
        },
    }


def write_manifest(env_pythons):
    engines = {}

    for spec in ENGINES:
        key = spec["key"]
        env_name = spec["environment"]
        py_path = env_pythons.get(env_name, environment_python(env_name))
        engines[key] = {
            "model_id": spec["model_id"],
            "model_path": str(MODEL_ROOT / spec["folder"]),
            "environment": str(environment_path(env_name)),
            "python": str(py_path),
            "status": RESULTS.get(key, {}).get("status", "NOT_STARTED"),
            "license": spec["license"],
        }

    manifest = {
        "version": 2,
        "script_version": "1.40.6",
        "created_utc": now(),
        "app_root": str(APP),
        "model_root": str(MODEL_ROOT),
        "hf_cache": str(HF_ROOT),
        "protected_torch": PROTECTED_TORCH,
        "device": "cpu",
        "engines": engines,
        "kronos_source": str(SOURCE_ROOT / "Kronos"),
        "inference_enabled_by_this_script": False,
        "timesfm_enabled": False,
    }

    save_json(MANIFEST, manifest)
    return manifest


def write_text_report(report):
    lines = [
        "TRADE SIGNAL LAB — NINE ENGINE PREPARATION",
        f"Started: {report['started_utc']}",
        f"Updated: {report['updated_utc']}",
        f"Base Python: {report['python']}",
        f"Protected Torch: {report['protected_torch']}",
        f"Free disk: {report['free_disk_bytes']}",
        f"Memory: {report['memory']}",
        "",
        "ENGINE RESULTS:",
    ]

    for spec in ENGINES:
        key = spec["key"]
        value = report["models"].get(key)
        if not isinstance(value, dict):
            lines.append(f"{key}: NOT_STARTED")
            continue
        lines.append(
            f"{key}: {value.get('status', 'UNKNOWN')}"
        )
        if value.get("error"):
            lines.append("  ERROR: " + value["error"])
        if value.get("weights"):
            lines.append(
                "  WEIGHTS: " + value["weights"].get("status", "")
            )

    lines += [
        "",
        f"Manifest: {MANIFEST}",
        f"JSON report: {REPORT_JSON}",
        "Inference executed: NO",
        "Benchmark executed: NO",
        "Live trading: DISABLED",
        "Broker orders: NONE",
    ]

    REPORT_TXT.write_text(
        "\n".join(lines) + "\n",
        encoding="utf-8",
    )

    print("\n".join(lines), flush=True)


# -------------------- MAIN --------------------

def main():
    global LOCKED

    for path in (
        STATE,
        ENV_ROOT,
        SOURCE_ROOT,
        MODEL_ROOT,
        HF_ROOT,
    ):
        path.mkdir(parents=True, exist_ok=True)

    # Persistent inode + non-blocking OS flock: a stale lock file never
    # blocks a new run, while concurrent processes cannot enter together.
    lock_handle = LOCK_FILE.open("a+", encoding="utf-8")
    try:
        fcntl.flock(lock_handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        log("Another preparation process holds the OS lock. Exiting safely.")
        lock_handle.close()
        return 20

    lock_handle.seek(0)
    lock_handle.truncate()
    lock_handle.write(f"{os.getpid()} {now()}\n")
    lock_handle.flush()
    LOCKED = True

    try:
        log("TRADE SIGNAL LAB — NINE ENGINE PREPARATION")
        log("Preparation only; no model inference or trading.")
        log(f"App root: {APP}")
        log(f"Free disk: {free_disk_bytes() // (1024 * 1024)} MB")
        log(f"Memory: {memory_status()}")

        if not BASE_PYTHON.is_file():
            raise RuntimeError(
                f"Persistent base Python not found: {BASE_PYTHON}"
            )

        py_rc, py_out = run(
            [
                BASE_PYTHON,
                "-c",
                "import sys;print('.'.join(map(str,sys.version_info[:3])))",
            ],
            timeout=60,
        )

        if py_rc != 0:
            raise RuntimeError("Cannot inspect base Python: " + py_out)

        py_version = tuple(
            int(x) for x in py_out.strip().splitlines()[-1].split(".")
        )

        if py_version[:2] != REQUIRED_PYTHON:
            raise RuntimeError(
                f"Expected Python 3.12; found {py_version}"
            )

        rc, torch_output = run(
            [
                BASE_PYTHON,
                "-c",
                "import torch;print(torch.__version__)",
            ],
            timeout=90,
        )

        if rc != 0:
            raise RuntimeError("Base Torch import failed: " + torch_output)

        base_torch = torch_output.strip().splitlines()[-1]

        if base_torch != PROTECTED_TORCH:
            raise RuntimeError(
                f"Protected Torch mismatch: expected {PROTECTED_TORCH}; "
                f"found {base_torch}. Nothing will be installed."
            )

        make_constraint()

        os.environ.update({
            "HF_HOME": str(HF_ROOT),
            "HUGGINGFACE_HUB_CACHE": str(HF_ROOT / "hub"),
            "HF_HUB_DISABLE_TELEMETRY": "1",
            "TOKENIZERS_PARALLELISM": "false",
            "OMP_NUM_THREADS": "1",
            "MKL_NUM_THREADS": "1",
            "OPENBLAS_NUM_THREADS": "1",
        })

        # Prepare one isolated environment per dependency family sequentially.
        environment_packages = {}

        for spec in ENGINES:
            if spec["key"] == "moirai_2_r_small":
                continue
            name = spec["environment"]
            environment_packages.setdefault(name, [])

            for package in spec["packages"]:
                if package not in environment_packages[name]:
                    environment_packages[name].append(package)

        # Granite has its own tested compatibility selection inside prepare_engine.
        environment_packages["granite"] = []

        env_pythons = {}

        for name, packages in environment_packages.items():
            log(f"Preparing dependency environment: {name}")

            try:
                py = create_environment(name)
                verify_torch(py)

                if name == "toto":
                    # pip >=24.1 rejects legacy installed metadata with an empty
                    # version string; pin this environment's resolver below 24.1.
                    rc, output = run(
                        [py, "-m", "pip", "install", "--disable-pip-version-check",
                         "--no-input", "--no-cache-dir", "pip<24.1"],
                        timeout=PIP_TIMEOUT,
                        env=pip_environment(),
                    )
                    if rc != 0:
                        raise RuntimeError("Could not install compatible pip<24.1: " + output[-3000:])
                    log("Toto resolver pinned to pip<24.1 to tolerate legacy installed metadata.")

                if name != "granite":
                    resolve_and_install(py, packages, name)
                    ENV_STATUS[name] = {
                        "status": "DEPENDENCIES_READY",
                        "packages": packages,
                    }
                else:
                    ENV_STATUS[name] = {
                        "status": "ENVIRONMENT_CREATED_AWAITING_CANDIDATE_CHECK",
                    }

                env_pythons[name] = py
                log(f"Environment ready: {name}")

            except Exception as exc:
                ENV_STATUS[name] = {
                    "status": "ENVIRONMENT_FAILED",
                    "error": f"{type(exc).__name__}: {exc}",
                }
                log(f"Environment failed: {name}: {exc}")

        # Process models one at a time. No parallel downloads or installs.
        for spec in ENGINES:
            key = spec["key"]
            name = spec["environment"]

            if key == "moirai_2_r_small":
                RESULTS[key] = {
                    "engine": key,
                    "model_id": spec["model_id"],
                    "environment": name,
                    "license": spec["license"],
                    "status": "DEFERRED_ISOLATED_TORCH_REQUIRED",
                    "reason": "Moirai 2.0 requires torch<2.5; it must use a separate environment with a compatible CPU Torch build. The protected shared Torch 2.5.1+cpu was not modified.",
                    "finished_utc": now(),
                }
                save_json(REPORT_JSON, build_report())
                continue

            if name not in env_pythons:
                RESULTS[key] = {
                    "engine": key,
                    "model_id": spec["model_id"],
                    "environment": name,
                    "license": spec["license"],
                    "status": "BLOCKED_ENVIRONMENT",
                    "reason": f"Environment {name} was not prepared.",
                    "finished_utc": now(),
                }
                save_json(REPORT_JSON, build_report())
                continue

            # Sundial is large; skip safely if memory headroom is below reserve.
            if spec.get("conditional_memory"):
                mem = memory_status()
                if mem["headroom_mb"] is not None and mem["headroom_mb"] < MIN_MEMORY_MB:
                    RESULTS[key] = {
                        "engine": key,
                        "model_id": spec["model_id"],
                        "environment": name,
                        "license": spec["license"],
                        "status": "DEFERRED_LOW_MEMORY",
                        "memory": mem,
                        "finished_utc": now(),
                    }
                    save_json(REPORT_JSON, build_report())
                    continue

            prepare_engine(spec, env_pythons)
            time.sleep(2)

        # Create a persistent manifest for the separate testing phase.
        write_manifest(env_pythons)

        report = build_report()
        save_json(REPORT_JSON, report)
        write_text_report(report)

        prepared = sum(
            1 for spec in ENGINES
            if RESULTS.get(spec["key"], {}).get("status") == "PREPARED"
        )

        log(f"Preparation completed: {prepared}/{len(ENGINES)} engines.")
        log(f"Manifest: {MANIFEST}")

        return 0 if prepared == len(ENGINES) else 2

    except Exception as exc:
        log(f"FATAL: {type(exc).__name__}: {exc}")
        log(traceback.format_exc())

        report = build_report()
        report["fatal_error"] = repr(exc)
        save_json(REPORT_JSON, report)
        write_text_report(report)
        return 10

    finally:
        if LOCKED:
            try:
                fcntl.flock(lock_handle.fileno(), fcntl.LOCK_UN)
            finally:
                lock_handle.close()
                LOCKED = False


if __name__ == "__main__":
    raise SystemExit(main())
