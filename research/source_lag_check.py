"""Is the second source's hourly bar aligned with the broker's, or off by an hour?"""
import sys

def load(path):
    rows = []
    for line in open(path):
        p = line.strip().split(",")
        if len(p) != 5: continue
        try: rows.append((int(p[0]), float(p[4])))
        except ValueError: continue
    return dict(sorted(rows))

def corr(a, b):
    n = len(a)
    ma, mb = sum(a)/n, sum(b)/n
    cov = sum((x-ma)*(y-mb) for x, y in zip(a, b))
    sa = sum((x-ma)**2 for x in a) ** 0.5
    sb = sum((y-mb)**2 for y in b) ** 0.5
    return cov/(sa*sb) if sa and sb else 0.0

broker = load(sys.argv[1]); other = load(sys.argv[2])
common = sorted(set(broker) & set(other))
# consecutive-hour series on both sides, then compare at lags
base = [k for i, k in enumerate(common[1:], 1) if k - common[i-1] == 3600]
for lag in (-2, -1, 0, 1, 2):
    a, b = [], []
    for k in base:
        k2 = k + lag * 3600
        if k - 3600 in broker and k in broker and k2 - 3600 in other and k2 in other:
            a.append(broker[k] - broker[k - 3600])
            b.append(other[k2] - other[k2 - 3600])
    print(f"lag {lag:+d}h: correlation {corr(a, b):.4f} over {len(a)} hours")
