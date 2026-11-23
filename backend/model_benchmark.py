"""Rolling-origin, leakage-aware price-forecast benchmark (research only).

Foundation models run only after an explicit caller opt-in. No packages or
checkpoints are installed/downloaded by this module itself.
"""
from __future__ import annotations
import math
from typing import Any, Callable

TIMEFRAMES = {"1m", "5m", "15m", "1h"}

def _predicted_close(report: dict[str, Any]) -> float:
    rows = report.get("forecast") or []
    if not rows:
        raise ValueError("Model returned an empty forecast")
    row = rows[-1]
    value = row.get("median", row.get("forecast_close"))
    value = float(value)
    if not math.isfinite(value) or value <= 0:
        raise ValueError("Model returned an invalid forecast price")
    return value

def _metrics(rows: list[dict[str, float]]) -> dict[str, Any]:
    if not rows:
        return {"samples": 0, "mae": None, "smape_pct": None, "directional_accuracy_pct": None}
    errors=[]; smapes=[]; directions=[]
    for item in rows:
        actual=item["actual"]; predicted=item["predicted"]; origin=item["origin"]
        errors.append(abs(predicted-actual))
        denom=abs(actual)+abs(predicted)
        smapes.append(0.0 if denom == 0 else 200.0*abs(predicted-actual)/denom)
        directions.append((predicted-origin == 0 and actual-origin == 0) or ((predicted-origin) * (actual-origin) > 0))
    return {"samples":len(rows), "mae":round(sum(errors)/len(errors),10),
            "smape_pct":round(sum(smapes)/len(smapes),6),
            "directional_accuracy_pct":round(100*sum(directions)/len(directions),4)}

def run_rolling_origin_benchmark(candles, timeframe: str, horizon: int=1, windows: int=5,
                                 enable_foundation_models: bool=False,
                                 runners: dict[str, Callable] | None=None) -> dict[str, Any]:
    if timeframe not in TIMEFRAMES: raise ValueError("Unsupported timeframe")
    if not 1 <= horizon <= 12: raise ValueError("horizon must be between 1 and 12")
    if not 1 <= windows <= 20: raise ValueError("windows must be between 1 and 20")
    candles=list(candles)
    min_context=64
    if len(candles) < min_context + horizon: raise ValueError(f"At least {min_context+horizon} candles are required")
    if any(candles[i+1].timestamp <= candles[i].timestamp for i in range(len(candles)-1) if candles[i].timestamp is not None and candles[i+1].timestamp is not None):
        raise ValueError("Candle timestamps must be strictly increasing")
    if runners is None:
        from holt_forecast import run_holt_forecast
        runners={"damped_holt":run_holt_forecast}
        if enable_foundation_models:
            from chronos2_research import run_chronos2_forecast
            from ttm_research import run_ttm_forecast
            runners.update({"chronos2":run_chronos2_forecast,"granite_ttm":run_ttm_forecast})
    elif enable_foundation_models:
        # Injected runners are useful for offline tests; callers control which are supplied.
        pass
    names=list(runners)
    results={name:[] for name in names}; unavailable={name:None for name in names}
    regime_samples: dict[str, dict[str, list[dict[str, float]]]] = {name: {} for name in names}
    # Walk backwards from the end, then evaluate chronologically. Each model sees
    # only candles before its target; future candles are used solely as ground truth.
    origins=[len(candles)-horizon-1-i*horizon for i in range(windows)]
    origins=sorted(i for i in origins if i >= 63)
    if not origins: raise ValueError("Not enough history for the requested rolling windows")
    for origin_idx in origins:
        context=candles[:origin_idx+1]
        actual=float(candles[origin_idx+horizon].close)
        origin=float(candles[origin_idx].close)
        # Classify using context only: the target candle is never visible to the
        # regime classifier, preserving the rolling-origin information boundary.
        try:
            from advanced import classify_regime
            regime_info = classify_regime(context)
            regime = regime_info.get("regime", "unstable")
        except Exception:
            regime_info = {"regime": "unstable", "reason": "classifier_unavailable"}
            regime = "unstable"
        for name,runner in runners.items():
            if unavailable[name]: continue
            minimum_context = 512 if name in {"granite_ttm", "ttm"} else 64 if name in {"chronos2", "amazon_chronos2"} else 20
            if len(context) < minimum_context:
                continue
            try:
                report=runner(context, timeframe, horizon)
                predicted=_predicted_close(report)
                sample={"origin":origin,"predicted":predicted,"actual":actual}
                results[name].append(sample)
                regime_samples[name].setdefault(regime, []).append(sample)
            except Exception as exc:
                unavailable[name]=f"{type(exc).__name__}: {str(exc)[:240]}"
    summary={name:{"availability":"available" if rows else "not_available",**_metrics(rows),
                   "reason":(unavailable[name] or ("Insufficient context candles for this model in the selected windows" if not rows else None)) if not rows else None} for name,rows in results.items()}
    ranked=sorted(((name, data["mae"]) for name,data in summary.items() if data["mae"] is not None), key=lambda x:x[1])
    by_regime={}
    for regime in sorted({r for model_rows in regime_samples.values() for r in model_rows}):
        model_metrics={name:_metrics(rows.get(regime, [])) for name,rows in regime_samples.items()}
        by_regime[regime]={"models":model_metrics,
            "ranking_by_mae":[{"model":name,"mae":metrics["mae"]}
                for name,metrics in sorted(model_metrics.items(), key=lambda item: (item[1]["mae"] is None, item[1]["mae"] or float("inf")))
                if metrics["mae"] is not None]}
    return {"timeframe":timeframe,"horizon_candles":horizon,"requested_windows":windows,
            "evaluated_windows":len(origins),"models":summary,
            "ranking_by_mae": [{"model":name,"mae":mae} for name,mae in ranked],
            "performance_by_market_regime": by_regime,
            "evaluation_method":"rolling_origin_no_future_leakage",
            "ground_truth":"subsequent observed close at the requested horizon",
            "foundation_models_enabled":bool(enable_foundation_models),
            "execution":"paper_only",
            "regime_method":"existing_context_only_60_candle_classifier",
            "warning":"Regime buckets with few samples are descriptive only; compare sample counts before drawing conclusions. Historical evaluation is not a guarantee of future performance. Foundation-model inference may download checkpoints on explicit invocation depending on their libraries and local cache; verify licenses and resource limits first. No trades are executed."}
