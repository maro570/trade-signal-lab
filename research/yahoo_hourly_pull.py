"""Pull hourly bars from Yahoo Finance's chart endpoint and store them as CSV."""
import json, sys, urllib.request, datetime

def pull(symbol, interval="1h", rng="730d"):
    url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
           f"?interval={interval}&range={rng}&includePrePost=false")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    data = json.loads(urllib.request.urlopen(req, timeout=40).read())
    result = data["chart"]["result"][0]
    stamps = result["timestamp"]
    quote = result["indicators"]["quote"][0]
    rows = []
    for i, ts in enumerate(stamps):
        o, h, l, c = quote["open"][i], quote["high"][i], quote["low"][i], quote["close"][i]
        if None in (o, h, l, c):
            continue
        rows.append((int(ts), float(o), float(h), float(l), float(c)))
    return rows

if __name__ == "__main__":
    symbol, out = sys.argv[1], sys.argv[2]
    rows = pull(symbol)
    with open(out, "w") as fh:
        for r in rows:
            fh.write("%d,%.6f,%.6f,%.6f,%.6f\n" % r)
    first = datetime.datetime.fromtimestamp(rows[0][0], datetime.timezone.utc).isoformat()
    last = datetime.datetime.fromtimestamp(rows[-1][0], datetime.timezone.utc).isoformat()
    print(symbol, len(rows), "bars", first, "->", last)
