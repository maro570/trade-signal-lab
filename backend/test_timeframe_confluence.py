import pytest

from timeframe_confluence import resolve_multi_timeframe


def test_all_supported_timeframes_are_ranked():
    for timeframe in ("1m", "5m", "15m", "1h"):
        result = resolve_multi_timeframe(timeframe, {timeframe: {"direction": "BUY", "quality": "accepted"}})
        assert result["direction"] == "BUY"


def test_higher_timeframe_opposition_vetoes_primary_signal():
    result = resolve_multi_timeframe("15m", {
        "15m": {"direction": "BUY", "quality": "accepted"},
        "1h": {"direction": "SELL"},
    })
    assert result["direction"] == "WAIT"
    assert result["decision"] == "NO_TRADE"
    assert result["conflict"] is True


def test_higher_timeframes_disagreeing_fail_closed():
    result = resolve_multi_timeframe("5m", {
        "5m": {"direction": "BUY", "quality": "accepted"},
        "15m": {"direction": "BUY"},
        "1h": {"direction": "SELL"},
    })
    assert result["direction"] == "WAIT"
    assert result["conflict"] is True


def test_lower_timeframe_never_reverses_primary_or_higher_plan():
    result = resolve_multi_timeframe("15m", {
        "1m": {"direction": "SELL"},
        "15m": {"direction": "BUY", "quality": "accepted"},
        "1h": {"direction": "BUY"},
    })
    assert result["direction"] == "BUY"
    assert result["ignored_lower_timeframes"] == [{"timeframe": "1m", "direction": "SELL"}]


def test_highest_timeframe_primary_ignores_lower_timeframe_opposition():
    result = resolve_multi_timeframe("1h", {
        "1m": {"direction": "SELL"},
        "1h": {"direction": "BUY", "quality": "accepted"},
    })
    assert result["direction"] == "BUY"


def test_primary_wait_is_never_upgraded():
    result = resolve_multi_timeframe("15m", {
        "15m": {"direction": "WAIT"},
        "1h": {"direction": "BUY"},
    })
    assert result["direction"] == "WAIT"
    assert result["decision"] == "NO_TRADE"


@pytest.mark.parametrize("removed_timeframe", ["30m", "4h"])
def test_removed_timeframes_are_rejected(removed_timeframe):
    """30m and 4h left the catalog, so the resolver must refuse them outright."""
    with pytest.raises(ValueError, match="unsupported_primary_timeframe"):
        resolve_multi_timeframe(removed_timeframe, {removed_timeframe: {"direction": "BUY"}})


def test_unknown_or_missing_timeframe_fails_closed_with_validation_error():
    with pytest.raises(ValueError, match="unsupported_primary_timeframe"):
        resolve_multi_timeframe("1d", {"1d": {"direction": "BUY"}})
    with pytest.raises(ValueError, match="primary_timeframe_result_missing"):
        resolve_multi_timeframe("1h", {"15m": {"direction": "BUY"}})
