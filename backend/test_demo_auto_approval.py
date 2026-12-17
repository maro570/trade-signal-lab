"""The demo places its own candidates; the real book never does.

Every gate still applies on the demo path - eligibility, the veto, the loss brake, the
pre-trade checks - and each can still refuse. What changes is only that a candidate no longer
waits for a person who is asleep.
"""
import main


def test_demo_auto_approves_by_default(monkeypatch):
    monkeypatch.delenv("LIVE_AUTO_DEMO_AUTO_APPROVE", raising=False)
    assert main._demo_auto_approval("demo") is True


def test_demo_auto_approval_can_be_turned_off(monkeypatch):
    monkeypatch.setenv("LIVE_AUTO_DEMO_AUTO_APPROVE", "false")
    assert main._demo_auto_approval("demo") is False


def test_the_real_book_never_auto_approves_whatever_is_set(monkeypatch):
    monkeypatch.setenv("LIVE_AUTO_DEMO_AUTO_APPROVE", "true")
    monkeypatch.setenv("LIVE_AUTO_UNATTENDED_ORDERS_ENABLED", "true")
    assert main._demo_auto_approval("real") is False
    assert main._demo_auto_approval("REAL") is False
    assert main._demo_auto_approval("") is False
    assert main._demo_auto_approval("production") is False


def test_a_demo_cycle_does_not_leave_the_candidate_waiting(tmp_path, monkeypatch):
    import test_auto_live as helper
    main_module = helper._patch_veto_cycle(monkeypatch, tmp_path, "approve")
    monkeypatch.setenv("LIVE_AUTO_DEMO_AUTO_APPROVE", "true")
    monkeypatch.setattr(main_module, "_auto_live_execute_candidate",
                        lambda candidate: {"order_id": "demo-1"})
    result = main_module._auto_live_cycle()
    assert result["decision"] == "ORDER_ACCEPTED"
    assert result["orders_sent"] is True


def test_a_real_cycle_still_waits_for_a_person(tmp_path, monkeypatch):
    import test_auto_live as helper
    main_module = helper._patch_veto_cycle(monkeypatch, tmp_path, "approve")
    monkeypatch.setenv("LIVE_AUTO_DEMO_AUTO_APPROVE", "true")
    monkeypatch.setenv("LIVE_AUTO_UNATTENDED_ORDERS_ENABLED", "true")
    import auto_live as al
    al.select_account("real")
    al.set_state(armed="1", instrument="EURUSD", timeframe="5m")
    called = {"execute": 0}
    monkeypatch.setattr(main_module, "_auto_live_execute_candidate",
                        lambda candidate: called.__setitem__("execute", called["execute"] + 1))
    result = main_module._auto_live_cycle()
    assert called["execute"] == 0
    assert result["decision"] in {"AWAITING_APPROVAL", "SIGNAL_CANDIDATE", "WAIT"}


def test_the_unattended_path_cannot_reach_the_real_book(monkeypatch):
    """Two settings that were each reasonable alone must not add up to an unattended real book."""
    monkeypatch.setenv("LIVE_AUTO_DEMO_AUTO_APPROVE", "false")
    monkeypatch.setenv("LIVE_AUTO_UNATTENDED_ORDERS_ENABLED", "true")
    state = {"require_trade_approval": "0"}
    assert main._may_execute_without_human("demo", state) is True    # the operator's own choice
    assert main._may_execute_without_human("real", state) is False
    assert main._may_execute_without_human("REAL", state) is False


def test_a_real_cycle_with_every_setting_on_still_does_not_execute(tmp_path, monkeypatch):
    import test_auto_live as helper
    import auto_live as al

    main_module = helper._patch_veto_cycle(monkeypatch, tmp_path, "approve")
    monkeypatch.setenv("LIVE_AUTO_DEMO_AUTO_APPROVE", "true")
    monkeypatch.setenv("LIVE_AUTO_UNATTENDED_ORDERS_ENABLED", "true")
    al.select_account("real")
    al.set_state(armed="1", instrument="EURUSD", timeframe="5m", require_trade_approval="0")
    called = {"execute": 0}
    monkeypatch.setattr(main_module, "_auto_live_execute_candidate",
                        lambda candidate: called.__setitem__("execute", called["execute"] + 1))
    result = main_module._auto_live_cycle()
    assert called["execute"] == 0
    assert result["decision"] in {"AWAITING_APPROVAL", "SIGNAL_CANDIDATE", "WAIT"}
