"""Shared Exness history-limit parsing used by isolated Demo and Real ledgers."""
from __future__ import annotations

import math
from typing import Any


def extract_deal_history_limits(
    response: dict[str, Any],
    operation_id: str = "getDealsHistory",
    operation_path: str | None = None,
) -> tuple[int, int]:
    """Return only explicitly published Exness history age/range limits."""
    limits = response.get("limits") if isinstance(response, dict) else None
    rest = limits.get("rest") if isinstance(limits, dict) else None
    methods = rest.get("methods") if isinstance(rest, dict) else None
    if not isinstance(methods, list):
        raise ValueError("exness_deal_history_limits_unavailable")
    method = next(
        (
            item for item in methods
            if isinstance(item, dict)
            and (
                item.get("api_operation_id") == operation_id
                or (operation_path and item.get("path") == operation_path)
            )
        ),
        None,
    )
    shape = method.get("limits") if isinstance(method, dict) else None
    age = shape.get("history_age_days") if isinstance(shape, dict) else None
    span = shape.get("history_range_days") if isinstance(shape, dict) else None
    if (
        not isinstance(age, int) or isinstance(age, bool) or age < 1
        or not isinstance(span, int) or isinstance(span, bool) or span < 1
    ):
        raise ValueError("exness_deal_history_age_or_range_limit_not_published")
    return age, span


def extract_deal_history_min_interval(
    response: dict[str, Any],
    operation_id: str = "getDealsHistory",
    operation_path: str | None = None,
) -> float:
    """Use published account-wide and operation-specific rates with spare capacity."""
    limits = response.get("limits") if isinstance(response, dict) else None
    rest = limits.get("rest") if isinstance(limits, dict) else None
    methods = rest.get("methods") if isinstance(rest, dict) else None
    global_rate = rest.get("global_account_rate") if isinstance(rest, dict) else None
    method = next(
        (
            item for item in methods
            if isinstance(item, dict)
            and (
                item.get("api_operation_id") == operation_id
                or (operation_path and item.get("path") == operation_path)
            )
        ),
        None,
    ) if isinstance(methods, list) else None
    operation_rate = method.get("rate_limit") if isinstance(method, dict) else None
    intervals = []
    for rate in (global_rate, operation_rate):
        if not isinstance(rate, dict):
            raise ValueError("exness_deal_history_rate_limit_unavailable")
        try:
            count = float(rate["limit"])
            window = float(rate["window_seconds"])
        except (KeyError, TypeError, ValueError):
            raise ValueError("exness_deal_history_rate_limit_unavailable") from None
        if not math.isfinite(count) or not math.isfinite(window) or count < 1 or window <= 0:
            raise ValueError("exness_deal_history_rate_limit_invalid")
        intervals.append(window / count)
    # Keep a 50% reserve for other app requests sharing the same account/API cluster.
    return max(0.25, max(intervals) * 1.5)
