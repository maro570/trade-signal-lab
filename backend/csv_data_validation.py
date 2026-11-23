"""Strict, dependency-free OHLC CSV validation for research-only workflows."""
from __future__ import annotations

import csv
import io
import math
from datetime import datetime, timezone
from typing import Any

TIMEFRAMES_SECONDS = {"1m": 60, "5m": 300, "15m": 900, "1h": 3600}
ALIASES = {
    "timestamp": {"timestamp", "time", "datetime", "date", "open_time", "opentime"},
    "open": {"open", "o"}, "high": {"high", "h"},
    "low": {"low", "l"}, "close": {"close", "c"},
    "volume": {"volume", "vol", "v"},
}


def _timestamp(value: str) -> int:
    raw = value.strip()
    if not raw:
        raise ValueError("timestamp is blank")
    try:
        number = float(raw)
        if not math.isfinite(number) or number <= 0:
            raise ValueError("timestamp must be a positive Unix value")
        # Milliseconds are accepted and normalized to seconds.
        return int(number / 1000) if number > 10_000_000_000 else int(number)
    except ValueError as exc:
        if raw.replace(".", "", 1).isdigit():
            raise exc
    normalized = raw[:-1] + "+00:00" if raw.endswith(("Z", "z")) else raw
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise ValueError("timestamp must be Unix seconds/milliseconds or ISO-8601") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("ISO-8601 timestamps must include an explicit UTC offset")
    return int(parsed.astimezone(timezone.utc).timestamp())


def validate_ohlc_csv(csv_text: str, *, symbol: str, timeframe: str,
                      source: str, timezone_name: str = "UTC",
                      max_rows: int = 100_000) -> dict[str, Any]:
    if timeframe not in TIMEFRAMES_SECONDS:
        raise ValueError("Supported timeframes: 1m, 5m, 15m, 1h")
    if not symbol.strip() or not source.strip() or not timezone_name.strip():
        raise ValueError("symbol, source and timezone metadata are required")
    if not csv_text.strip():
        raise ValueError("CSV body is empty")
    try:
        reader = csv.DictReader(io.StringIO(csv_text.lstrip("\ufeff")))
        if not reader.fieldnames:
            raise ValueError("CSV header is missing")
        normalized = {str(name).strip().lower(): name for name in reader.fieldnames if name}
        columns: dict[str, str] = {}
        for canonical, aliases in ALIASES.items():
            matches = [normalized[a] for a in aliases if a in normalized]
            if matches:
                columns[canonical] = matches[0]
        required = {"timestamp", "open", "high", "low", "close"}
        missing = sorted(required - columns.keys())
        if missing:
            raise ValueError("Missing required CSV columns: " + ", ".join(missing))
        rows = list(reader)
    except csv.Error as exc:
        raise ValueError(f"Malformed CSV: {exc}") from exc
    if not rows:
        raise ValueError("CSV contains no data rows")
    if len(rows) > max_rows:
        raise ValueError(f"CSV exceeds maximum of {max_rows} rows")

    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    parsed_rows: list[dict[str, Any]] = []
    for line_no, row in enumerate(rows, start=2):
        try:
            ts = _timestamp(str(row.get(columns["timestamp"], "")))
            values = {k: float(row[columns[k]]) for k in ("open", "high", "low", "close")}
            if not all(math.isfinite(v) and v > 0 for v in values.values()):
                raise ValueError("OHLC values must be finite and greater than zero")
            if values["high"] < max(values["open"], values["close"], values["low"]):
                raise ValueError("high is below another OHLC value")
            if values["low"] > min(values["open"], values["close"], values["high"]):
                raise ValueError("low is above another OHLC value")
            item: dict[str, Any] = {"timestamp": ts, **values}
            if "volume" in columns and str(row.get(columns["volume"], "")).strip():
                volume = float(row[columns["volume"]])
                if not math.isfinite(volume) or volume < 0:
                    raise ValueError("volume must be finite and non-negative")
                item["volume"] = volume
            parsed_rows.append(item)
        except (TypeError, ValueError, KeyError) as exc:
            errors.append({"row": line_no, "reason": str(exc)})

    timestamps = [r["timestamp"] for r in parsed_rows]
    duplicates = len(timestamps) - len(set(timestamps))
    if duplicates:
        errors.append({"row": None, "reason": f"{duplicates} duplicate timestamp(s)"})
    if any(b <= a for a, b in zip(timestamps, timestamps[1:])):
        errors.append({"row": None, "reason": "timestamps are not strictly increasing"})

    expected = TIMEFRAMES_SECONDS[timeframe]
    gaps = []
    for previous, current in zip(timestamps, timestamps[1:]):
        delta = current - previous
        if delta > expected:
            gaps.append({"from": previous, "to": current, "missing_intervals_estimate": max(0, delta // expected - 1)})
        elif delta < expected:
            warnings.append({"type": "irregular_interval", "from": previous, "to": current, "seconds": delta})
    if gaps:
        warnings.append({"type": "time_gaps", "count": len(gaps)})
    if len(parsed_rows) != len(rows):
        warnings.append({"type": "invalid_rows_excluded", "count": len(rows) - len(parsed_rows)})

    valid = not errors and len(parsed_rows) == len(rows)
    return {
        "valid": valid,
        "execution": "paper_only",
        "metadata": {"symbol": symbol.strip().upper(), "timeframe": timeframe,
                      "source": source.strip(), "timezone": timezone_name.strip(),
                      "timestamp_storage": "UTC Unix seconds"},
        "summary": {"rows_received": len(rows), "rows_valid": len(parsed_rows),
                    "rows_invalid": len(rows) - len(parsed_rows),
                    "duplicate_timestamps": duplicates, "time_gaps": len(gaps),
                    "expected_interval_seconds": expected,
                    "first_timestamp": timestamps[0] if timestamps else None,
                    "last_timestamp": timestamps[-1] if timestamps else None,
                    "volume_column_present": "volume" in columns},
        "errors": errors[:200], "warnings": warnings,
        "gap_details": gaps[:200],
        "data_provenance_note": "Source metadata is user-declared and has not been independently authenticated.",
        "broker_parity": "not_verified",
        "disclaimer": "Research validation only; not a broker feed verification or trading instruction.",
    }
