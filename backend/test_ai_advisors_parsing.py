"""A free-tier model wraps its JSON in prose; that is not a provider failure."""
import pytest

import ai_advisors


def test_a_review_wrapped_in_prose_is_still_read():
    review = ai_advisors._validate_review(
        'Here is my review: {"bias": "bearish", "risk_level": "high", '
        '"red_flags": ["thin liquidity"], "missing_data": [], "summary": "weak"} Hope it helps.')
    assert review["bias"] == "bearish"
    assert review["red_flags"] == ["thin liquidity"]


def test_a_fenced_review_is_still_read():
    review = ai_advisors._validate_review(
        '```json\n{"bias": "bullish", "risk_level": "low", "red_flags": [], '
        '"missing_data": [], "summary": "clean"}\n```')
    assert review["risk_level"] == "low"


def test_enum_values_are_normalised_rather_than_rejected():
    review = ai_advisors._validate_review(
        '{"bias": "BULLISH", "risk_level": "Medium", "red_flags": [], "missing_data": [], "summary": "s"}')
    assert review["bias"] == "bullish" and review["risk_level"] == "medium"


def test_an_answer_with_no_json_still_fails():
    with pytest.raises(ValueError):
        ai_advisors._validate_review("I think the market looks fine to me.")
