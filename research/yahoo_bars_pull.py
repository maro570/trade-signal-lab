"""Pull daily and hourly bars from Yahoo Finance's chart endpoint, as CSV.

The bars are stored in the layout the rest of the research scripts already read:
`bars_<INSTRUMENT>_<frame>.csv`, one row of `timestamp,open,high,low,close` per bar. This
script is a data fetch, not a test: it needs the network and is never run by CI. A run that
gets fewer bars than it asked for keeps what it got and says so, because a short series is
visible in the row count while a silently padded one is not.
"""
import json
import os
import sys
import time
import urllib.request

INSTRUMENTS = [
    "EURUSD", "GBPUSD", "USDJPY", "AUDUSD", "USDCAD", "USDCHF", "NZDUSD",
    "EURJPY", "GBPJPY", "EURCHF", "EURCAD", "AUDJPY", "CADJPY", "CHFJPY", "NZDJPY",
    "EURGBP", "EURAUD", "EURNZD", "GBPAUD", "GBPCAD", "GBPCHF", "GBPNZD",
    "AUDCAD", "AUDCHF", "AUDNZD", "CADCHF", "NZDCAD", "NZDCHF",
    "XAUUSD", "XAGUSD", "USOIL", "UKOIL", "BTCUSD", "ETHUSD",
]
# Yahoo has no spot metals under the broker's names. The front futures contract is the
# nearest free series and is labelled as a proxy wherever it is used: a futures price is not
# a spot price, and its level offset is not a return offset.
YAHOO_SYMBOL = {name: name + "=X" for name in INSTRUMENTS}
YAHOO_SYMBOL.update({"XAUUSD": "GC=F", "XAGUSD": "SI=F", "USOIL": "CL=F", "UKOIL": "BZ=F",
                     "BTCUSD": "BTC-USD", "ETHUSD": "ETH-USD"})
FRAMES = {"1d": ("1d", "10y"), "1d20": ("1d", "20y"), "1h": ("1h", "730d"),
          "15m": ("15m", "60d"), "5m": ("5m", "60d")}


def pull(symbol, interval, rng):
    url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
           f"?interval={interval}&range={rng}&includePrePost=false")
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    payload = json.loads(urllib.request.urlopen(request, timeout=60).read())
    result = payload["chart"]["result"][0]
    stamps = result["timestamp"]
    quote = result["indicators"]["quote"][0]
    rows = []
    for index, stamp in enumerate(stamps):
        values = [quote[key][index] for key in ("open", "high", "low", "close")]
        if any(value is None for value in values):
            continue
        rows.append((int(stamp), *(float(value) for value in values)))
    return rows


def main(argv):
    data_dir = argv[1] if len(argv) > 1 else "/tmp/tsl"
    frames = argv[2].split(",") if len(argv) > 2 else list(FRAMES)
    os.makedirs(data_dir, exist_ok=True)
    for name in INSTRUMENTS:
        for frame in frames:
            interval, rng = FRAMES[frame]
            try:
                rows = pull(YAHOO_SYMBOL[name], interval, rng)
            except Exception as exc:  # noqa: BLE001 - one instrument failing must not stop the rest
                print(f"{name} {frame}: FAILED {type(exc).__name__}: {exc}", flush=True)
                continue
            path = os.path.join(data_dir, f"bars_{name}_{frame}.csv")
            with open(path, "w", encoding="utf-8") as handle:
                for row in rows:
                    handle.write("%d,%.8f,%.8f,%.8f,%.8f\n" % row)
            print(f"{name} {frame}: {len(rows)} bars -> {path}", flush=True)
            time.sleep(0.4)


if __name__ == "__main__":
    main(sys.argv)
