#!/usr/bin/env python3
"""Print the source digest for a git ref, to compare against the src: value in /health.

    python scripts/source_digest.py            # working tree
    python scripts/source_digest.py main       # main as of the last fetch
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "backend"))

from build_digest import source_digest  # noqa: E402


def digest_for_ref(ref: str) -> str:
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(["git", "-C", str(REPO), "archive", ref, "backend"],
                       check=True, stdout=open(Path(tmp) / "src.tar", "wb"))
        subprocess.run(["tar", "-xf", str(Path(tmp) / "src.tar"), "-C", tmp], check=True)
        return source_digest(Path(tmp) / "backend")


if __name__ == "__main__":
    if len(sys.argv) > 1:
        print(digest_for_ref(sys.argv[1]))
    else:
        print(source_digest(REPO / "backend"))
