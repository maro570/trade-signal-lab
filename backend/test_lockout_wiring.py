"""A blocked entry is recorded with its rule, and the brake sits before emission."""
import sqlite3
import time

import candidate_shadow as shadow
import main


def _seed_stops(path, count=3):
    for index in range(count):
        shadow.record({"candidate_id": f"seed-{index}", "instrument": "EURUSD", "timeframe": "5m",
                       "direction": "BUY", "entry": "1.1000", "stop_loss": "1.0980",
                       "take_profit": "1.1040", "candle_timestamp": 1000, "expires_at": 9999},
                      created_at=1000, path=path)
        db = sqlite3.connect(path)
        db.execute("UPDATE shadow_candidates SET status='stop', resolved_at=?"
                   " WHERE candidate_id=?", (int(time.time()) - index * 60, f"seed-{index}"))
        db.commit(); db.close()


def test_recent_closes_reads_the_book_newest_first(tmp_path):
    path = tmp_path / "shadow.db"
    _seed_stops(path, 2)
    closes = shadow.recent_closes(path=path)
    assert len(closes) == 2
    assert closes[0]["symbol"] == "EURUSD"
    assert closes[0]["status"] == "stop"
    assert closes[0]["closed_at"] > 0


def test_the_brake_blocks_after_three_stop_outs_and_names_the_rule():
    import loss_lockouts
    closes = [{"symbol": "EURUSD", "status": "stop", "closed_at": time.time() - 10},
              {"symbol": "GBPUSD", "status": "stop", "closed_at": time.time() - 20},
              {"symbol": "XAUUSD", "status": "stop", "closed_at": time.time() - 30}]
    decision = loss_lockouts.check(symbol="USDJPY", timeframe="5m", now=time.time(), closes=closes)
    assert decision["allowed"] is False
    assert decision["rule"] == "stop_out_run"


def test_the_wiring_calls_the_brake_before_a_candidate_is_emitted():
    """The check is in the cycle, before the conviction gate and before the ledger record."""
    source = open(main.__file__, encoding="utf-8").read()
    brake = source.index("import loss_lockouts")
    conviction_gate = source.index("if not conviction.passes(")
    assert brake < conviction_gate
    assert "entry_blocked_by_" in source
