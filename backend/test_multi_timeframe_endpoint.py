from types import SimpleNamespace

import main
from main import Candle, MultiTimeframeRequest, multi_timeframe_endpoint


_STEPS = {"1m": 60, "5m": 300, "15m": 900, "1h": 3600}


def _candles(timeframe: str):
    step = _STEPS[timeframe]
    rows = []
    for index in range(60):
        close = 1.1 + index * 0.00001
        rows.append(Candle(
            timestamp=1_700_000_000 + index * step,
            open=close - 0.00001,
            high=close + 0.00002,
            low=close - 0.00002,
            close=close,
        ))
    return rows


def _request(primary: str):
    return MultiTimeframeRequest(
        symbol="EURUSD",
        primary_timeframe=primary,
        candles_by_timeframe={timeframe: _candles(timeframe) for timeframe in _STEPS},
    )


def test_multi_timeframe_endpoint_accepts_all_project_timeframes(monkeypatch):
    # Primary 15m agrees with the only higher frame; the two lower frames disagree
    # and must be recorded as ignored rather than allowed to veto.
    directions = {
        "1m": "SELL", "5m": "SELL", "15m": "BUY", "1h": "BUY",
    }

    def fake_analyze(request, source, live):
        return SimpleNamespace(model_dump=lambda: {
            "direction": directions[request.timeframe],
            "quality": "accepted",
        })

    monkeypatch.setattr(main, "analyze", fake_analyze)
    result = multi_timeframe_endpoint(_request("15m"))

    assert result["direction"] == "BUY"
    assert result["decision"] == "RESEARCH_SIGNAL"
    assert {item["timeframe"] for item in result["ignored_lower_timeframes"]} == {"1m", "5m"}
    assert {item["timeframe"] for item in result["higher_timeframe_evidence"]} == {"1h"}


def test_multi_timeframe_endpoint_blocks_when_15m_opposes_1h(monkeypatch):
    directions = {
        "1m": "BUY", "5m": "BUY", "15m": "BUY", "1h": "SELL",
    }

    def fake_analyze(request, source, live):
        return SimpleNamespace(model_dump=lambda: {
            "direction": directions[request.timeframe],
            "quality": "accepted",
        })

    monkeypatch.setattr(main, "analyze", fake_analyze)
    result = multi_timeframe_endpoint(_request("15m"))

    assert result["direction"] == "WAIT"
    assert result["decision"] == "NO_TRADE"
    assert result["conflict"] is True
