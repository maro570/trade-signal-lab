"""Stop the book from being one trade in several costumes.

EURUSD, GBPUSD and gold can all be long the dollar at the same moment. Each looks like a
separate 1R of risk and together they are one decision, so a single dollar move takes three
stops. This clusters instruments by their recent daily correlation and caps the risk a
cluster may carry at once.

It is a brake, not a forecast: it never chooses a direction, never sizes, and never touches
the 1% risk of a trade it admits. When two candidates fall in the same cluster and the
cluster has room for one, the higher score wins and the other is recorded as blocked with the
reason, so the record shows what selectivity cost us.

An unknown correlation cannot cluster anything, and that is stated rather than assumed to be
zero: a brake that fails open must be visible as failing open.
"""
from __future__ import annotations

import math
from typing import Any, Iterable

CORRELATION_THRESHOLD = 0.7
CLUSTER_RISK_CAP_R = 1.0
MIN_RETURNS = 20


def _returns(series: Iterable[Any]) -> list[float]:
    values = []
    for item in series or []:
        try:
            values.append(float(item))
        except (TypeError, ValueError):
            return []
    return [b / a - 1.0 for a, b in zip(values, values[1:]) if a]


def correlation(a: Iterable[Any], b: Iterable[Any]) -> float | None:
    """Pearson correlation of two return series, aligned on the shorter one."""
    left, right = _returns(a), _returns(b)
    size = min(len(left), len(right))
    if size < MIN_RETURNS:
        return None
    left, right = left[-size:], right[-size:]
    mean_l, mean_r = sum(left) / size, sum(right) / size
    cov = sum((x - mean_l) * (y - mean_r) for x, y in zip(left, right))
    var_l = sum((x - mean_l) ** 2 for x in left)
    var_r = sum((y - mean_r) ** 2 for y in right)
    if var_l <= 0 or var_r <= 0:
        return None
    value = cov / math.sqrt(var_l * var_r)
    return round(max(-1.0, min(1.0, value)), 6)


def clusters(symbols: Iterable[str], pairs: dict[tuple[str, str], float | None], *,
             threshold: float = CORRELATION_THRESHOLD) -> list[list[str]]:
    """Group instruments whose correlation is at or above the threshold."""
    names = sorted({str(name).strip().upper() for name in symbols if str(name or "").strip()})
    parent = {name: name for name in names}

    def find(name: str) -> str:
        while parent[name] != name:
            parent[name] = parent[parent[name]]
            name = parent[name]
        return name

    for (left, right), value in (pairs or {}).items():
        left, right = str(left).upper(), str(right).upper()
        if left not in parent or right not in parent or value is None:
            continue
        if value >= threshold:
            a, b = find(left), find(right)
            if a != b:
                parent[b] = a
    groups: dict[str, list[str]] = {}
    for name in names:
        groups.setdefault(find(name), []).append(name)
    return sorted(groups.values(), key=lambda group: group[0])


def cluster_of(symbol: str, groups: list[list[str]]) -> list[str]:
    name = str(symbol or "").strip().upper()
    for group in groups:
        if name in group:
            return group
    return [name]


def open_risk_r(open_positions: Iterable[dict[str, Any]], group: list[str]) -> float:
    """Risk already carried by a cluster. One position is one R by policy."""
    members = {name.upper() for name in group}
    return float(sum(1 for row in open_positions or []
                     if str(row.get("symbol", row.get("instrument", ""))).upper() in members))


def decide(*, symbol: str, score: Any, groups: list[list[str]],
           open_positions: Iterable[dict[str, Any]] | None = None,
           cap_r: float = CLUSTER_RISK_CAP_R) -> dict[str, Any]:
    """Whether this candidate may be taken, given what its cluster already carries."""
    group = cluster_of(symbol, groups)
    carried = open_risk_r(open_positions or [], group)
    if carried + 1.0 <= cap_r + 1e-9:
        return {"allowed": True, "cluster": group, "open_risk_r": carried, "rule": ""}
    return {"allowed": False, "cluster": group, "open_risk_r": carried,
            "rule": "correlated_cluster_cap",
            "detail": f"{group[0]} cluster already carries {carried:g}R of {cap_r:g}R"}


def keep_higher(candidates: Iterable[dict[str, Any]], *,
                groups: list[list[str]]) -> dict[str, Any]:
    """Of candidates competing for the same cluster, which one survives and which are blocked."""
    rows = [row for row in candidates or [] if isinstance(row, dict)]
    by_cluster: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        key = cluster_of(str(row.get("symbol", row.get("instrument", ""))), groups)[0]
        by_cluster.setdefault(key, []).append(row)
    kept: list[dict[str, Any]] = []
    blocked: list[dict[str, Any]] = []
    for key, group_rows in by_cluster.items():
        ordered = sorted(group_rows, key=lambda row: float(row.get("score") or 0), reverse=True)
        kept.append(ordered[0])
        for row in ordered[1:]:
            blocked.append({"symbol": str(row.get("symbol", row.get("instrument", ""))),
                            "rule": "correlated_cluster_cap",
                            "detail": f"lower score than the kept {key} candidate"})
    return {"kept": kept, "blocked": blocked}
