import importlib
import sys
import types
from types import SimpleNamespace

import pytest

torch = pytest.importorskip("torch", reason="optional engine inference dependency")


def _candles(count=512):
    return [
        SimpleNamespace(
            timestamp=1_700_000_000 + i * 60,
            open=1.1,
            high=1.102,
            low=1.098,
            close=1.1 + i * 0.000001,
            volume=10.0,
        )
        for i in range(count)
    ]


def test_chronos_bolt_worker_uses_tensor_quantiles_without_dataframe(monkeypatch):
    class FakePipeline:
        @classmethod
        def from_pretrained(cls, *args, **kwargs):
            return cls()

        def predict_quantiles(self, inputs, prediction_length, quantile_levels):
            assert isinstance(inputs[0], torch.Tensor)
            assert prediction_length == 3
            assert quantile_levels == [0.1, 0.5, 0.9]
            q = torch.tensor([[[1.0, 1.1, 1.2], [1.01, 1.11, 1.21], [1.02, 1.12, 1.22]]])
            return q, q[:, :, 1]

    fake_chronos = types.ModuleType("chronos")
    fake_chronos.BaseChronosPipeline = FakePipeline
    monkeypatch.setitem(sys.modules, "chronos", fake_chronos)

    import eight_engine_worker
    importlib.reload(eight_engine_worker)

    payload = {
        "engine_id": "chronos_bolt_tiny",
        "timeframe": "1m",
        "prediction_length": 3,
        "candles": [
            {
                "timestamp": c.timestamp,
                "open": c.open,
                "high": c.high,
                "low": c.low,
                "close": c.close,
                "volume": c.volume,
            }
            for c in _candles()
        ],
    }
    monkeypatch.setenv("TSL_ENGINE_CHECKPOINT", "/tmp/fake-chronos")
    monkeypatch.setattr(
        eight_engine_worker.Path, "is_dir", lambda self: str(self) == "/tmp/fake-chronos"
    )
    result = eight_engine_worker.run(payload)
    assert result["forecast_close"] == pytest.approx([1.1, 1.11, 1.12])


def test_chronos2_adapter_reads_list_of_quantile_tensors(monkeypatch):
    import chronos2_research

    class FakePipeline:
        def predict_quantiles(self, inputs, prediction_length, quantile_levels):
            assert isinstance(inputs[0], torch.Tensor)
            values = torch.tensor(
                [[[1.0, 1.1, 1.2], [1.01, 1.11, 1.21], [1.02, 1.12, 1.22]]]
            )
            return [values], [values[:, :, 1]]

    monkeypatch.setattr(chronos2_research, "_get_pipeline", lambda: FakePipeline())
    result = chronos2_research.run_chronos2_forecast(_candles(), "1m", 3)
    assert [row["median"] for row in result["forecast"]] == pytest.approx(
        [1.1, 1.11, 1.12]
    )
    assert result["execution"] == "research_only_no_broker_orders"


def test_tirex_local_loader_passes_model_checkpoint_file(monkeypatch, tmp_path):
    import foundation_models_research as research

    checkpoint = tmp_path / "tirex"
    checkpoint.mkdir()
    model_file = checkpoint / "model.ckpt"
    model_file.write_bytes(b"test-checkpoint")

    captured = {}

    class FakeModel:
        def eval(self):
            return self

    class FakeTiRexZero:
        @classmethod
        def from_pretrained(cls, source, **kwargs):
            captured["source"] = source
            captured["kwargs"] = kwargs
            return FakeModel()

    tirex_module = types.ModuleType("tirex")
    tirex_module.__path__ = []
    tirex_models_module = types.ModuleType("tirex.models")
    tirex_models_module.__path__ = []
    tirex_model_module = types.ModuleType("tirex.models.tirex")
    tirex_model_module.TiRexZero = FakeTiRexZero
    monkeypatch.setitem(sys.modules, "tirex", tirex_module)
    monkeypatch.setitem(sys.modules, "tirex.models", tirex_models_module)
    monkeypatch.setitem(sys.modules, "tirex.models.tirex", tirex_model_module)

    monkeypatch.setenv("TSL_ENGINE_CHECKPOINT", str(checkpoint))
    monkeypatch.setenv("TSL_FOUNDATION_DEVICE", "cpu")
    research._CACHE.clear()
    try:
        research._load("tirex")
        assert captured["source"] == str(model_file)
        assert captured["kwargs"]["backend"] == "torch"
        assert captured["kwargs"]["device"] == "cpu"
    finally:
        research._CACHE.clear()
