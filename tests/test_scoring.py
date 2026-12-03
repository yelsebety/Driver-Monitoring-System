"""Driving score, confidence interval and rank (backend/app/scoring.py).
No database needed."""

import math
import statistics

import pytest

from backend.app.scoring import (
    MIN_EVENTS,
    WEIGHTS,
    rank_drivers,
    session_score,
    summarize,
    t_975,
)


def test_a_session_with_only_normal_driving_scores_100():
    assert session_score({"Normal": 120}) == 100.0


@pytest.mark.parametrize("counts, expected", [
    ({"Normal": 90, "Drowsy": 10}, 70.0),          # 10% drowsy x 3
    ({"Normal": 80, "Using Phone": 20}, 60.0),     # 20% phone x 2
    ({"Normal": 80, "Distracted": 20}, 70.0),      # 20% distracted x 1.5
    ({"Normal": 90, "Eating": 5, "Drinking": 5}, 90.0),
    ({"Normal": 60, "Drowsy": 40}, 0.0),           # penalty above 100% -> 0, never negative
])
def test_score_follows_the_weights(counts, expected):
    assert session_score(counts) == pytest.approx(expected)


def test_drowsy_is_worse_than_the_same_amount_of_eating():
    assert session_score({"Normal": 90, "Drowsy": 10}) < session_score({"Normal": 90, "Eating": 10})


def test_short_or_running_sessions_get_no_score():
    assert session_score({"Normal": MIN_EVENTS - 1}) is None
    assert session_score({"Normal": MIN_EVENTS}) == 100.0
    assert session_score({"Normal": 100}, status="running") is None


def test_weights_are_the_documented_ones():
    assert WEIGHTS == {"Drowsy": 3.0, "Using Phone": 2.0, "Distracted": 1.5,
                       "Eating": 1.0, "Drinking": 1.0}


def test_t_values_match_the_t_table():
    assert t_975(1) == pytest.approx(12.706)
    assert t_975(4) == pytest.approx(2.776)
    assert t_975(30) == pytest.approx(2.042)
    assert t_975(35) == pytest.approx(2.042)        # not in the table: the next smaller df
    assert t_975(1000) == pytest.approx(1.960)


def test_summary_mean_and_95_percent_interval():
    scores = [70.0, 80.0, 90.0]
    s = summarize(scores)
    half = 4.303 * statistics.stdev(scores) / math.sqrt(3)
    assert s["scored_sessions"] == 3
    assert s["mean"] == pytest.approx(80.0)
    assert s["sd"] == pytest.approx(10.0)
    assert s["ci_low"] == pytest.approx(80 - half, abs=0.001)
    assert s["ci_high"] == pytest.approx(min(100, 80 + half), abs=0.001)


def test_interval_stays_between_0_and_100():
    s = summarize([100.0, 60.0])
    assert s["ci_low"] >= 0 and s["ci_high"] <= 100


def test_one_or_no_session_has_no_interval():
    assert summarize([88.0])["ci_low"] is None
    assert summarize([])["mean"] is None


def test_rank_needs_three_sessions_and_best_mean_is_first():
    ranks = rank_drivers({
        "careful": [95, 92, 97],
        "average": [80, 82, 78, 81],
        "risky": [40, 55, 50],
        "new": [99, 99],                       # only 2 sessions: not ranked
    })
    assert ranks == {"careful": 1, "average": 2, "risky": 3}


def test_equal_means_share_a_rank():
    ranks = rank_drivers({"a": [90, 90, 90], "b": [80, 80, 80], "c": [80, 80, 80], "d": [70, 70, 70]})
    assert ranks == {"a": 1, "b": 2, "c": 2, "d": 4}