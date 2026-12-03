"""Driving scores of all drivers (Admin and Observer).

    GET /leaderboard   every active driver's score (mean of their session scores,
                       95% CI) and rank, plus each driver's session scores for the
                       comparison statistics in the dashboard.

How a score is computed: backend/app/scoring.py
"""

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.database import get_db
from backend.app.models import Driver
from backend.app.routers.auth import require_authenticated_user
from backend.app.scoring import (
    MIN_EVENTS,
    MIN_SESSIONS_FOR_RANK,
    WEIGHTS,
    all_driver_scores,
    rank_drivers,
    summarize,
)
from backend.app.schemas import Leaderboard, LeaderboardRow, ScoreRules

router = APIRouter(tags=["Scores"])


def score_rules() -> ScoreRules:
    return ScoreRules(weights=WEIGHTS, min_events=MIN_EVENTS,
                      min_sessions_for_rank=MIN_SESSIONS_FOR_RANK)


@router.get("/leaderboard", response_model=Leaderboard)
def leaderboard(
    db: Session = Depends(get_db),
    current_user=Depends(require_authenticated_user),
):
    """Active drivers, best score first. Drivers with too few scored sessions
    are listed after the ranked ones, without a rank."""
    scores = all_driver_scores(db)
    ranks = rank_drivers(scores)
    names = dict(db.execute(
        select(Driver.driver_id, Driver.full_name).where(Driver.is_active.is_(True))
    ).all())

    rows = [
        LeaderboardRow(**summarize(s), rank=ranks.get(d), driver_id=d,
                       full_name=names.get(d, "?"), session_scores=s)
        for d, s in scores.items()
    ]
    rows.sort(key=lambda r: (r.rank is None, r.rank or 0,
                             -(r.mean if r.mean is not None else -1), r.full_name.lower()))
    return Leaderboard(rules=score_rules(), ranked_drivers=len(ranks), drivers=rows)