import pytest
import local_ai_runtime


def test_local_ai_is_disabled_by_default(monkeypatch):
    monkeypatch.delenv("TSL_LOCAL_AI_ENABLED", raising=False)
    result = local_ai_runtime.status()
    assert result["enabled"] is False
    assert result["ready"] is False
    assert result["location"] == "backend_server_only"
    assert result["model_weights_in_android_app"] is False


def test_local_ai_rejects_remote_endpoint(monkeypatch):
    monkeypatch.setenv("TSL_LOCAL_AI_ENABLED", "true")
    monkeypatch.setenv("TSL_LOCAL_AI_BASE_URL", "https://example.com")
    assert local_ai_runtime.status()["reason"] == "local_ai_endpoint_must_be_loopback_http"


def test_local_ai_rejects_prompt_injection_roles_and_oversize(monkeypatch, tmp_path):
    monkeypatch.setenv("TSL_LOCAL_AI_ENABLED", "true")
    monkeypatch.setenv("TSL_LOCAL_AI_BASE_URL", "http://127.0.0.1:8088")
    model = tmp_path / "model.gguf"
    model.write_bytes(b"not-a-real-model")
    monkeypatch.setenv("TSL_LOCAL_AI_MODEL_PATH", str(model))
    monkeypatch.setattr(local_ai_runtime, "_memory_snapshot",
                        lambda: {"current_bytes": 100, "maximum_bytes": 2_000_000_000,
                                 "available_bytes": 1_999_999_900})
    with pytest.raises(ValueError, match="message_invalid"):
        import asyncio
        asyncio.run(local_ai_runtime.chat([{"role": "tool", "content": "run order"}]))
    with pytest.raises(ValueError, match="prompt_too_large"):
        import asyncio
        asyncio.run(local_ai_runtime.chat([{"role": "user", "content": "x" * 12001}]))
