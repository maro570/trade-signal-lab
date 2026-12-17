"""A position is watched after entry, and an exit can never happen twice."""
import position_manager as pm


def _open(path, **over):
    args = dict(position_id="p-1", symbol="EURUSD", timeframe="5m", direction="BUY",
                entry=1.1000, stop_loss=1.0980, take_profit=1.1040, atr=0.0010,
                opened_at=1000, path=path)
    args.update(over)
    return pm.open_position(**args)


def test_the_stop_is_hit_before_the_target_is_checked(tmp_path):
    path = tmp_path / "p.db"
    _open(path)
    # A candle that touches both the stop and the target reads as the loss.
    result = pm.evaluate("p-1", {"high": 1.1050, "low": 1.0970, "close": 1.1000}, now=2000, path=path)
    assert result["action"] == pm.CLOSE
    assert result["reason"] == "stop"
    # The decision does not close by itself: the exit is executed first, then recorded.
    assert pm.open_positions(path) != []
    pm.close("p-1", reason=result["reason"], now=2000, path=path)
    assert pm.open_positions(path) == []


def test_the_target_closes_the_position(tmp_path):
    path = tmp_path / "p.db"
    _open(path)
    result = pm.evaluate("p-1", {"high": 1.1045, "low": 1.0995, "close": 1.1040}, now=2000, path=path)
    assert result["action"] == pm.CLOSE and result["reason"] == "target"


def test_the_time_limit_closes_it_when_neither_level_is_touched(tmp_path):
    path = tmp_path / "p.db"
    _open(path, expires_at=1500)
    result = pm.evaluate("p-1", {"high": 1.1005, "low": 1.0995, "close": 1.1000}, now=1600, path=path)
    assert result["action"] == pm.CLOSE and result["reason"] == "time"


def test_one_r_of_profit_moves_the_stop_to_breakeven_and_no_further_back(tmp_path):
    path = tmp_path / "p.db"
    _open(path)                     # risk 20 pips, so 1R of profit is 1.1020
    first = pm.evaluate("p-1", {"high": 1.1025, "low": 1.0998, "close": 1.1020}, now=2000, path=path)
    assert first["action"] == pm.HOLD
    assert first["stop_moved"] is True
    assert first["stop_loss"] >= 1.1000        # at least the entry
    # A later, lower candle must not drag the stop back down.
    second = pm.evaluate("p-1", {"high": 1.1010, "low": 1.0999, "close": 1.1005}, now=2300, path=path)
    assert second["stop_loss"] >= first["stop_loss"]


def test_closing_twice_is_the_same_close(tmp_path):
    path = tmp_path / "p.db"
    _open(path)
    first = pm.close("p-1", reason="manual", now=2000, path=path)
    second = pm.close("p-1", reason="manual", now=2100, path=path)
    assert first["already_closed"] is False
    assert second["already_closed"] is True
    assert pm.open_positions(path) == []


def test_an_already_closed_position_is_not_evaluated_again(tmp_path):
    path = tmp_path / "p.db"
    _open(path)
    pm.evaluate("p-1", {"high": 1.1045, "low": 1.0999, "close": 1.1040}, now=2000, path=path)
    pm.close("p-1", reason="target", now=2000, path=path)
    again = pm.evaluate("p-1", {"high": 1.1045, "low": 1.0970, "close": 1.0980}, now=2100, path=path)
    assert again["already_closed"] is True
    assert again["reason"] == "target"


def test_every_evaluation_is_logged(tmp_path):
    path = tmp_path / "p.db"
    _open(path)
    pm.evaluate("p-1", {"high": 1.1002, "low": 1.0998, "close": 1.1000}, now=2000, path=path)
    pm.evaluate("p-1", {"high": 1.1004, "low": 1.0999, "close": 1.1002}, now=2300, path=path)
    row = [p for p in pm.open_positions(path)][0]
    assert row["evaluations"] == 2
    assert row["log"].count("action") == 2


def test_state_survives_a_restart(tmp_path):
    path = tmp_path / "p.db"
    _open(path)
    pm.evaluate("p-1", {"high": 1.1025, "low": 1.0998, "close": 1.1020}, now=2000, path=path)
    # A new connection is what a restart looks like: the moved stop is still there.
    reopened = pm.open_positions(path)
    assert len(reopened) == 1
    assert float(reopened[0]["stop_loss"]) >= 1.1000


def test_a_sell_position_ratchets_downwards_only(tmp_path):
    path = tmp_path / "p.db"
    _open(path, position_id="p-2", direction="SELL", entry=1.1000, stop_loss=1.1020,
          take_profit=1.0960)
    first = pm.evaluate("p-2", {"high": 1.1002, "low": 1.0975, "close": 1.0980}, now=2000, path=path)
    assert first["action"] == pm.HOLD and first["stop_moved"] is True
    assert first["stop_loss"] <= 1.1000
    second = pm.evaluate("p-2", {"high": 1.1008, "low": 1.0990, "close": 1.1000}, now=2300, path=path)
    assert second["stop_loss"] <= first["stop_loss"]
