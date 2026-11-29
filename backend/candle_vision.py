"""Conservative OHLC reconstruction from a user-consented chart screenshot.

This is a calibrated pixel parser, not a universal chart reader. It only accepts
explicit chart ROI, vertical price calibration, candle colors and right-edge time.
Ambiguous charts are rejected rather than converted into fabricated candles.
"""
from __future__ import annotations

import base64
import binascii
import math
import re
from typing import Any

import cv2
import numpy as np


def _hex_rgb(value: str) -> tuple[int, int, int]:
    if not re.fullmatch(r"#[0-9A-Fa-f]{6}", value or ""):
        raise ValueError("Candle colors must be six-digit #RRGGBB values")
    return tuple(int(value[i:i + 2], 16) for i in (1, 3, 5))


def _color_mask(rgb: np.ndarray, color: tuple[int, int, int], tolerance: float) -> np.ndarray:
    delta = rgb.astype(np.int16) - np.asarray(color, dtype=np.int16)
    distance = np.sqrt(np.sum(delta.astype(np.float32) ** 2, axis=2))
    return distance <= tolerance


def _runs(columns: np.ndarray, max_gap: int = 0) -> list[tuple[int, int]]:
    indices = np.flatnonzero(columns)
    if not len(indices):
        return []
    groups: list[list[int]] = [[int(indices[0])]]
    for x in indices[1:]:
        if int(x) - groups[-1][-1] <= max_gap + 1:
            groups[-1].append(int(x))
        else:
            groups.append([int(x)])
    return [(g[0], g[-1]) for g in groups]


def reconstruct_candles(
    image_base64: str,
    roi: dict[str, float],
    price_at_top: float,
    price_at_bottom: float,
    timeframe_seconds: int,
    rightmost_timestamp: int,
    bullish_color: str,
    bearish_color: str,
    max_candles: int = 120,
    color_tolerance: float = 65.0,
) -> dict[str, Any]:
    if not image_base64 or len(image_base64) > 12_000_000:
        raise ValueError("Image payload is empty or too large")
    encoded = image_base64.split(",", 1)[-1]
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("Image must be valid base64 PNG/JPEG data") from exc
    if len(raw) > 8_000_000:
        raise ValueError("Decoded image exceeds 8 MB")
    arr = np.frombuffer(raw, dtype=np.uint8)
    bgr = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if bgr is None:
        raise ValueError("Image could not be decoded")
    height, width = bgr.shape[:2]
    if width < 200 or height < 120 or width > 5000 or height > 5000:
        raise ValueError("Image dimensions are outside supported limits")
    required_roi = {"x", "y", "width", "height"}
    if set(roi) != required_roi or any(not math.isfinite(float(roi[k])) for k in required_roi):
        raise ValueError("ROI must contain finite x, y, width and height values")
    if not (0 <= roi["x"] < 1 and 0 <= roi["y"] < 1 and 0 < roi["width"] <= 1 and 0 < roi["height"] <= 1
            and roi["x"] + roi["width"] <= 1 and roi["y"] + roi["height"] <= 1):
        raise ValueError("ROI coordinates must be normalized to the image")
    x0, y0 = int(roi["x"] * width), int(roi["y"] * height)
    x1, y1 = int((roi["x"] + roi["width"]) * width), int((roi["y"] + roi["height"]) * height)
    chart = cv2.cvtColor(bgr[y0:y1, x0:x1], cv2.COLOR_BGR2RGB)
    ch, cw = chart.shape[:2]
    if cw < 160 or ch < 80:
        raise ValueError("Selected chart region is too small")
    if not all(math.isfinite(v) for v in (price_at_top, price_at_bottom)) or price_at_top <= price_at_bottom:
        raise ValueError("Price calibration must descend from top to bottom")
    if timeframe_seconds not in {60, 300, 900, 3600} or rightmost_timestamp <= 0:
        raise ValueError("Unsupported timeframe or right-edge timestamp")
    if not 60 <= max_candles <= 300:
        raise ValueError("max_candles must be between 60 and 300")
    if not 20 <= color_tolerance <= 130:
        raise ValueError("color_tolerance must be between 20 and 130")

    up_rgb, down_rgb = _hex_rgb(bullish_color), _hex_rgb(bearish_color)
    up_mask = _color_mask(chart, up_rgb, color_tolerance)
    down_mask = _color_mask(chart, down_rgb, color_tolerance)
    if np.any(up_mask & down_mask):
        raise ValueError("Bullish and bearish color ranges overlap; choose clearer colors")

    detected: list[tuple[int, int, int, float, float, float, float, str]] = []
    for mask, direction in ((up_mask, "bullish"), (down_mask, "bearish")):
        for left, right in _runs(mask.any(axis=0), max_gap=0):
            span = right - left + 1
            if span > 18:
                continue  # likely an indicator/overlay, not an individual candle
            ys, xs = np.where(mask[:, left:right + 1])
            if len(ys) < 3:
                continue
            row_counts = np.bincount(ys, minlength=ch)
            body_rows = np.flatnonzero(row_counts >= max(2, math.ceil(span * 0.45)))
            if len(body_rows) < 2:
                continue
            body_top, body_bottom = int(body_rows.min()), int(body_rows.max())
            wick_top, wick_bottom = int(ys.min()), int(ys.max())
            if body_bottom - body_top < 1 or wick_bottom - wick_top < 2:
                continue
            # Convert image y to calibrated price. Pixel centers avoid boundary bias.
            scale = (price_at_top - price_at_bottom) / max(ch - 1, 1)
            high = price_at_top - wick_top * scale
            low = price_at_top - wick_bottom * scale
            open_y, close_y = ((body_bottom, body_top) if direction == "bullish"
                               else (body_top, body_bottom))
            open_price = price_at_top - open_y * scale
            close_price = price_at_top - close_y * scale
            detected.append((left, right, wick_top, high, low, open_price, close_price, direction))

    detected.sort(key=lambda item: item[0])
    # Same-x detections can arise from anti-aliased color fringes; reject, don't guess.
    deduped = []
    for item in detected:
        if deduped and item[0] <= deduped[-1][1]:
            raise ValueError("Overlapping candle detections; chart colors or ROI are ambiguous")
        deduped.append(item)
    if len(deduped) < 60:
        raise ValueError(f"Only {len(deduped)} candles reconstructed; at least 60 are required")
    deduped = deduped[-max_candles:]
    candles = []
    count = len(deduped)
    for index, item in enumerate(deduped):
        left, right, _, high, low, open_price, close_price, _ = item
        timestamp = rightmost_timestamp - (count - index - 1) * timeframe_seconds
        high = max(high, open_price, close_price)
        low = min(low, open_price, close_price)
        candles.append({"timestamp": timestamp, "open": open_price, "high": high,
                        "low": low, "close": close_price})
    if any(candles[i]["timestamp"] >= candles[i + 1]["timestamp"] for i in range(count - 1)):
        raise ValueError("Timestamp reconstruction failed")
    return {
        "candles": candles,
        "count": count,
        "calibration": {"price_at_top": price_at_top, "price_at_bottom": price_at_bottom,
                        "chart_width_px": cw, "chart_height_px": ch},
        "confidence": "calibrated_pixel_heuristic_not_verified_market_data",
        "limitations": [
            "Requires user-selected chart region, candle colors, price scale and right-edge time",
            "Linear vertical price scale is assumed; logarithmic or distorted charts are rejected by policy",
            "Screenshot pixels do not establish verified broker quotes or OTC authenticity",
            "Do not use as a live entry signal until validated against manually labeled screenshots"
        ],
        "execution": "research_only_no_broker_orders"
    }
