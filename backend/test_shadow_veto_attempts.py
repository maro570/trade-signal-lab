"""An unavailable veto has to say which provider said what.

Every row read "veto_unavailable" and nothing else, so "all providers were cooling" and "one
answered with text we could not parse" were indistinguishable in the ledger - which is exactly
the question the quota watch could not answer.
"""
import candidate_shadow


def _candidate():
    return {"candidate_id": "cand-1", "account_mode": "demo", "instrument": "EURUSD",
            "timeframe": "5m", "direction": "BUY", "entry": "1.10000", "stop_loss": "1.09850",
            "take_profit": "1.10300", "volume": "0.01", "notional": "1100.00",
            "candle_timestamp": 1_800_000_000, "expires_at": 1_800_000_100}


def test_the_attempts_are_recorded_when_a_veto_comes_back_unavailable(tmp_path):
    path = tmp_path / "shadow.sqlite3"
    veto = {"verdict": "approve", "status": "veto_unavailable", "provider": "", "reason": "",
            "attempts": [{"provider": "groq", "status": "empty_text"},
                         {"provider": "gemini", "status": "provider_error", "http_status": 429},
                         {"provider": "zai", "status": "skipped_cooldown"}]}
    row = candidate_shadow.record(_candidate(), veto=veto, path=path)
    assert row["veto_status"] == "veto_unavailable"
    assert row["veto_attempts"] == "groq:empty_text,gemini:provider_error:429,zai:skipped_cooldown"


def test_a_verdict_that_arrived_leaves_the_attempts_empty(tmp_path):
    path = tmp_path / "shadow.sqlite3"
    veto = {"verdict": "veto", "status": "ok", "provider": "groq", "reason": "against the trend"}
    row = candidate_shadow.record(_candidate(), veto=veto, path=path)
    assert row["veto_attempts"] == ""
    assert row["veto_verdict"] == "veto"


def test_a_legacy_row_without_the_column_still_reads(tmp_path):
    import sqlite3
    path = tmp_path / "shadow.sqlite3"
    candidate_shadow.record(_candidate(), veto=None, path=path)
    db = sqlite3.connect(path)
    columns = {row[1] for row in db.execute("PRAGMA table_info(shadow_candidates)")}
    db.close()
    assert "veto_attempts" in columns
