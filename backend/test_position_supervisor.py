"""The cycle watches its open positions, and an exit that fails is never swallowed."""
import position_manager as pm
import position_supervisor as ps


def _position(path, pid="p-1", **over):
    args = dict(position_id=pid, symbol="EURUSD", timeframe="5m", direction="BUY",
                entry=1.1000, stop_loss=1.0980, take_profit=1.1040, atr=0.0010,
                opened_at=1000, path=path)
    args.update(over)
    return pm.open_position(**args)


def test_the_cycle_evaluates_an_open_position_and_closes_it_itself(tmp_path):
    path = tmp_path / "p.db"
    _position(path)
    closes = []
    report = ps.run_pass(
        fetch_candles=lambda symbol, timeframe: [{"high": 1.1045, "low": 1.0999, "close": 1.1040}],
        close_position=lambda position, reason: closes.append((position["position_id"], reason)),
        now=2000, path=path)
    assert report["closed"] == [{"position_id": "p-1", "reason": "target"}]
    assert closes == [("p-1", "target")]
    assert pm.open_positions(path) == []


def test_a_held_position_is_evaluated_but_not_closed(tmp_path):
    path = tmp_path / "p.db"
    _position(path)
    closes = []
    report = ps.run_pass(
        fetch_candles=lambda symbol, timeframe: [{"high": 1.1002, "low": 1.0998, "close": 1.1000}],
        close_position=lambda position, reason: closes.append(reason),
        now=2000, path=path)
    assert report["held"] == ["p-1"]
    assert closes == []


def test_a_restart_in_the_middle_of_the_pass_loses_nothing(tmp_path):
    path = tmp_path / "p.db"
    _position(path, pid="p-1")
    _position(path, pid="p-2", symbol="GBPUSD")
    # First pass closes p-1 and fails to fetch p-2, which is what a restart mid-pass looks like.
    def fetch(symbol, timeframe):
        if symbol == "GBPUSD":
            raise RuntimeError("broker unavailable")
        return [{"high": 1.1045, "low": 1.0999, "close": 1.1040}]
    first = ps.run_pass(fetch_candles=fetch, close_position=lambda p, r: None, now=2000, path=path)
    assert first["closed"][0]["position_id"] == "p-1"
    assert first["errors"]["p-2"].startswith("fetch_failed")
    # After the restart the surviving position is still managed and still evaluated.
    second = ps.run_pass(
        fetch_candles=lambda symbol, timeframe: [{"high": 1.1045, "low": 1.0999, "close": 1.1040}],
        close_position=lambda p, r: None, now=2300, path=path)
    assert second["closed"] == [{"position_id": "p-2", "reason": "target"}]


def test_a_failed_exit_raises_instead_of_disappearing(tmp_path):
    path = tmp_path / "p.db"
    _position(path)
    def broken_close(position, reason):
        raise RuntimeError("broker rejected the close")
    try:
        ps.run_pass(fetch_candles=lambda s, t: [{"high": 1.1045, "low": 1.0999, "close": 1.1040}],
                    close_position=broken_close, now=2000, path=path)
    except RuntimeError as exc:
        assert "broker rejected" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("a failed exit must raise")
    # And the position is still open, so the next pass tries the exit again.
    assert len(pm.open_positions(path)) == 1


def test_a_position_with_no_candles_is_recorded_not_crashed(tmp_path):
    path = tmp_path / "p.db"
    _position(path)
    report = ps.run_pass(fetch_candles=lambda s, t: [], close_position=lambda p, r: None,
                         now=2000, path=path)
    assert report["errors"]["p-1"] == "no_candles"
