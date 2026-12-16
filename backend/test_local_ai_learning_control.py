import local_ai_tools


def test_local_ai_learning_control_tool_is_registered_and_read_only():
    names = {
        item["function"]["name"]
        for item in local_ai_tools.TOOL_DEFINITIONS
        if isinstance(item, dict) and isinstance(item.get("function"), dict)
    }
    assert "get_learning_control_status" in names


def test_local_ai_learning_control_status_does_not_create_or_mutate_evidence(monkeypatch):
    # All storage reads are stubbed: the tool must not initialize or write databases.
    monkeypatch.setattr(local_ai_tools, "_read_rows", lambda *args, **kwargs: [])
    monkeypatch.setattr(local_ai_tools, "_read_rows_with_status", lambda *args, **kwargs: ([], "available"))
    result = local_ai_tools.dispatch_tool("get_learning_control_status", {})

    assert result["ok"] is True
    assert result["pending_approval_count"] == 0
    assert result["current_revisions"] == {"strategy": 0, "engines": 0}
    assert "no_cost_inclusive_closed_demo_outcomes" in result["evidence_blockers"]
    assert "no_verified_complete_eight_engine_forecasts" in result["evidence_blockers"]
    assert result["policy"]["real_data_used_for_learning"] is False
    assert result["policy"]["explicit_user_approval_required"] is True
    assert result["policy"]["automatic_settings_changes"] is False
    assert result["policy"]["automatic_orders"] is False
    assert result["cannot_approve_or_apply"] is True
    assert result["read_only"] is True

def test_local_ai_forward_forecast_metrics_are_demo_only(monkeypatch):
    queries = []

    def read_rows(path, query, params=()):
        queries.append(query)
        return []

    monkeypatch.setattr(local_ai_tools, "_read_rows_with_status",
                        lambda path, query, params=(): (queries.append(query) or [], "available"))
    report = local_ai_tools._forward_engine_metrics()

    assert queries
    assert "account_mode='demo'" in queries[0]
    assert "ensemble_complete=1" in queries[0]
    assert report["account_mode"] == "demo"
    assert report["pending_or_unresolved_included"] is False
    assert report["automatic_engine_changes"] is False


def test_learning_control_reports_unavailable_stores_instead_of_false_empty_evidence(monkeypatch):
    monkeypatch.setattr(local_ai_tools, "_read_rows", lambda *args, **kwargs: [])
    monkeypatch.setattr(local_ai_tools, "_read_rows_with_status", lambda *args, **kwargs: ([], "schema_or_query_unavailable"))
    result = local_ai_tools.dispatch_tool("get_learning_control_status", {})

    assert result["proposal_store_status"] == "schema_or_query_unavailable"
    assert "learning_proposal_store_unavailable" in result["evidence_blockers"]
    assert "demo_learning_store_unavailable" in result["evidence_blockers"]
    assert "forward_forecast_store_unavailable" in result["evidence_blockers"]
    assert "no_cost_inclusive_closed_demo_outcomes" not in result["evidence_blockers"]
    assert "no_verified_complete_eight_engine_forecasts" not in result["evidence_blockers"]


def test_read_rows_with_status_distinguishes_missing_database_and_missing_table(tmp_path):
    missing = tmp_path / "not-created.sqlite3"
    rows, status = local_ai_tools._read_rows_with_status(missing, "SELECT * FROM sample")
    assert rows == []
    assert status == "database_missing"
    assert missing.exists() is False

    existing = tmp_path / "existing.sqlite3"
    import sqlite3
    with sqlite3.connect(existing):
        pass
    rows, status = local_ai_tools._read_rows_with_status(existing, "SELECT * FROM missing_table")
    assert rows == []
    assert status == "schema_or_query_unavailable"



def test_local_ai_forward_metrics_exclude_flat_outcomes_from_directional_accuracy(monkeypatch):
    rows = [
        {"model": "chronos_2", "symbol": "EURUSD", "timeframe": "5m",
         "horizon_candles": 1, "origin_close": 1.1, "forecast_close": 1.11,
         "actual_close": 1.1},
        {"model": "chronos_2", "symbol": "EURUSD", "timeframe": "5m",
         "horizon_candles": 1, "origin_close": 1.1, "forecast_close": 1.11,
         "actual_close": 1.09},
    ]
    monkeypatch.setattr(local_ai_tools, "_read_rows_with_status",
                        lambda *args, **kwargs: (rows, "available"))

    report = local_ai_tools._forward_engine_metrics()

    assert report["records_scanned"] == 2
    assert report["directional_samples"] == 1
    assert report["non_directional_samples"] == 1
    assert report["groups"][0]["directional_accuracy_pct"] == 0.0


def test_local_ai_forward_metrics_reports_no_accuracy_when_all_outcomes_are_flat(monkeypatch):
    rows = [
        {"model": "chronos_2", "symbol": "EURUSD", "timeframe": "5m",
         "horizon_candles": 1, "origin_close": 1.1, "forecast_close": 1.11,
         "actual_close": 1.1},
    ]
    monkeypatch.setattr(local_ai_tools, "_read_rows_with_status",
                        lambda *args, **kwargs: (rows, "available"))

    report = local_ai_tools._forward_engine_metrics()

    assert report["directional_samples"] == 0
    assert report["non_directional_samples"] == 1
    assert report["groups"][0]["directional_accuracy_pct"] is None



def test_learning_control_blocks_forward_learning_when_only_flat_outcomes_exist(monkeypatch):
    monkeypatch.setattr(local_ai_tools, "_read_rows", lambda *args, **kwargs: [])
    monkeypatch.setattr(local_ai_tools, "_read_rows_with_status",
                        lambda *args, **kwargs: ([], "available"))
    monkeypatch.setattr(local_ai_tools, "_demo_metrics", lambda: {
        "storage_status": "available", "strategies": [],
    })
    monkeypatch.setattr(local_ai_tools, "_forward_engine_metrics", lambda: {
        "storage_status": "available", "records_scanned": 12,
        "directional_samples": 0, "non_directional_samples": 12,
        "groups": [], "account_mode": "demo",
    })

    result = local_ai_tools.dispatch_tool("get_learning_control_status", {})

    assert "no_verified_complete_eight_engine_forecasts" not in result["evidence_blockers"]
    assert "no_directional_forward_engine_evidence" in result["evidence_blockers"]
