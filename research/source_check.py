"""Separate a constant level offset from genuine disagreement between two sources."""
import statistics, sys, collections

def load(path):
    rows = []
    for line in open(path):
        p = line.strip().split(",")
        if len(p) != 5: continue
        try: rows.append((int(p[0]), float(p[1]), float(p[2]), float(p[3]), float(p[4])))
        except ValueError: continue
    return {r[0]: r for r in sorted(rows)}

broker = load(sys.argv[1]); other = load(sys.argv[2])
common = sorted(set(broker) & set(other))
keys = sorted(broker)
atr_vals = []
for i in range(1, len(keys)):
    h, l, pc = broker[keys[i]][2], broker[keys[i]][3], broker[keys[i-1]][4]
    atr_vals.append(max(h - l, abs(h - pc), abs(l - pc)))
atr = sum(atr_vals[-14:]) / 14
diffs = [broker[k][4] - other[k][4] for k in common]
print(f"matched {len(common)} bars, ATR {atr:.6f}")
print(f"signed difference: mean {statistics.mean(diffs):+.6f} ({statistics.mean(diffs)/atr:+.3f} ATR), sd {statistics.pstdev(diffs):.6f} ({statistics.pstdev(diffs)/atr:.3f} ATR)")
by_day = collections.defaultdict(list)
for k, d in zip(common, diffs):
    by_day[k // 86400].append(d)
resid = []
for k, d in zip(common, diffs):
    resid.append(d - statistics.median(by_day[k // 86400]))
print(f"after removing each day's median offset: sd {statistics.pstdev(resid):.6f} ({statistics.pstdev(resid)/atr:.3f} ATR), p95 {sorted(map(abs,resid))[int(0.95*len(resid))]/atr:.3f} ATR")
rb = []; ro = []
for i in range(1, len(common)):
    if common[i] - common[i-1] != 3600:
        continue
    rb.append(broker[common[i]][4] - broker[common[i-1]][4])
    ro.append(other[common[i]][4] - other[common[i-1]][4])
rd = [abs(x - y) for x, y in zip(rb, ro)]
print(f"1-bar change disagreement: mean {statistics.mean(rd)/atr:.3f} ATR, p95 {sorted(rd)[int(0.95*len(rd))]/atr:.3f} ATR, over {len(rd)} consecutive hours")
