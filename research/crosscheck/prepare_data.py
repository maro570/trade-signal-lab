"""Download and clean the frozen hourly OHLC used by both engines.

Source: Yahoo Finance chart API (free, no key). One request per instrument, 730 days of
1h bars, then the last 2000 bars are kept. Cleaning is deliberately conservative and is
applied ONCE, before either engine runs, so both engines read byte-identical files:

  * drop any bar whose timestamp is not aligned to the hour (an in-progress bar),
  * drop any bar that violates OHLC geometry (low > min(open, close) or
    high < max(open, close)) rather than repairing it,
  * drop duplicate or out-of-order timestamps.

Every drop is counted and printed, and the SHA-256 of each written file goes into
data_manifest.json so the comparison can prove both engines read the same bytes.
"""
from __future__ import annotations
import csv, hashlib, json, urllib.parse, urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = HERE / "data"
UNIVERSE = json.loads((HERE / "universe.json").read_text())
SOURCES = {
    "EURUSD": "EURUSD=X", "GBPUSD": "GBPUSD=X", "USDJPY": "USDJPY=X",
    "XAUUSD": "GC=F", "BTCUSD": "BTC-USD", "ETHUSD": "ETH-USD",
}
BARS = 2000


def fetch(symbol: str) -> list[list[float]]:
    url = ("https://query1.finance.yahoo.com/v8/finance/chart/"
           + urllib.parse.quote(symbol) + "?interval=1h&range=730d&includePrePost=false")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=60) as response:
        payload = json.load(response)
    result = payload["chart"]["result"][0]
    stamps = result["timestamp"]
    quote = result["indicators"]["quote"][0]
    rows = []
    for index, stamp in enumerate(stamps):
        values = [quote[k][index] for k in ("open", "high", "low", "close")]
        if any(v is None for v in values):
            continue
        rows.append([int(stamp)] + [float(v) for v in values] + [float(quote["volume"][index] or 0.0)])
    return rows


def clean(rows: list[list[float]]) -> tuple[list[list[float]], dict]:
    kept, drops = [], {"not_hour_aligned": 0, "ohlc_geometry": 0, "duplicate_or_out_of_order": 0}
    for row in rows:
        stamp, o, h, l, c = row[0], row[1], row[2], row[3], row[4]
        if stamp % 3600:
            drops["not_hour_aligned"] += 1
            continue
        if l > min(o, c) + 1e-12 or h < max(o, c) - 1e-12:
            drops["ohlc_geometry"] += 1
            continue
        if kept and stamp <= kept[-1][0]:
            drops["duplicate_or_out_of_order"] += 1
            continue
        kept.append(row)
    return kept[-BARS:], drops


def main() -> None:
    DATA.mkdir(exist_ok=True)
    manifest = {"source": "Yahoo Finance chart API, interval=1h, range=730d", "bars_per_instrument": BARS, "files": {}}
    for item in UNIVERSE["instruments"]:
        symbol = item["symbol"]
        raw = fetch(SOURCES[symbol])
        rows, drops = clean(raw)
        path = DATA / f"{symbol}_1h.csv"
        with path.open("w", newline="", encoding="utf-8") as stream:
            writer = csv.writer(stream)
            writer.writerow(["timestamp", "open", "high", "low", "close", "volume"])
            writer.writerows(rows)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        manifest["files"][symbol] = {
            "path": str(path.relative_to(HERE)), "sha256": digest, "rows": len(rows),
            "first_timestamp": rows[0][0], "last_timestamp": rows[-1][0],
            "fetched_rows": len(raw), "dropped": drops,
        }
        print(symbol, len(rows), "rows", drops, digest[:16])
    (HERE / "data_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")


if __name__ == "__main__":
    main()
