from types import SimpleNamespace

from indicators import calculate_indicators, market_structure_context


def _candles(rows):
    return [SimpleNamespace(timestamp=i, open=o, high=h, low=l, close=c, volume=100.0)
            for i, (o, h, l, c) in enumerate(rows)]


def test_market_structure_context_marks_insufficient_history():
    rows = _candles([(1, 1.1, 0.9, 1) for _ in range(10)])
    report = market_structure_context(rows)
    assert report["Market_Structure"] == "insufficient_history"
    assert report["FVG"] == "none"


def test_market_structure_context_detects_three_candle_bullish_fvg():
    rows = [(1.0, 1.1, 0.9, 1.0) for _ in range(14)]
    rows[-3] = (1.0, 1.02, 0.98, 1.0)
    rows[-2] = (1.0, 1.12, 1.0, 1.1)
    rows[-1] = (1.1, 1.2, 1.05, 1.15)
    report = market_structure_context(_candles(rows))
    assert report["FVG"] == "bullish"
    assert report["FVG_low"] == 1.02
    assert report["FVG_high"] == 1.05


def test_market_structure_fields_are_exposed_in_indicator_snapshot():
    rows = [(1.0 + i * 0.001, 1.01 + i * 0.001, 0.99 + i * 0.001,
             1.0 + i * 0.001) for i in range(220)]
    result = calculate_indicators(_candles(rows))
    assert result["Market_Structure"] in {"bullish", "bearish", "range"}
    assert result["BOS"] in {"bullish", "bearish", "none"}
    assert result["CHoCH"] in {"bullish", "bearish", "none"}
    assert result["Premium_Discount"] in {"premium", "discount", "equilibrium"}
