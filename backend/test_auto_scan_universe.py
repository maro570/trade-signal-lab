from main import _auto_scan_universe, _AUTO_SCAN_UNIVERSE_CACHE


class FakeExness:
    def __init__(self, instruments):
        self.instruments = instruments
        self.calls = 0

    def read_instruments(self):
        self.calls += 1
        return {"instruments": self.instruments}


def test_auto_scan_universe_normalizes_nested_exness_instruments():
    _AUTO_SCAN_UNIVERSE_CACHE.pop("test-demo", None)
    client = FakeExness([
        {"instrument": "eurusd"},
        {"name": "GBPUSD"},
        {"symbol": "XAUUSD"},
        {"code": "US30"},
        {"instrument": "EURUSD"},
        {"label": "ignore this"},
    ])
    assert _auto_scan_universe(client, "test-demo") == ["EURUSD", "GBPUSD", "US30", "XAUUSD"]
    assert client.calls == 1
    _auto_scan_universe(client, "test-demo")
    assert client.calls == 1
    _AUTO_SCAN_UNIVERSE_CACHE.pop("test-demo", None)


def test_auto_scan_universe_rejects_empty_universe():
    _AUTO_SCAN_UNIVERSE_CACHE.pop("test-empty", None)
    client = FakeExness([{"display_name": "not a symbol"}])
    try:
        _auto_scan_universe(client, "test-empty")
    except ValueError as exc:
        assert "no supported instrument symbols" in str(exc)
    else:
        raise AssertionError("empty Exness universe should fail closed")
    _AUTO_SCAN_UNIVERSE_CACHE.pop("test-empty", None)
