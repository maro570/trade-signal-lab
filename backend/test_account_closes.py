"""The loss brake reads the account's own closes, never the paper ledger."""
from __future__ import annotations

import sqlite3
from pathlib import Path

import account_closes


def _deals_db(root: Path) -> None:
    db = sqlite3.connect(root / "demo_history.sqlite3")
    db.execute("CREATE TABLE demo_history_deals (account_fingerprint TEXT, deal_id TEXT,"
               " event_time TEXT, deal_type TEXT, payload_json TEXT, learning_processed INT,"
               " first_seen_at TEXT)")
    db.execute("INSERT INTO demo_history_deals VALUES ('f','d1','2026-12-19T10:00:00Z','deal',"
               "'{\"symbol\":\"EURUSD\",\"profit\":-3.2,\"close_time\":1797650000}',0,'')")
    db.execute("INSERT INTO demo_history_deals VALUES ('f','d2','2026-12-19T11:00:00Z','deal',"
               "'{\"symbol\":\"XAUUSD\",\"profit\":12.5,\"close_time\":1797655000}',0,'')")
    db.commit()
    db.close()


def _managed_db(root: Path) -> None:
    db = sqlite3.connect(root / "managed_positions.sqlite3")
    db.execute("CREATE TABLE managed_positions (position_id TEXT PRIMARY KEY, symbol TEXT,"
               " timeframe TEXT, direction TEXT, entry REAL, stop_loss REAL, take_profit REAL,"
               " initial_stop REAL, atr REAL, opened_at INT, expires_at INT, state TEXT,"
               " closed_at INT, close_reason TEXT, last_evaluated_at INT, evaluations INT,"
               " stop_moves INT, log TEXT)")
    db.execute("INSERT INTO managed_positions (position_id,symbol,timeframe,state,closed_at,"
               "close_reason) VALUES ('p1','EURUSD','5m','closed',1797650000,'stop')")
    db.commit()
    db.close()


def test_an_empty_store_says_so_instead_of_looking_clean(tmp_path):
    book = account_closes.account_closes("demo", data_dir=tmp_path)
    assert book["basis"] == "no_account_closes"
    assert book["closes"] == []


def test_broker_deals_are_read_with_their_sign(tmp_path):
    _deals_db(tmp_path)
    book = account_closes.account_closes("demo", data_dir=tmp_path)
    assert book["basis"] == "broker_deals"
    by_symbol = {row["symbol"]: row for row in book["closes"]}
    assert by_symbol["EURUSD"]["status"] == "stop"
    assert by_symbol["XAUUSD"]["status"] == "target"


def test_managed_positions_are_the_fallback_and_keep_the_close_reason(tmp_path):
    _managed_db(tmp_path)
    book = account_closes.account_closes("demo", data_dir=tmp_path)
    assert book["basis"] == "managed_positions"
    assert book["closes"][0]["status"] == "stop"


def test_a_deal_without_a_profit_is_not_counted(tmp_path):
    db = sqlite3.connect(tmp_path / "demo_history.sqlite3")
    db.execute("CREATE TABLE demo_history_deals (account_fingerprint TEXT, deal_id TEXT,"
               " event_time TEXT, deal_type TEXT, payload_json TEXT, learning_processed INT,"
               " first_seen_at TEXT)")
    db.execute("INSERT INTO demo_history_deals VALUES ('f','d1','2026-12-19T10:00:00Z','deal',"
               "'{\"symbol\":\"EURUSD\"}',0,'')")
    db.commit()
    db.close()
    assert account_closes.account_closes("demo", data_dir=tmp_path)["basis"] == "no_account_closes"


def test_an_unknown_mode_reads_nothing(tmp_path):
    assert account_closes.account_closes("", data_dir=tmp_path)["basis"] == "no_account_closes"
