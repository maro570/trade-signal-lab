# Engine A vs engine B (vectorbt) - staged comparison

Verdict: **AGREE**

| instrument | bars OOS | trades A | trades B | only A | only B | signal mismatches | mean net A (bps) | mean net B (bps) | delta mean | delta 95% CI |
|---|---|---|---|---|---|---|---|---|---|---|
| EURUSD | 800 | 982 | 982 | 0 | 0 | 0 | -0.54542586 | -0.54542586 | -0.0 | - |
| GBPUSD | 800 | 979 | 979 | 0 | 0 | 0 | -1.27880705 | -1.27880705 | 0.0 | - |
| USDJPY | 800 | 806 | 806 | 0 | 0 | 0 | -1.28148073 | -1.28148073 | 0.0 | - |
| XAUUSD | 800 | 953 | 953 | 0 | 0 | 0 | -2.3480499 | -2.3480499 | 0.0 | - |
| BTCUSD | 800 | 827 | 827 | 0 | 0 | 0 | -12.39724056 | -12.39724056 | 0.0 | - |
| ETHUSD | 800 | 820 | 820 | 0 | 0 | 0 | -15.75365913 | -15.75365913 | -0.0 | - |
| **pooled** | - | 5367 | 5367 | - | - | 0 | -5.25966904 | -5.25966904 | -0.0 | [-0.0, 0.0] |

Stages: {"1_inputs": {"data_hashes_identical": true}, "2_signals": {"comparisons": 28800, "mismatches": 0}, "3_execution": {"trade_key_mismatches": 0, "direction_mismatches": 0, "price_violations": 0, "max_relative_price_difference": 2.0818902618394233e-16}, "4_gross": {"violations": 0, "max_abs_difference_bps": 4.440892098500626e-12}, "5_cost": {"fixed_cost_rule_violations": 0, "max_abs_difference_bps_fixed_cost": 4.440892098500626e-12, "max_abs_difference_bps_vectorbt_fees": 0.3777670636455923, "vectorbt_fee_minus_fixed_bps_mean": 1.2e-05, "vectorbt_fee_minus_fixed_bps_max_abs": 0.377767}}
