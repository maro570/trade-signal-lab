"""The off-site backup: what it carries, what it refuses, and that a restore matches.

Three claims are tested here because they are the three that were asked for:

1. the payload carries the journal tables and nothing else,
2. no credential name appears anywhere in it - asserted over the serialized object,
3. a restore into an isolated directory reproduces the same rows.
"""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import assembly.journal as journal  # noqa: E402
import offsite_backup  # noqa: E402


def _seed(path: Path) -> dict[str, int]:
    db = journal.connect(path)
    try:
        db.execute(
            "INSERT INTO cycles (cycle_id, started_at, finished_at, data_source, pairs, decisions, note)"
            " VALUES ('cyc_1','2026-12-22T00:00:00+00:00','2026-12-22T00:00:05+00:00','exness',2,1,'')")
        db.execute(
            "INSERT INTO decisions (decision_id, cycle_id, at, instrument, timeframe, direction,"
            " entry, atr_pct, stop_pct, cost_pct, cost_basis, cost_source, cost_per_r,"
            " risk_allowed, risk_blocked, risk_detail, size_units, notional, votes, engines,"
            " data_source, note)"
            " VALUES ('dec_1','cyc_1','2026-12-22T00:00:01+00:00','EURUSD','1h','WAIT',"
            " 1.1,0.1,0.2,NULL,'unobserved','unmeasured',NULL,0,'gate','{}',0,0,'{}','[]','exness','')")
        db.execute(
            "INSERT INTO engine_runs (run_id, cycle_id, at, engine_id, status, detail, latency_seconds,"
            " instrument, timeframe) VALUES ('run_1','cyc_1','2026-12-22T00:00:02+00:00','chronos_2',"
            " 'running','',1.5,'EURUSD','1h')")
        return {table: db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                for table in offsite_backup.JOURNAL_TABLES}
    finally:
        db.close()


def _walk_keys(value, path=""):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from _walk_keys(item, f"{path}.{key}")
    elif isinstance(value, list):
        for item in value:
            yield from _walk_keys(item, path)


def test_payload_carries_only_the_journal_tables(tmp_path):
    seeded = _seed(tmp_path / "journal.sqlite3")
    payload = offsite_backup.build_payload(db_path=tmp_path / "journal.sqlite3")
    assert payload["kind"] == "journal"
    assert set(payload["tables"]) == set(offsite_backup.JOURNAL_TABLES)
    assert payload["counts"] == seeded
    assert payload["total_rows"] == sum(seeded.values())


def test_payload_carries_no_credential_name(tmp_path):
    _seed(tmp_path / "journal.sqlite3")
    payload = offsite_backup.build_payload(db_path=tmp_path / "journal.sqlite3")
    serialized = json.dumps(payload, default=str).lower()
    for name in offsite_backup.EXCLUDED_BY_NAME:
        assert f'"{name}"' not in serialized, name
    keys = {key.lower() for key in _walk_keys(payload)}
    assert not (keys & set(offsite_backup.EXCLUDED_BY_NAME))


def test_an_excluded_name_is_refused_not_dropped():
    with pytest.raises(ValueError):
        offsite_backup._assert_clean("exness_password")
    with pytest.raises(ValueError):
        offsite_backup._assert_clean("api_token")


def test_restore_into_an_isolated_directory_matches(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    seeded = _seed(source / "journal.sqlite3")
    payload = offsite_backup.build_payload(db_path=source / "journal.sqlite3")
    payload = json.loads(json.dumps(payload, default=str))

    target = tmp_path / "restored"
    restored = offsite_backup.restore_payload(payload, target)
    assert restored == seeded

    db = sqlite3.connect(str(target / "system_journal.sqlite3"))
    try:
        assert db.execute("SELECT COUNT(*) FROM decisions").fetchone()[0] == seeded["decisions"]
        row = db.execute("SELECT instrument, timeframe, direction FROM decisions").fetchone()
        assert tuple(row) == ("EURUSD", "1h", "WAIT")
        assert db.execute("SELECT COUNT(*) FROM cycles").fetchone()[0] == seeded["cycles"]
    finally:
        db.close()


def test_restore_refuses_a_foreign_payload(tmp_path):
    with pytest.raises(ValueError):
        offsite_backup.restore_payload({"kind": "profiles", "tables": {}}, tmp_path)
    with pytest.raises(ValueError):
        offsite_backup.restore_payload(
            {"kind": "journal", "tables": {"exness_profiles": []}}, tmp_path)


def test_push_without_configuration_raises(tmp_path, monkeypatch):
    monkeypatch.delenv("TSL_BACKUP_PUSH_URL", raising=False)
    monkeypatch.delenv("TSL_BACKUP_PUSH_TOKEN", raising=False)
    assert offsite_backup.enabled() is False
    with pytest.raises(ValueError):
        offsite_backup.push({"kind": "journal"})


def test_interval_has_a_floor(monkeypatch):
    monkeypatch.setenv("TSL_BACKUP_INTERVAL_SECONDS", "5")
    assert offsite_backup.interval_seconds() == offsite_backup.MIN_INTERVAL_SECONDS
    monkeypatch.setenv("TSL_BACKUP_INTERVAL_SECONDS", "not-a-number")
    assert offsite_backup.interval_seconds() == offsite_backup.DEFAULT_INTERVAL_SECONDS
