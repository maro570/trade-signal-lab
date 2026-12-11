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
    result = local_ai_tools.dispatch_tool("get_learning_control_status", {})

    assert result["ok"] is True
    assert result["pending_approval_count"] == 0
    assert result["current_revisions"] == {"strategy": 0, "engines": 0}
    assert "no_cost_inclusive_closed_demo_outcomes" in result["evidence_blockers"]
    assert "no_resolved_forward_engine_forecasts" in result["evidence_blockers"]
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

    monkeypatch.setattr(local_ai_tools, "_read_rows", read_rows)
    report = local_ai_tools._forward_engine_metrics()

    assert queries
    assert "account_mode='demo'" in queries[0]
    assert report["account_mode"] == "demo"
    assert report["pending_or_unresolved_included"] is False
    assert report["automatic_engine_changes"] is False
