import subprocess

import local_ai_runtime


def test_recovery_does_not_start_when_memory_guard_fails(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(local_ai_runtime, "_enabled", lambda: True)
    monkeypatch.setattr(local_ai_runtime, "status", lambda: {
        "enabled": True, "model_configured": True,
        "memory_guard_passed": False, "reason": "insufficient_memory_headroom",
    })
    monkeypatch.setattr(local_ai_runtime, "_LOCAL_AI_ROOT", tmp_path)
    (tmp_path / "start-local-ai.sh").write_text("#!/bin/sh\nexit 0\n")
    monkeypatch.setattr(local_ai_runtime.subprocess, "run",
                        lambda *args, **kwargs: calls.append(args) or None)

    result = local_ai_runtime._try_start_local_server()

    assert result == {"started": False, "reason": "insufficient_memory_headroom"}
    assert calls == []


def test_recovery_uses_existing_launcher_and_never_installs_model(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(local_ai_runtime, "_enabled", lambda: True)
    monkeypatch.setattr(local_ai_runtime, "status", lambda: {
        "enabled": True, "model_configured": True, "memory_guard_passed": True,
    })
    monkeypatch.setattr(local_ai_runtime, "_LOCAL_AI_ROOT", tmp_path)
    script = tmp_path / "start-local-ai.sh"
    script.write_text("#!/bin/sh\nexit 0\n")
    monkeypatch.setattr(local_ai_runtime, "_LAST_LOCAL_AI_START_ATTEMPT", 0.0)

    def fake_run(args, **kwargs):
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, "started", "")

    monkeypatch.setattr(local_ai_runtime.subprocess, "run", fake_run)
    result = local_ai_runtime._try_start_local_server()

    assert result["started"] is True
    assert calls == [["bash", str(script)]]
    assert not (tmp_path / "model.gguf").exists()


def test_sync_readiness_never_blocks_or_starts_recovery(monkeypatch):
    monkeypatch.setattr(local_ai_runtime, "_enabled", lambda: True)
    monkeypatch.setattr(local_ai_runtime, "status", lambda: {
        "enabled": True, "model_configured": True, "memory_guard_passed": True,
        "reason": None,
    })
    monkeypatch.setattr(local_ai_runtime, "_probe_internet_sync",
                        lambda: (_ for _ in ()).throw(AssertionError("sync path must not probe outbound internet")))
    monkeypatch.setattr(local_ai_runtime, "_probe_local_health_sync", lambda: False)
    monkeypatch.setattr(local_ai_runtime, "_try_start_local_server",
                        lambda: (_ for _ in ()).throw(AssertionError("sync readiness must not start or wait")))
    result = local_ai_runtime.readiness_sync()
    assert result["ready"] is False
    assert result["reason"] == "local_ai_server_unreachable"
    assert result["internet_search_status"] == "not_checked"
    assert "recovery" not in result
