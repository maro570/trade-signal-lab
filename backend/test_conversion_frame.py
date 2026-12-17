"""The conversion quote asks for the frame the broker names, and the guard log says the verdict."""
import main
from timeframe_catalog import EXNESS_CANDLE_TIMEFRAMES


def test_the_conversion_quote_uses_the_broker_frame_name():
    source = open(main.__file__, encoding="utf-8").read()
    assert 'client.read_candles(name, EXNESS_CANDLE_TIMEFRAMES["1m"], start, 1, "bid")' in source
    assert 'client.read_candles(name, "1m", start, 1, "bid")' not in source


def test_the_broker_frame_name_is_not_the_catalog_key():
    assert EXNESS_CANDLE_TIMEFRAMES["1m"] == "M1"


def test_the_guard_log_prints_the_verdict_not_only_the_reason():
    source = open(main.__file__, encoding="utf-8").read()
    assert "guard_passed=%s" in source
    assert "| guard=%s" not in source
