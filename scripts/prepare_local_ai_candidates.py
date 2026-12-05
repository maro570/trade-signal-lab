#!/usr/bin/env python3
"""Safely stage small local-AI A/B candidates without touching the active model."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

DATA = Path("/app/data")
MODEL_DIR = DATA / "models"
CANDIDATE_DIR = MODEL_DIR / "candidates"
MANIFEST = CANDIDATE_DIR / "manifest.json"
USER_AGENT = "TradeSignalLab-ModelCandidate-Preparer/1.0"
CANDIDATES = (
    {
        "id": "qwen35_0_8b_q4km",
        "repo": "axteam/Qwen3.5-0.8B-GGUF",
        "filename": "Qwen3.5-0.8B-Q4_K_M.gguf",
        "role": "primary_ab_candidate",
        "note": "Third-party GGUF conversion of official Apache-2.0 Qwen3.5-0.8B weights.",
    },
    {
        "id": "qwen3_0_6b_q4km",
        "repo": "ggml-org/Qwen3-0.6B-GGUF",
        "filename": "Qwen3-0.6B-Q4_K_M.gguf",
        "role": "secondary_ab_candidate",
        "note": "ggml-org GGUF of Qwen3-0.6B; do not grant operational write tools.",
    },
)


def request(url: str, timeout: int = 60):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    return urllib.request.urlopen(req, timeout=timeout)


def metadata(repo: str) -> tuple[str, dict]:
    url = f"https://huggingface.co/api/models/{repo}/revision/main"
    with request(url) as response:
        payload = json.load(response)
    revision = payload.get("sha")
    if not isinstance(revision, str) or len(revision) < 20:
        raise RuntimeError(f"Could not pin Hugging Face revision for {repo}")
    return revision, payload


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def stage(candidate: dict) -> dict:
    revision, payload = metadata(candidate["repo"])
    siblings = payload.get("siblings", [])
    item = next((x for x in siblings if x.get("rfilename") == candidate["filename"]), None)
    if not isinstance(item, dict):
        raise RuntimeError(f"Candidate file missing from pinned repo revision: {candidate['repo']}/{candidate['filename']}")
    lfs = item.get("lfs") or {}
    expected_sha = lfs.get("sha256")
    expected_size = lfs.get("size") or item.get("size")
    if not isinstance(expected_sha, str) or len(expected_sha) != 64:
        raise RuntimeError(f"No SHA-256 metadata available for {candidate['filename']}; refusing unverified download")
    if not isinstance(expected_size, int) or expected_size <= 0:
        raise RuntimeError(f"No valid file size metadata for {candidate['filename']}")

    target = CANDIDATE_DIR / candidate["id"] / candidate["filename"]
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        if not target.is_file() or target.stat().st_size != expected_size:
            raise RuntimeError(f"Candidate path exists but differs from pinned artifact; preserving it: {target}")
        digest = file_sha256(target)
        if digest != expected_sha:
            raise RuntimeError(f"Candidate checksum mismatch; preserving existing file: {target}")
        return {**candidate, "revision": revision, "sha256": digest,
                "size_bytes": expected_size, "path": str(target), "status": "already_verified"}

    partial = target.with_suffix(target.suffix + ".part")
    if partial.exists():
        partial.unlink()
    url = f"https://huggingface.co/{candidate['repo']}/resolve/{revision}/{urllib.parse.quote(candidate['filename'])}"
    digest = hashlib.sha256()
    received = 0
    try:
        with request(url, timeout=120) as response, partial.open("wb") as output:
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                output.write(chunk)
                digest.update(chunk)
                received += len(chunk)
                if received > expected_size:
                    raise RuntimeError("Downloaded candidate exceeds metadata file size")
            output.flush()
            os.fsync(output.fileno())
        if received != expected_size:
            raise RuntimeError(f"Size mismatch for {candidate['filename']}: {received} != {expected_size}")
        actual_sha = digest.hexdigest()
        if actual_sha != expected_sha:
            raise RuntimeError(f"SHA-256 mismatch for {candidate['filename']}")
        os.replace(partial, target)
    except Exception:
        try:
            partial.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return {**candidate, "revision": revision, "sha256": expected_sha,
            "size_bytes": expected_size, "path": str(target), "status": "downloaded_verified"}


def main() -> int:
    if not DATA.is_dir():
        print("STOP: /app/data durable storage is unavailable.", file=sys.stderr)
        return 2
    CANDIDATE_DIR.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(DATA).free
    minimum = 1_600_000_000
    if free < minimum:
        print(f"STOP: need at least {minimum // 1_000_000} MB free; found {free // 1_000_000} MB.", file=sys.stderr)
        return 2

    results = []
    try:
        for candidate in CANDIDATES:
            print(f"Preparing {candidate['id']} ...", flush=True)
            results.append(stage(candidate))
    except (OSError, urllib.error.URLError, json.JSONDecodeError, RuntimeError) as exc:
        print(f"STOP: {type(exc).__name__}: {exc}", file=sys.stderr)
        print("No active model, runtime, environment variable, or trading setting was changed.", file=sys.stderr)
        return 2

    manifest = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "runtime": "existing llama.cpp b12921; candidate inference not started",
        "active_model_changed": False,
        "environment_changed": False,
        "candidate_results": results,
    }
    temporary = MANIFEST.with_suffix(".json.part")
    temporary.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, MANIFEST)
    print("\nCANDIDATES_STAGED_AND_VERIFIED")
    for item in results:
        print(f"{item['id']}: {item['path']} ({item['size_bytes']} bytes) SHA256={item['sha256']}")
    print(f"Manifest: {MANIFEST}")
    print("The current LFM2.5 model was not deleted or overwritten.")
    print("No server was started. No environment or Exness setting was changed.")
    print("Run one candidate at a time, only after engine inference and optimizer jobs are paused.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
