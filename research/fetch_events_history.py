#!/usr/bin/env python3
"""Rebuild historical FOMC decision times from the Federal Reserve's own calendar.

The free economic calendar is forward-looking and reports point_in_time_safe false,
so it cannot supply a 2019-2026 event history. The Fed publishes its calendar with a
statement link per meeting, and the statement date is the decision day, so the history
can be rebuilt exactly rather than approximated.

Only FOMC is covered. The ECB publishes decisions too, but its index page mixes them
with other releases, so its dates are left out until a verified parse exists: a wrong
event time is worse than a missing one.

Writes events.csv in the shape the harness reads: ts,currency,importance,name.

Usage:
  python3 research/fetch_events_history.py --out research/data/x1
"""
from __future__ import annotations

import argparse
import csv
import re
import urllib.request
from datetime import datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

FOMC_URL = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"
HISTORY_URL = "https://www.federalreserve.gov/monetarypolicy/fomchistorical{year}.htm"
UA = {"User-Agent": "trade-signal-lab-research/1.0"}
STATEMENT = re.compile(r"monetary(\d{4})(\d{2})(\d{2})a\.htm")
NEW_YORK = ZoneInfo("America/New_York")
DECISION = time(14, 0)  # the statement lands at 14:00 New York time


def fetch(url: str) -> str:
    request = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.read().decode("utf-8", "replace")


def decision_dates(html: str) -> list[datetime]:
    seen = {}
    for match in STATEMENT.finditer(html):
        year, month, day = (int(part) for part in match.groups())
        try:
            moment = datetime(year, month, day, DECISION.hour, DECISION.minute, tzinfo=NEW_YORK)
        except ValueError:
            continue
        seen[moment.date()] = moment
    return [seen[key] for key in sorted(seen)]


def build(out: Path, since: int = 2015) -> int:
    """Write events.csv and return the row count. Raises if the parse looks wrong."""
    this_year = datetime.now(ZoneInfo("America/New_York")).year
    found: dict = {}
    for year in range(since, this_year + 1):
        url = FOMC_URL if year >= 2021 else HISTORY_URL.format(year=year)
        try:
            for moment in decision_dates(fetch(url)):
                found[moment.date()] = moment
        except Exception as error:
            print(f"  {year}: {type(error).__name__}, skipped")
    moments = [found[key] for key in sorted(found)]
    by_year: dict[int, int] = {}
    for moment in moments:
        by_year[moment.year] = by_year.get(moment.year, 0) + 1
    print("FOMC decision days found per year:", dict(sorted(by_year.items())))
    thin = [year for year, count in by_year.items() if count < 7]
    if thin:
        raise ValueError(f"fewer than seven meetings in {thin} - the parse is wrong")
    out.mkdir(parents=True, exist_ok=True)
    path = out / "events.csv"
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["ts", "currency", "importance", "name"])
        for moment in moments:
            writer.writerow([moment.astimezone(ZoneInfo("UTC")).strftime("%Y-%m-%dT%H:%M:%SZ"),
                             "USD", "high", "fomc_statement"])
    print(f"wrote {len(moments)} rows to {path} ({moments[0].date()} to {moments[-1].date()})")
    return len(moments)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path(__file__).resolve().parent / "data" / "x1")
    parser.add_argument("--since", type=int, default=2015)
    args = parser.parse_args()
    try:
        build(args.out, args.since)
    except ValueError as error:
        print(f"refusing to write: {error}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
