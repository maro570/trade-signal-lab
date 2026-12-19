import local_ai_tools
def test_unknown_tool_rejected():
    assert local_ai_tools.dispatch_tool("execute_order", {}) == {"ok": False, "error": "tool_not_allowed"}
def test_arguments_are_closed():
    assert local_ai_tools.dispatch_tool("get_system_overview", {"path": "/etc/passwd"}) == {
        "ok": False, "error": "tool_takes_no_arguments"}
def test_real_activity_is_not_learning():
    result = local_ai_tools.dispatch_tool("get_real_activity_summary", {})
    assert result["account_mode"] == "real"
    assert result["learning_enabled"] is False
    assert result["execution_permission"] is False
def test_event_tool_redacts_details_and_uses_only_allowlisted_fields(monkeypatch, tmp_path):
    import json
    import sqlite3

    path = tmp_path / "learning.sqlite3"
    with sqlite3.connect(path) as db:
        db.execute(
            "CREATE TABLE supervisor_events(event_id TEXT,account_mode TEXT,event_type TEXT,occurred_at TEXT,payload_json TEXT)"
        )
        db.execute(
            "INSERT INTO supervisor_events VALUES(?,?,?,?,?)",
            ("e1", "real", "execution_status", "2026-12-05T00:00:00+00:00",
             json.dumps({"instrument": "EURUSD", "direction": "buy",
                         "details": {"account_number": "private", "balance": 1234},
                         "authorization": "secret"}))
        )
    monkeypatch.setattr(local_ai_tools.ai_supervisor, "_db_path", lambda: path)
    result = local_ai_tools.dispatch_tool("get_real_activity_summary", {})
    payload = result["events"][0]["payload"]
    assert payload == {"instrument": "EURUSD", "direction": "buy"}
    assert "private" not in json.dumps(result)
    assert "1234" not in json.dumps(result)
def test_recent_error_tool_is_sanitized_and_spans_demo_real_and_system(monkeypatch, tmp_path):
    import json
    import sqlite3

    path = tmp_path / "learning.sqlite3"
    with sqlite3.connect(path) as db:
        db.execute(
            "CREATE TABLE supervisor_events(event_id TEXT,account_mode TEXT,event_type TEXT,occurred_at TEXT,payload_json TEXT)"
        )
        db.executemany(
            "INSERT INTO supervisor_events VALUES(?,?,?,?,?)",
            [
                ("e-real", "real", "exception", "2026-12-05T00:00:00+00:00",
                 json.dumps({"component": "real_history_sync", "error_type": "TimeoutError",
                             "status": "sync_failed", "details": {"summary": "gateway timeout",
                             "api_key": "never-share"}})),
                ("e-demo", "demo", "exception", "2026-12-04T00:00:00+00:00",
                 json.dumps({"component": "demo_sync", "error_type": "HTTPStatusError",
                             "request_body": "private"})),
                ("e-ok", "system", "server_health", "2026-12-06T00:00:00+00:00",
                 json.dumps({"status": "ok"})),
            ],
        )
    monkeypatch.setattr(local_ai_tools.ai_supervisor, "_db_path", lambda: path)
    result = local_ai_tools.dispatch_tool("get_recent_errors", {})
    assert result["ok"] is True
    assert result["count"] == 2
    assert {item["account_mode"] for item in result["errors"]} == {"real", "demo"}
    encoded = json.dumps(result)
    assert "never-share" not in encoded
    assert "private" not in encoded
    assert result["raw_tracebacks_included"] is False



def test_project_control_plane_is_read_only_and_reports_observability_limits(monkeypatch):
    import local_ai_runtime

    monkeypatch.setattr(local_ai_tools, "_cloudflare_edge_health", lambda: {
        "ok": True, "status": "healthy", "http_status": 200, "latency_ms": 12.0,
        "read_only": True
    })
    monkeypatch.setattr(local_ai_runtime, "readiness_sync", lambda: {
        "enabled": True, "ready": False, "model_configured": True,
        "memory_guard_passed": True, "internet_search_status": "not_checked"
    })
    result = local_ai_tools.dispatch_tool("get_project_control_plane", {})
    assert result["ok"] is True
    assert result["read_only"] is True
    assert result["automatic_changes_applied"] is False
    assert result["subsystems"]["backend"]["status"] == "responding"
    assert result["subsystems"]["android_app"]["status"] == "not_runtime_observable_from_backend"
    assert result["subsystems"]["local_ai"]["runtime_ready"] is False
    assert result["authority"]["source_code_write"] is False
    assert result["authority"]["configuration_write"] is False
    assert result["authority"]["broker_order_execution"] is False
    assert result["authority"]["real_trading_activation"] is False



def test_source_inspection_is_allowlisted_bounded_and_redacts_secrets(monkeypatch, tmp_path):
    safe_file = tmp_path / "safe.py"
    safe_file.write_text('API_KEY = "very-secret-value-12345"\\nprint("hello")\\n', encoding="utf-8")
    monkeypatch.setattr(local_ai_tools, "_PROJECT_SOURCE_ALLOWLIST", {"test/safe.py": safe_file})
    result = local_ai_tools.dispatch_tool("inspect_project_source", {})
    assert result["ok"] is True
    assert result["allowlist_only"] is True
    assert result["arbitrary_paths_allowed"] is False
    assert result["write_permission"] is False
    assert result["command_execution"] is False
    encoded = str(result)
    assert "very-secret-value-12345" not in encoded
    assert "[REDACTED]" in encoded
    assert "1: API_KEY" in encoded


def test_source_inspection_unknown_tool_arguments_rejected():
    assert local_ai_tools.dispatch_tool("inspect_project_source", {"path": "/etc/passwd"}) == {
        "ok": False, "error": "tool_takes_no_arguments"}


def _configure_public_edge(monkeypatch):
    monkeypatch.setenv("TSL_PUBLIC_EDGE_URL", "https://edge.example.test")
    monkeypatch.setenv("TSL_PUBLIC_EDGE_ALLOWED_HOSTS", "edge.example.test")


def test_cloudflare_edge_health_probe_is_read_only_and_validates_worker_identity(monkeypatch):
    _configure_public_edge(monkeypatch)
    class FakeResponse:
        status_code = 200
        headers = {"x-tsl-request-id": "edge-test-123"}
        def json(self):
            return {"status": "ok", "component": "cloudflare_worker",
                    "worker": "trade-signal-lab", "observed_at": "2026-12-10T12:00:00Z",
                    "proxy_origin_configured": True, "upstream_application_probed": True,
                    "upstream_ok": True, "upstream_status": 200}

    calls = []
    monkeypatch.setattr(local_ai_tools.httpx, "get", lambda *args, **kwargs: (calls.append((args, kwargs)) or FakeResponse()))
    result = local_ai_tools.dispatch_tool("get_cloudflare_edge_health", {})
    assert result["ok"] is True
    assert result["status"] == "healthy"
    assert result["request_id"] == "edge-test-123"
    assert result["upstream_application_probed"] is True
    assert result["upstream_ok"] is True
    assert result["upstream_http_status"] == 200
    assert calls[0][1]["follow_redirects"] is False
    assert calls[0][1]["trust_env"] is False


def test_cloudflare_edge_health_rejects_wrong_worker_identity(monkeypatch):
    _configure_public_edge(monkeypatch)
    class FakeResponse:
        status_code = 200
        headers = {}
        def json(self):
            return {"status": "ok", "component": "cloudflare_worker",
                    "worker": "another-worker"}
    monkeypatch.setattr(local_ai_tools.httpx, "get", lambda *args, **kwargs: FakeResponse())
    result = local_ai_tools.dispatch_tool("get_cloudflare_edge_health", {})
    assert result["ok"] is False
    assert result["status"] == "invalid_health_response"


def test_cloudflare_edge_health_handles_network_failure(monkeypatch):
    _configure_public_edge(monkeypatch)
    def fail(*args, **kwargs):
        raise local_ai_tools.httpx.ConnectError("offline")
    monkeypatch.setattr(local_ai_tools.httpx, "get", fail)
    result = local_ai_tools.dispatch_tool("get_cloudflare_edge_health", {})
    assert result["ok"] is False
    assert result["status"] == "unreachable"
    assert result["read_only"] is True


def test_config_snapshot_reports_unreadable_existing_schema(tmp_path):
    import sqlite3

    path = tmp_path / "broken-engine-config.sqlite3"
    with sqlite3.connect(path):
        pass
    result = local_ai_tools._config_snapshot(path, "engine_config", {"global": {}})
    assert result["available"] is False
    assert result["reason"] == "configuration_store_unavailable"
    assert result["snapshot_source"] == "schema_or_query_unavailable"
def test_cloudflare_edge_health_does_not_claim_healthy_when_backend_probe_fails(monkeypatch):
    _configure_public_edge(monkeypatch)
    class FakeResponse:
        status_code = 200
        headers = {"x-tsl-request-id": "edge-upstream-fail"}
        def json(self):
            return {"status": "ok", "component": "cloudflare_worker",
                    "worker": "trade-signal-lab", "upstream_application_probed": True,
                    "upstream_ok": False, "upstream_status": 503}
    monkeypatch.setattr(local_ai_tools.httpx, "get", lambda *args, **kwargs: FakeResponse())
    result = local_ai_tools.dispatch_tool("get_cloudflare_edge_health", {})
    assert result["ok"] is False
    assert result["status"] == "upstream_unhealthy"
    assert result["upstream_application_probed"] is True
    assert result["upstream_http_status"] == 503


def test_cloudflare_edge_health_does_not_claim_connectivity_without_configuration(monkeypatch):
    monkeypatch.delenv("TSL_PUBLIC_EDGE_URL", raising=False)
    monkeypatch.delenv("TSL_PUBLIC_EDGE_ALLOWED_HOSTS", raising=False)
    monkeypatch.setattr(local_ai_tools.httpx, "get",
                        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("network probe must not run")))
    result = local_ai_tools.dispatch_tool("get_cloudflare_edge_health", {})
    assert result["ok"] is False and result["status"] == "not_configured"
    assert result["read_only"] is True


def test_cloudflare_edge_health_rejects_non_allowlisted_host(monkeypatch):
    monkeypatch.setenv("TSL_PUBLIC_EDGE_URL", "https://untrusted.example.test")
    monkeypatch.setenv("TSL_PUBLIC_EDGE_ALLOWED_HOSTS", "edge.example.test")
    monkeypatch.setattr(local_ai_tools.httpx, "get",
                        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("network probe must not run")))
    result = local_ai_tools.dispatch_tool("get_cloudflare_edge_health", {})
    assert result["ok"] is False and result["status"] == "invalid_configuration"
