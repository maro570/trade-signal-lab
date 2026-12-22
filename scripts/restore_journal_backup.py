#!/usr/bin/env python3
"""Pull the journal backup back from the edge and restore it into an isolated directory.

This is the half that turns "the upload succeeded" into "the backup is a backup". It talks
to the Worker with the same token the app pushes with, and it writes only into the
directory it is given, so a restore test can never touch the live data folder.

    TSL_BACKUP_PUSH_URL=https://trade-signal-lab.maroahmed570.workers.dev/__tsl/backup \\
    TSL_BACKUP_PUSH_TOKEN=... python3 scripts/restore_journal_backup.py --into /tmp/restore

Prints the counts it restored next to the counts the payload claimed, and exits non-zero if
they disagree, because a restore that silently loses rows is worse than no restore.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request
from pathlib import Path

REPO_BACKEND = Path(__file__).resolve().parent.parent / "backend"
sys.path.insert(0, str(REPO_BACKEND))

import offsite_backup  # noqa: E402


def fetch_latest(*, url: str, token: str, timeout: float = 60.0) -> dict:
    base = url.rstrip("/")
    if base.endswith("/__tsl/backup"):
        base = base[: -len("/__tsl/backup")]
    target = base + "/__tsl/backup/latest"
    request = urllib.request.Request(
        target, method="GET",
        headers={"x-tsl-backup-token": token, "accept": "application/json",
                 "user-agent": "trade-signal-lab-restore/1"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw = response.read().decode("utf-8")
    return json.loads(raw)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Restore the journal backup into a directory.")
    parser.add_argument("--into", required=True, help="destination directory (never the live data dir)")
    parser.add_argument("--payload", default="", help="restore from a local payload file instead")
    parser.add_argument("--url", default=os.getenv("TSL_BACKUP_PUSH_URL", ""))
    parser.add_argument("--token", default=os.getenv("TSL_BACKUP_PUSH_TOKEN", ""))
    args = parser.parse_args(argv)

    if args.payload:
        payload = json.loads(Path(args.payload).read_text())
    else:
        if not args.url or len(args.token) < 32:
            print("set TSL_BACKUP_PUSH_URL and TSL_BACKUP_PUSH_TOKEN, or pass --payload",
                  file=sys.stderr)
            return 2
        payload = fetch_latest(url=args.url, token=args.token)

    restored = offsite_backup.restore_payload(payload, Path(args.into))
    claimed = payload.get("counts", {})
    mismatched = {table: {"claimed": claimed.get(table), "restored": restored.get(table)}
                  for table in claimed if int(claimed.get(table) or 0) != int(restored.get(table) or 0)}
    print(json.dumps({
        "restored_into": str(Path(args.into)),
        "created_at": payload.get("created_at"),
        "restored": restored,
        "claimed": claimed,
        "mismatched": mismatched,
        "match": not mismatched,
    }, indent=2))
    return 0 if not mismatched else 1


if __name__ == "__main__":
    raise SystemExit(main())
