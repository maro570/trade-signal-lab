"""A failure has to say which guard refused and what it compared."""
import local_ai_runtime


def test_the_detail_carries_the_message_and_the_guard_numbers(monkeypatch):
    monkeypatch.setattr(local_ai_runtime, "status", lambda: {
        "reason": "insufficient_memory_headroom",
        "memory_guard_passed": False,
        "model_configured": True,
        "minimum_headroom_bytes": 450 * 1024 * 1024,
        "memory": {"available_bytes": 120 * 1024 * 1024},
        "inference_control": {"busy": True},
    })
    detail = local_ai_runtime.failure_detail(RuntimeError("local_ai_memory_guard_blocked"))
    assert detail["error_type"] == "RuntimeError"
    assert detail["error_message"] == "local_ai_memory_guard_blocked"
    assert detail["guard_reason"] == "insufficient_memory_headroom"
    assert detail["memory_guard_passed"] is False
    assert detail["available_mb"] == 120.0
    assert detail["minimum_headroom_mb"] == 450.0
    assert detail["busy"] is True


def test_a_busy_batch_is_told_apart_from_a_memory_refusal(monkeypatch):
    monkeypatch.setattr(local_ai_runtime, "status", lambda: {
        "reason": None, "memory_guard_passed": True, "model_configured": True,
        "minimum_headroom_bytes": 450 * 1024 * 1024,
        "memory": {"available_bytes": 900 * 1024 * 1024},
        "inference_control": {"busy": True},
    })
    detail = local_ai_runtime.failure_detail(RuntimeError("local_ai_busy_engine_batch"))
    assert detail["error_message"] == "local_ai_busy_engine_batch"
    assert detail["memory_guard_passed"] is True
    assert detail["available_mb"] == 900.0


def test_a_failing_status_read_never_masks_the_original_failure(monkeypatch):
    def boom():
        raise OSError("cgroup unreadable")
    monkeypatch.setattr(local_ai_runtime, "status", boom)
    detail = local_ai_runtime.failure_detail(RuntimeError("local_ai_disabled"))
    assert detail["error_type"] == "RuntimeError"
    assert detail["error_message"] == "local_ai_disabled"
    assert detail["available_mb"] is None
