import local_ai_tools
def test_tool_catalog_is_read_only():
    names = {item["function"]["name"] for item in local_ai_tools.TOOL_DEFINITIONS}
    assert names == {"get_system_overview", "get_engine_configuration", "get_strategy_configuration",
        "get_demo_learning_summary", "get_real_activity_summary", "get_ai_provider_health"}
    assert not any("set_" in name or "update_" in name or "trade" in name for name in names)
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
