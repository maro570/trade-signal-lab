"""A cluster of correlated instruments cannot carry more than one R at a time."""
import exposure_cap as ec


def _series(start, step):
    return [start + index * step for index in range(40)]


def test_correlation_of_a_series_with_itself_is_one():
    series = [1.0, 1.1, 1.05, 1.2, 1.15, 1.3, 1.28, 1.4, 1.35, 1.5,
              1.45, 1.6, 1.55, 1.7, 1.65, 1.8, 1.75, 1.9, 1.85, 2.0,
              1.95, 2.1, 2.05, 2.2, 2.15, 2.3, 2.25, 2.4, 2.35, 2.5]
    assert ec.correlation(series, series) == 1.0


def test_opposite_series_correlate_negatively():
    up = _series(1.0, 0.01)
    # A true mirror: every return is the negative of the other's.
    down = [1.0]
    for previous, current in zip(up, up[1:]):
        down.append(down[-1] * (2.0 - current / previous))
    assert ec.correlation(up, down) < -0.9


def test_too_short_a_series_has_no_correlation():
    assert ec.correlation([1.0, 1.1, 1.2], [1.0, 1.2, 1.1]) is None


def test_the_dollar_block_clusters_together():
    pairs = {("EURUSD", "GBPUSD"): 0.82, ("EURUSD", "XAUUSD"): 0.74,
             ("GBPUSD", "XAUUSD"): 0.71, ("EURUSD", "USDJPY"): -0.60}
    groups = ec.clusters(["EURUSD", "GBPUSD", "XAUUSD", "USDJPY"], pairs)
    assert ["EURUSD", "GBPUSD", "XAUUSD"] in groups
    assert ["USDJPY"] in groups


def test_a_pair_below_the_threshold_is_not_clustered():
    groups = ec.clusters(["EURUSD", "AUDUSD"], {("EURUSD", "AUDUSD"): 0.69})
    assert groups == [["AUDUSD"], ["EURUSD"]]


def test_one_open_position_in_the_cluster_uses_up_the_cap():
    groups = [["EURUSD", "GBPUSD", "XAUUSD"]]
    decision = ec.decide(symbol="GBPUSD", score=4.2, groups=groups,
                         open_positions=[{"symbol": "EURUSD"}])
    assert decision["allowed"] is False
    assert decision["rule"] == "correlated_cluster_cap"
    assert decision["open_risk_r"] == 1.0


def test_an_unrelated_symbol_is_still_allowed():
    groups = [["EURUSD", "GBPUSD"]]
    decision = ec.decide(symbol="USDJPY", score=4.2, groups=groups,
                         open_positions=[{"symbol": "EURUSD"}])
    assert decision["allowed"] is True
    assert decision["cluster"] == ["USDJPY"]


def test_of_two_candidates_in_one_cluster_the_higher_score_is_kept():
    groups = [["EURUSD", "GBPUSD"]]
    outcome = ec.keep_higher([{"symbol": "EURUSD", "score": 4.1},
                              {"symbol": "GBPUSD", "score": 5.3}], groups=groups)
    assert [row["symbol"] for row in outcome["kept"]] == ["GBPUSD"]
    assert outcome["blocked"][0]["rule"] == "correlated_cluster_cap"


def test_an_unknown_correlation_clusters_nothing_and_says_so():
    groups = ec.clusters(["EURUSD", "GBPUSD"], {("EURUSD", "GBPUSD"): None})
    assert groups == [["EURUSD"], ["GBPUSD"]]
    assert ec.decide(symbol="GBPUSD", score=4.0, groups=groups,
                     open_positions=[{"symbol": "EURUSD"}])["allowed"] is True
