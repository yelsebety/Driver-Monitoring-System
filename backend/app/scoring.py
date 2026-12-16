"""Driving score: one number from 0 to 100 per session, and per driver.

SESSION SCORE
    Each risky behavior has a weight (how dangerous it is):
        Drowsy 3, Using Phone 2, Distracted 1.5, Eating 1, Drinking 1, Normal 0
    share_b  = events of behavior b / all events of the session
    penalty  = sum over b of (weight_b x share_b)
    score    = 100 x (1 - penalty), never below 0

    Examples: all Normal -> 100. 10% of the time drowsy -> 70.
              20% on the phone -> 60.  1/3 of the time drowsy -> 0.

    Events are logged about once per second, so a share of events is about a
    share of time. A session needs at least MIN_EVENTS events (about 30 s of
    driving) to get a score, and a session that is still running gets none.

    A session a driver started from "My dashboard" counts only once the camera
    VERIFIED the face (or an admin reviewed it): sessions where the face was
    another driver, nobody known, or never checked get no score.

DRIVER SCORE
    The mean of the driver's session scores, with a 95% confidence interval
    (t distribution): mean +/- t(0.975, n-1) x sd / sqrt(n).
    A driver is RANKED only with at least MIN_SESSIONS_FOR_RANK scored sessions;
    with fewer, the mean says too little to compare drivers fairly.
"""

import math
import statistics
import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.models import BehaviorEvent, Driver, MonitoringSession

WEIGHTS = {
    "Drowsy": 3.0,
    "Using Phone": 2.0,
    "Distracted": 1.5,
    "Eating": 1.0,
    "Drinking": 1.0,
}
MIN_EVENTS = 30
MIN_SESSIONS_FOR_RANK = 3

# t(0.975, df) for the 95% confidence interval (scipy is not a dependency)
_T975 = {
    1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447, 7: 2.365, 8: 2.306,
    9: 2.262, 10: 2.228, 11: 2.201, 12: 2.179, 13: 2.160, 14: 2.145, 15: 2.131,
    16: 2.120, 17: 2.110, 18: 2.101, 19: 2.093, 20: 2.086, 21: 2.080, 22: 2.074,
    23: 2.069, 24: 2.064, 25: 2.060, 26: 2.056, 27: 2.052, 28: 2.048, 29: 2.045,
    30: 2.042, 40: 2.021, 60: 2.000, 120: 1.980,
}


def t_975(df: int) -> float:
    """The t value for a 95% interval; for a df not in the table, the next smaller df
    (slightly wider, so the interval is never too narrow)."""
    if df in _T975:
        return _T975[df]
    if df > 120:
        return 1.960
    return _T975[max(k for k in _T975 if k <= df)]


SCORED_VERIFICATION = (None, "verified", "reviewed")


def session_score(counts: dict[str, int], status: str = "completed",
                  verification_status: str | None = None) -> float | None:
    """0-100 for one session, or None (still running, too short to judge, or
    the driver was not verified)."""
    total = sum(counts.values())
    if status == "running" or total < MIN_EVENTS or verification_status not in SCORED_VERIFICATION:
        return None
    penalty = sum(w * counts.get(b, 0) for b, w in WEIGHTS.items()) / total
    return round(max(0.0, 100.0 * (1.0 - penalty)), 1)


def score_trend(scores: list[float]) -> float | None:
    """Is the driver getting better? The mean of their last (up to 3) session scores
    minus the mean of the (up to 3) sessions before them. Needs 4 scored sessions.
    scores: oldest first. +8 = 8 points better lately, -12 = 12 points worse."""
    n = len(scores)
    if n < 4:
        return None
    k = min(3, n // 2)
    return round(statistics.fmean(scores[-k:]) - statistics.fmean(scores[-2 * k:-k]), 1)


def summarize(scores: list[float]) -> dict:
    """Mean, standard deviation, 95% CI and trend of some session scores (oldest first)."""
    n = len(scores)
    out = {"scored_sessions": n, "mean": None, "sd": None, "ci_low": None, "ci_high": None,
           "trend": score_trend(scores)}
    if n == 0:
        return out
    mean = statistics.fmean(scores)
    out["mean"] = round(mean, 3)
    if n >= 2:
        sd = statistics.stdev(scores)
        half = t_975(n - 1) * sd / math.sqrt(n)
        out["sd"] = round(sd, 3)
        out["ci_low"] = round(max(0.0, mean - half), 3)
        out["ci_high"] = round(min(100.0, mean + half), 3)
    return out


def all_driver_scores(db: Session) -> dict[uuid.UUID, list[float]]:
    """Every ACTIVE driver -> their session scores (oldest first). One query for all events."""
    rows = db.execute(
        select(
            MonitoringSession.driver_id,
            MonitoringSession.session_id,
            MonitoringSession.status,
            MonitoringSession.started_at,
            MonitoringSession.verification_status,
            BehaviorEvent.behavior,
            func.count(),
        )
        .join(BehaviorEvent, BehaviorEvent.session_id == MonitoringSession.session_id)
        .join(Driver, Driver.driver_id == MonitoringSession.driver_id)
        .where(Driver.is_active.is_(True))
        .group_by(
            MonitoringSession.driver_id,
            MonitoringSession.session_id,
            MonitoringSession.status,
            MonitoringSession.started_at,
            MonitoringSession.verification_status,
            BehaviorEvent.behavior,
        )
    ).all()

    sessions: dict[uuid.UUID, dict] = {}
    for driver_id, session_id, status, started_at, verification, behavior, n in rows:
        s = sessions.setdefault(session_id, {"driver_id": driver_id, "status": status,
                                             "started_at": started_at,
                                             "verification": verification, "counts": {}})
        s["counts"][behavior] = n

    scores: dict[uuid.UUID, list[float]] = {
        d: [] for d in db.execute(select(Driver.driver_id).where(Driver.is_active.is_(True))).scalars()
    }
    for s in sorted(sessions.values(), key=lambda s: s["started_at"]):
        score = session_score(s["counts"], s["status"], s["verification"])
        if score is not None:
            scores.setdefault(s["driver_id"], []).append(score)
    return scores


def rank_drivers(scores: dict[uuid.UUID, list[float]]) -> dict[uuid.UUID, int]:
    """Rank 1 = highest mean score, only drivers with enough scored sessions.
    Equal means share a rank (1, 2, 2, 4)."""
    means = {d: statistics.fmean(s) for d, s in scores.items() if len(s) >= MIN_SESSIONS_FOR_RANK}
    ordered = sorted(means.items(), key=lambda kv: -kv[1])
    ranks: dict[uuid.UUID, int] = {}
    for i, (d, m) in enumerate(ordered):
        if i > 0 and round(m, 1) == round(ordered[i - 1][1], 1):
            ranks[d] = ranks[ordered[i - 1][0]]
        else:
            ranks[d] = i + 1
    return ranks