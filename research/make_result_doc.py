"""Render the result markdown from the scored JSON. Chooses nothing."""
import json, sys

r = json.load(open(sys.argv[1]))
commit = sys.argv[2] if len(sys.argv) > 2 else "unknown"
branch = sys.argv[3] if len(sys.argv) > 3 else "unknown"

pi = r["per_instrument"]
pos = [k for k, v in pi.items() if v["net_r"] > 0]
net = r["mean_net_r"]
gross = r["mean_gross_r"]
cost = r["mean_cost_r"]
ci = r.get("ci95_net", [None, None])
gci = r.get("ci95_gross", [None, None])

checks = {
    "net_at_least_0.020": net >= 0.020,
    "ci_low_above_zero": (ci[0] is not None and ci[0] > 0),
    "two_instruments_positive": len(pos) >= 2,
}
passed = all(checks.values()) and r["sample_floor_met"]

if not r["sample_floor_met"]:
    verdict = ("UNDERPOWERED - the confirmation sample came in below the 1,500 floor, so no "
               "verdict is claimed")
elif passed:
    verdict = "PASS - forecast-strength selection cleared the frozen bar"
elif gross <= 0:
    verdict = ("FAIL - and it fails on gross R alone, before any cost is charged. The cost "
               "question never arises")
elif not checks["net_at_least_0.020"] or not checks["ci_low_above_zero"]:
    verdict = ("FAIL - net R is below the +0.020R bar with a confidence interval that includes "
               "zero")
else:
    verdict = "FAIL - one or more pass conditions were not met"

L = []
L.append("# Forecast-strength selection at 1h: result\n")
L.append(f"**Verdict: {verdict}**\n")
L.append(f"Spec: `research/FORECAST_STRENGTH_1H_PREREGISTRATION.md`, committed before any result "
         f"existed. Run code: `research/forecast_strength_1h_test.py`, `research/forecast_strength_cost.py`, "
         f"`research/forecast_strength_analysis.py`. Branch `{branch}`, commit `{commit}`.\n")

L.append("## The number\n")
L.append("| quantity | value |")
L.append("|---|---|")
L.append(f"| confirmation trades | {r['confirmation_trades']:,} |")
L.append(f"| mean **gross** R | {gross:+.4f} |")
L.append(f"| mean **all-in cost** R | {cost:.4f} |")
L.append(f"| mean **net** R | {net:+.4f} |")
if ci[0] is not None:
    L.append(f"| 95% CI on net R (clustered by instrument and week) | [{ci[0]:+.4f}, {ci[1]:+.4f}] |")
    L.append(f"| t on net R | {r['t_net']:+.2f} |")
if gci[0] is not None:
    L.append(f"| 95% CI on gross R | [{gci[0]:+.4f}, {gci[1]:+.4f}] |")
    L.append(f"| t on gross R | {r['t_gross']:+.2f} |")
L.append(f"| directional hit rate | {r['hit_pct']}% |")
L.append(f"| total cost charged across the sample | {r['total_cost_charged_r']:,.0f} R |")
L.append("")

L.append("## Pass bar, as frozen\n")
L.append("| condition | required | actual | met |")
L.append("|---|---|---|---|")
L.append(f"| net R | >= +0.020 | {net:+.4f} | {'yes' if checks['net_at_least_0.020'] else 'no'} |")
L.append(f"| 95% CI lower bound | > 0 | {ci[0]:+.4f} | {'yes' if checks['ci_low_above_zero'] else 'no'} |")
L.append(f"| instruments positive | >= 2 | {len(pos)} of {len(pi)} | {'yes' if checks['two_instruments_positive'] else 'no'} |")
L.append(f"| sample floor | >= 1,500 | {r['confirmation_trades']:,} | {'yes' if r['sample_floor_met'] else 'no'} |")
L.append("")

L.append("## Per instrument\n")
L.append("| instrument | trades | gross R | cost R | net R | net R, no slippage | hit % |")
L.append("|---|---|---|---|---|---|---|")
for k in sorted(pi):
    v = pi[k]
    L.append(f"| {k} | {v['n']:,} | {v['gross_r']:+.4f} | {v['cost_r']:.4f} | {v['net_r']:+.4f} | "
             f"{v['net_r_no_slip']:+.4f} | {v['hit_pct']} |")
L.append("")

L.append("## What the cost is made of\n")
L.append("| instrument | spread R | slippage R | swap R | total cost R | total charged (R) |")
L.append("|---|---|---|---|---|---|")
for k in sorted(pi):
    v = pi[k]
    L.append(f"| {k} | {v['spread_r']:.4f} | {v['slip_r']:.4f} | {v['swap_r']:.4f} | "
             f"{v['cost_r']:.4f} | {v['total_cost_charged_r']:,.1f} |")
L.append("")

if r.get("terciles"):
    L.append("## Strength terciles in the confirmation window (supporting, not a pass criterion)\n")
    L.append("| tercile | trades | mean net R |")
    L.append("|---|---|---|")
    for k in ("tercile_1_low", "tercile_2_mid", "tercile_3_high"):
        if k in r["terciles"]:
            t = r["terciles"][k]
            L.append(f"| {k.replace('_', ' ')} | {t['n']:,} | {t['mean_net_r']:+.4f} |")
    L.append("")

L.append("## Run facts\n")
L.append(f"- Forecasts scored: {r['rows_scored']:,} (1h bars, 512-bar context, 3-bar horizon, "
         f"non-overlapping, step 3)")
L.append(f"- Development period observations: {r['dev_observations']:,}; frozen threshold "
         f"(80th percentile of forecast strength): {r['frozen_threshold_p80']}")
L.append(f"- Confirmation observations: {r['confirmation_observations']:,}; trades taken above "
         f"the threshold: {r['confirmation_trades']:,}")
L.append("")
open(sys.argv[4] if len(sys.argv) > 4 else "research/forecast_strength_1h_result.md", "w").write("\n".join(L))
print("\n".join(L[:14]))
