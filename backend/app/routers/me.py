"""A driver's own data ("My dashboard").

    GET /me/driver                         my driver profile
    GET /me/statistics                     my totals and my sessions
    GET /me/sessions/{session_id}/events   the events of ONE of my sessions
    GET /me/rank                           my score and my place among the drivers
                                           (no other driver's name or score)

Only driver logins can use these. The driver is taken from the login token,
never from the request, so a driver can never ask for another driver's data:
a session that is not theirs answers 404, as if it did not exist.
"""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from backend.app.database import get_db
from backend.app.models import Driver, MonitoringSession, User
from backend.app.routers.auth import require_driver
from backend.app.routers.sessions import build_driver_statistics, query_session_events
from backend.app.scoring import all_driver_scores, rank_drivers, summarize
from backend.app.routers.scores import score_rules
from backend.app.schemas import DriverRead, DriverStatistics, EventRead, MyRank

router = APIRouter(prefix="/me", tags=["My data (driver login)"])


def _my_driver(db: Session, user: User) -> Driver:
    driver = db.get(Driver, user.driver_id)
    if driver is None:                       # cannot happen: the database forbids it
        raise HTTPException(status_code=404, detail="Driver profile not found")
    return driver


@router.get("/driver", response_model=DriverRead)
def my_driver(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_driver),
):
    """The logged-in driver's own profile."""
    return _my_driver(db, current_user)


@router.get("/statistics", response_model=DriverStatistics)
def my_statistics(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_driver),
):
    """The logged-in driver's totals and sessions (same shape as /drivers/{id}/statistics)."""
    return build_driver_statistics(db, _my_driver(db, current_user))


@router.get("/sessions/{session_id}/events", response_model=list[EventRead])
def my_session_events(
    session_id: uuid.UUID,
    limit: int = Query(1000, ge=1, le=10000),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_driver),
):
    """The events of one of the driver's OWN sessions, in time order."""
    session = db.get(MonitoringSession, session_id)
    if session is None or session.driver_id != current_user.driver_id:
        raise HTTPException(status_code=404, detail="Session not found")
    return query_session_events(db, session_id, limit, offset)


@router.get("/rank", response_model=MyRank)
def my_rank(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_driver),
):
    """My score and my rank ("#2 of 3 drivers"). Other drivers stay anonymous:
    only how many drivers are ranked is returned."""
    scores = all_driver_scores(db)
    ranks = rank_drivers(scores)
    mine = scores.get(current_user.driver_id, [])
    return MyRank(
        **summarize(mine),
        rank=ranks.get(current_user.driver_id),
        ranked_drivers=len(ranks),
        rules=score_rules(),
    )