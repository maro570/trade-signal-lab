#!/usr/bin/env python3
"""Fetch the public half of the X1 slice: VIX, US 2y, euro-area 2y, scheduled events.

Public endpoints only, no key, no account, no broker call. Standard library only.
Every source here was checked reachable on 17 Dec 2026.

Deliberately not from FRED: its terms prohibit use in connection with the development
of any software system or machine learning. The same numbers come from the publishers.

What this cannot fetch, and must come from the server instead:

  bars.csv     EURUSD H1 (full history) and gold/silver, via backend/exness_api.py
               read_candles, aggregated to 4h. H1 and above carry full history.
  engines.csv  the eight engines' forecasts per bar. Only a dense replay produces this;
               the live journal (forecast_observations) is sparse and cannot stand in.

Usage:
  python3 research/fetch_external_x1.py --out research/data/x1 --years 2015-2026
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

TIMEOUT = 90
UA = {"User-Agent": "trade-signal-lab-research/1.0"}

VIX_URL = "https://cdn-api.cboe.com/api/global/us_indices/daily_prices/VIX_History.csv"
TREASURY_URL = ("https://home.treasury.gov/resource-center/data-chart-center/interest-rates/"
                "daily-treasury-rates.csv/{year}/all?type=daily_treasury_yield_curve"
                "&field_tdr_date_value={year}&_format=csv")
ECB_URL = ("https://data-api.ecb.europa.eu/service/data/YC/B.U2.EUR.4F.G_N_A.SV_C_YM.SR_2Y"
           "?format=csvdata&startPeriod={start}")
CALENDAR_URL = "https://api.fxmacrodata.com/v1/calendar/{currency}"


def get(url: str) -> str:
    request = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
        return response.read().decode("utf-8", "replace")


def write_rows(path: Path, header: list[str], rows: list[list]) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        writer.writerows(rows)
    return len(rows)


def fetch_vix(out: Path) -> int:
    rows = []
    for row in csv.DictReader(io.StringIO(get(VIX_URL))):
        try:
            rows.append([row["DATE"], float(row["CLOSE"])])
        except (KeyError, TypeError, ValueError):
            continue
    return write_rows(out / "vix.csv", ["date", "close"], rows)


def fetch_treasury(out: Path, years: list[int]) -> int:
    rows = []
    for year in years:
        try:
            text = get(TREASURY_URL.format(year=year))
        except urllib.error.HTTPError as error:
            print(f"  treasury {year}: HTTP {error.code}, skipped")
            continue
        for row in csv.DictReader(io.StringIO(text)):
            value = row.get("2 Yr")
            if row.get("Date") and value:
                rows.append([row["Date"], float(value)])
    rows.sort(key=lambda item: datetime.strptime(item[0], "%m/%d/%Y"))
    return write_rows(out / "us2y.csv", ["date", "value"], rows)


def fetch_ecb(out: Path, start: str) -> int:
    text = get(ECB_URL.format(start=start))
    rows = []
    for row in csv.DictReader(io.StringIO(text)):
        if row.get("TIME_PERIOD") and row.get("OBS_VALUE"):
            rows.append([row["TIME_PERIOD"], float(row["OBS_VALUE"])])
    rows.sort()
    return write_rows(out / "ea2y.csv", ["date", "value"], rows)


def fetch_calendar(out: Path, currencies: list[str]) -> int:
    """Scheduled releases only. The free tier is forward-looking and reports
    point_in_time_safe false, so it can supply the schedule ahead of time but never
    a historical surprise. History has to be rebuilt from official release calendars."""
    rows = []
    for currency in currencies:
        try:
            payload = json.loads(get(CALENDAR_URL.format(currency=currency.lower())))
        except (urllib.error.HTTPError, urllib.error.URLError, json.JSONDecodeError) as error:
            print(f"  calendar {currency}: {error}, skipped")
            continue
        for item in payload.get("data", []):
            stamp = item.get("announcement_datetime_utc")
            if not stamp:
                continue
            rows.append([stamp, currency.upper(), str(item.get("event_importance", "")).lower(),
                         str(item.get("name", ""))])
    rows.sort()
    return write_rows(out / "events.csv", ["ts", "currency", "importance", "name"], rows)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path(__file__).resolve().parent / "data" / "x1")
    parser.add_argument("--years", default="2015-2026")
    parser.add_argument("--currencies", default="usd,eur")
    args = parser.parse_args()
    first, _, last = args.years.partition("-")
    years = list(range(int(first), int(last or first) + 1))
    out = args.out
    out.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    print(f"writing {out} at {now}")
    steps = (
        ("vix.csv   ", lambda: fetch_vix(out)),
        ("us2y.csv  ", lambda: fetch_treasury(out, years)),
        ("ea2y.csv  ", lambda: fetch_ecb(out, f"{years[0]}-01-01")),
        ("events.csv", lambda: fetch_calendar(out, args.currencies.split(","))),
    )
    for label, step in steps:
        try:
            print(f"  {label} ", step(), "rows")
        except Exception as error:  # one slow or failing publisher must not stop the rest
            print(f"  {label}  failed: {type(error).__name__}: {error}")
    print("bars.csv and engines.csv still have to come from the server; see the docstring.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
