"""A stable digest of the backend source, so a running deploy can be matched to a commit.

The container image has no .git and the platform passes no commit environment variable,
so /health reported git_commit as "unknown" and a deploy could not be proven against main.
This digest is computed from the files themselves: run scripts/source_digest.py against a
git ref and compare it with the src: value /health reports.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

_EXCLUDED_DIRS = {"__pycache__", ".pytest_cache"}
_EXCLUDED_NAMES = {"build_digest.py"}  # the digest tooling cannot hash itself


def source_digest(root: Path | None = None) -> str:
    """SHA-256 over every .py file under root, in path order, plus version.properties."""
    root = root or Path(__file__).resolve().parent
    digest = hashlib.sha256()
    files = [p for p in root.rglob("*") if p.is_file()
             and not (_EXCLUDED_DIRS & set(p.parts))
             and p.name not in _EXCLUDED_NAMES
             and (p.suffix == ".py" or p.name == "version.properties")]
    for path in sorted(files, key=lambda p: p.relative_to(root).as_posix()):
        digest.update(path.relative_to(root).as_posix().encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def short_digest(root: Path | None = None) -> str:
    return "src:" + source_digest(root)[:12]
