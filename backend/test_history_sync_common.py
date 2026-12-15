import math

import pytest

import demo_history_sync
import history_sync_common
import real_history_sync


def _limits(global_limit=10, global_window=2, operation_limit=4, operation_window=2):
    return {
        "limits": {
            "rest": {
                "global_account_rate": {
                    "limit": global_limit,
                    "window_seconds": global_window,
                },
                "methods": [
                    {
                        "api_operation_id": "getDealsHistory",
                        "path": "/v1/history/accounts/{account_id}/deals",
                        "rate_limit": {
                            "limit": operation_limit,
                            "window_seconds": operation_window,
                        },
                        "limits": {
                            "history_age_days": 30,
                            "history_range_days": 7,
                        },
                    }
                ],
            }
        }
    }


def test_demo_and_real_keep_compatibility_exports_from_shared_module():
    assert demo_history_sync.extract_deal_history_limits is history_sync_common.extract_deal_history_limits
    assert real_history_sync.extract_deal_history_limits is history_sync_common.extract_deal_history_limits
    assert demo_history_sync.extract_deal_history_min_interval is history_sync_common.extract_deal_history_min_interval
    assert real_history_sync.extract_deal_history_min_interval is history_sync_common.extract_deal_history_min_interval


def test_history_limits_are_published_and_operation_scoped():
    response = _limits()
    assert history_sync_common.extract_deal_history_limits(response) == (30, 7)
    assert history_sync_common.extract_deal_history_limits(
        response, "other-operation", "/v1/history/accounts/{account_id}/deals"
    ) == (30, 7)
    with pytest.raises(ValueError, match="age_or_range_limit_not_published"):
        history_sync_common.extract_deal_history_limits({"limits": {"rest": {"methods": []}}})


def test_minimum_interval_reserves_capacity_for_shared_account():
    # max(2/10, 2/4) * 1.5 = 0.75 seconds
    assert history_sync_common.extract_deal_history_min_interval(_limits()) == pytest.approx(0.75)


@pytest.mark.parametrize(
    "response",
    [
        {"limits": {"rest": {"methods": []}}},
        {"limits": {"rest": {"global_account_rate": {"limit": 10, "window_seconds": 1}, "methods": [
            {"api_operation_id": "getDealsHistory", "rate_limit": {"limit": 0, "window_seconds": 1}}
        ]}}},
        {"limits": {"rest": {"global_account_rate": {"limit": 10, "window_seconds": 1}, "methods": [
            {"api_operation_id": "getDealsHistory", "rate_limit": {"limit": math.nan, "window_seconds": 1}}
        ]}}},
    ],
)
def test_minimum_interval_fails_closed_on_missing_or_invalid_limits(response):
    with pytest.raises(ValueError):
        history_sync_common.extract_deal_history_min_interval(response)
