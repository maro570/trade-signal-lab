"""Conservative, research-only signal quality gate. Never upgrades a signal."""
from __future__ import annotations


def evaluate_signal_intelligence(analysis, regime_info: dict, min_samples: int = 30) -> dict:
    """Apply conservative context gates to an existing deterministic analysis.

    The score is a rule-confluence score, not a probability or expected return.
    This layer can only preserve a candidate or downgrade it to WAIT.
    """
    if not 1 <= int(min_samples) <= 10000:
        raise ValueError("min_samples must be between 1 and 10000")
    direction = str(getattr(analysis, "direction", "WAIT"))
    quality = str(getattr(analysis, "quality", "rejected"))
    regime = str(regime_info.get("regime", "unstable"))
    score = int(getattr(analysis, "score", 0) or 0)
    reasons: list[str] = []
    blocked = False

    if direction not in {"BUY", "SELL", "CALL", "PUT"}:
        blocked = True
        reasons.append("لا توجد إشارة اتجاهية صادرة عن المحرك الأساسي")
    if quality != "accepted":
        blocked = True
        reasons.append("جودة الإشارة الأساسية ليست مقبولة")
    if regime in {"high_volatility", "unstable"}:
        blocked = True
        reasons.append("حالة السوق شديدة التقلب أو غير مستقرة")
    if regime == "range" and score < 60:
        blocked = True
        reasons.append("السوق عرضي والدرجة أقل من الحد المحافظ 60")
    if regime not in {"trend", "range"}:
        blocked = True
        reasons.append("تصنيف حالة السوق غير معروف أو غير مدعوم")

    final_direction = "WAIT" if blocked else direction
    return {
        "candidate_direction": direction,
        "direction": final_direction,
        "decision": "WAIT" if blocked else "RESEARCH_SIGNAL",
        "quality": "rejected" if blocked else "accepted",
        "confluence_score": max(0, min(score, 100)),
        "score_interpretation": "rule_confluence_not_probability",
        "market_regime": regime,
        "regime_metrics": {k: regime_info.get(k) for k in ("atr_14", "atr_relative", "bollinger_width_20", "ema20_50_distance_atr")},
        "gate_reasons": reasons,
        "can_upgrade_base_signal": False,
        "execution": "research_only_no_orders_sent",
        "warning": "هذه بوابة بحثية محافظة وليست احتمال ربح أو ضمانًا. لا تنفذ صفقات.",
    }
