"""Session and behavior-event endpoints.

Used by the CAMERA PROGRAM:
    POST  /sessions/start
    PATCH /sessions/{session_id}/identity
    POST  /sessions/{session_id}/events
    POST  /sessions/{session_id}/stop

These endpoints require the camera service API key.

Used by the DASHBOARD:
    GET /sessions/{session_id}
    GET /sessions/{session_id}/events
    GET /drivers/{driver_id}/sessions
    GET /drivers/{driver_id}/statistics

These endpoints require an authenticated Admin or Observer.
A driver sees their own sessions through the /me endpoints (routers/me.py).
"""

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, insert, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.database import get_db
from backend.app.models import BehaviorEvent, Driver, MonitoringSession, session_code_seq
from backend.app.scoring import session_score, summarize
from backend.app.schemas import (
    DriverStatistics,
    EventBatch,
    EventBatchResult,
    EventRead,
    ManualIdentityAssign,
    SessionDetail,
    SessionRead,
    SessionStart,
    SessionStop,
    SessionSummary,
)
from backend.app.routers.auth import (
    require_authenticated_user,
    require_admin,
    require_camera_service,
)

router = APIRouter(tags=["Sessions"])

# A session stopped for one of these reasons did not end normally
INTERRUPTED_REASONS = {"camera_failure", "system_interruption"}


def _get_session_or_404(
    db: Session,
    session_id: uuid.UUID
) -> MonitoringSession:
    session = db.get(MonitoringSession, session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")
    return session


def _next_session_code(db: Session) -> str:
    """The next code from the database counter: S36, S37, ... (never repeats).
    Codes already taken (e.g. by the CSV import) are skipped."""
    while True:
        number = db.execute(select(session_code_seq.next_value())).scalar_one()
        code = f"S{number:02d}"
        taken = db.execute(
            select(MonitoringSession.session_id)
            .where(MonitoringSession.session_code == code)
        ).first()
        if not taken:
            return code


# ---------------------------------------------------------------------------
# CAMERA PROGRAM - CAMERA API KEY REQUIRED
# ---------------------------------------------------------------------------

@router.post(
    "/sessions/start",
    response_model=SessionRead,
    status_code=status.HTTP_201_CREATED,
)
def start_session(
    data: SessionStart,
    db: Session = Depends(get_db),
    camera_service=Depends(require_camera_service),
):
    """Starts a session.

    - identity_status 'recognized' or 'manual': driver_id is required, and the
      driver must exist and be active.
    - identity_status 'unknown': driver_id must be empty, so an unknown person
      never ends up in a registered driver's history.
    """

    if data.identity_status == "unknown":
        if data.driver_id is not None:
            raise HTTPException(
                status_code=422,
                detail="An 'unknown' session cannot have a driver_id"
            )
    else:
        if data.driver_id is None:
            raise HTTPException(
                status_code=422,
                detail=f"driver_id is required when identity_status "
                       f"is '{data.identity_status}'"
            )

        driver = db.get(Driver, data.driver_id)

        if driver is None:
            raise HTTPException(status_code=404, detail="Driver not found")

        if not driver.is_active:
            raise HTTPException(
                status_code=409,
                detail="Driver is deactivated"
            )

    if data.session_code is not None:
        taken = db.execute(
            select(MonitoringSession.session_id)
            .where(
                MonitoringSession.session_code == data.session_code
            )
        ).first()

        if taken:
            raise HTTPException(
                status_code=409,
                detail=f"Session code {data.session_code} already exists"
            )

    # Two programs could pick the same next code at the same moment:
    # retry if so.
    for _ in range(3):
        session = MonitoringSession(
            session_code=data.session_code or _next_session_code(db),
            driver_id=data.driver_id,
            identity_status=data.identity_status,
            recognition_score=data.recognition_score,
            status="running",
            # a driver pressed Start: the camera still checks the face
            verification_status="pending" if data.identity_status == "login" else None,
        )

        if data.started_at is not None:
            session.started_at = data.started_at

        db.add(session)

        try:
            db.commit()

        except IntegrityError:
            db.rollback()

            if data.session_code is not None:
                raise HTTPException(
                    status_code=409,
                    detail=f"Session code {data.session_code} already exists"
                )

            continue

        db.refresh(session)
        return session

    raise HTTPException(
        status_code=409,
        detail="Could not create a unique session code, please try again"
    )


@router.patch(
    "/sessions/{session_id}/identity",
    response_model=SessionRead,
)
def update_session_identity(
    session_id: uuid.UUID,
    driver_id: uuid.UUID,
    recognition_score: float,
    db: Session = Depends(get_db),
    camera_service=Depends(require_camera_service),
):
    """Assign a recognized driver to an existing running session."""

    session = _get_session_or_404(db, session_id)

    if session.status != "running":
        raise HTTPException(
            status_code=409,
            detail="Identity can only be updated for a running session",
        )

    # Never overwrite a manually assigned driver.
    if session.identity_status == "manual":
        raise HTTPException(
            status_code=409,
            detail="Cannot overwrite a manually assigned driver",
        )

    driver = db.get(Driver, driver_id)

    if driver is None:
        raise HTTPException(status_code=404, detail="Driver not found")

    if not driver.is_active:
        raise HTTPException(
            status_code=409,
            detail="Driver is deactivated"
        )

    if not -1 <= recognition_score <= 1:
        raise HTTPException(
            status_code=422,
            detail="Recognition score must be between -1 and 1",
        )

    session.driver_id = driver_id
    session.identity_status = "recognized"
    session.recognition_score = recognition_score

    db.commit()
    db.refresh(session)

    return session


@router.post(
    "/sessions/{session_id}/events",
    response_model=EventBatchResult,
    status_code=status.HTTP_201_CREATED,
)
def add_events(
    session_id: uuid.UUID,
    batch: EventBatch,
    db: Session = Depends(get_db),
    camera_service=Depends(require_camera_service),
):
    """Saves a batch of behavior events (up to 500 at once).

    The camera program should send events every few seconds in a batch,
    not one request per camera frame.
    """

    session = _get_session_or_404(db, session_id)

    if session.status != "running":
        raise HTTPException(
            status_code=409,
            detail=f"Session is {session.status}; events can only be "
                   f"added to a running session"
        )

    rows = [
        {"session_id": session_id, **event.model_dump()}
        for event in batch.events
    ]

    db.execute(insert(BehaviorEvent), rows)
    db.commit()

    return EventBatchResult(
        session_id=session_id,
        inserted=len(rows)
    )


@router.post(
    "/sessions/{session_id}/stop",
    response_model=SessionRead,
)
def stop_session(
    session_id: uuid.UUID,
    data: SessionStop,
    db: Session = Depends(get_db),
    camera_service=Depends(require_camera_service),
):
    """Ends a session and saves why it ended.

    camera_failure / system_interruption -> status 'interrupted'
    any other reason                    -> status 'completed'
    """

    session = _get_session_or_404(db, session_id)

    if session.status != "running":
        raise HTTPException(
            status_code=409,
            detail=f"Session is already {session.status}"
        )

    ended_at = data.ended_at or datetime.now(timezone.utc)

    if ended_at < session.started_at:
        raise HTTPException(
            status_code=422,
            detail="ended_at is before started_at"
        )

    session.ended_at = ended_at
    session.duration_seconds = int(
        (ended_at - session.started_at).total_seconds()
    )
    session.termination_reason = data.termination_reason

    session.status = (
        "interrupted"
        if data.termination_reason in INTERRUPTED_REASONS
        else "completed"
    )

    db.commit()
    db.refresh(session)

    return session


# ---------------------------------------------------------------------------
# DASHBOARD - ADMIN / OBSERVER JWT REQUIRED
# ---------------------------------------------------------------------------
@router.patch(
    "/sessions/{session_id}/manual-identity",
    response_model=SessionRead,
)
def manually_assign_session_identity(
    session_id: uuid.UUID,
    data: ManualIdentityAssign,
    db: Session = Depends(get_db),
    current_user=Depends(require_admin),
):
    """Allows an Admin to manually assign a registered driver to an unknown session."""

    session = _get_session_or_404(db, session_id)

    if session.identity_status != "unknown":
        raise HTTPException(
            status_code=409,
            detail="Only sessions with unknown identity can be manually assigned",
        )

    driver = db.get(Driver, data.driver_id)

    if driver is None:
        raise HTTPException(
            status_code=404,
            detail="Driver not found",
        )

    if not driver.is_active:
        raise HTTPException(
            status_code=409,
            detail="Driver is deactivated",
        )

    session.driver_id = driver.driver_id
    session.identity_status = "manual"
    session.recognition_score = None

    db.commit()
    db.refresh(session)

    return session

@router.get(
    "/sessions/{session_id}",
    response_model=SessionDetail,
)
def get_session(
    session_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user=Depends(require_authenticated_user),
):
    """One session, with the driver's name and a count of each behavior."""

    session = _get_session_or_404(db, session_id)

    counts = db.execute(
        select(BehaviorEvent.behavior, func.count())
        .where(BehaviorEvent.session_id == session_id)
        .group_by(BehaviorEvent.behavior)
    ).all()

    alerts = db.execute(
        select(func.count())
        .where(
            BehaviorEvent.session_id == session_id,
            BehaviorEvent.alert_triggered.is_(True)
        )
    ).scalar_one()

    detail = SessionDetail.model_validate(session)

    detail.driver_name = (
        session.driver.full_name if session.driver else None
    )
    detail.behavior_counts = {
        behavior: n for behavior, n in counts
    }
    detail.event_count = sum(detail.behavior_counts.values())
    detail.alert_count = alerts

    return detail


@router.get(
    "/sessions/{session_id}/events",
    response_model=list[EventRead],
)
def list_session_events(
    session_id: uuid.UUID,
    limit: int = Query(1000, ge=1, le=10000),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    current_user=Depends(require_authenticated_user),
):
    """The session's events in time order (use limit/offset for long sessions)."""

    _get_session_or_404(db, session_id)

    return query_session_events(db, session_id, limit, offset)


def query_session_events(db: Session, session_id: uuid.UUID, limit: int, offset: int):
    """A session's events in time order (shared with the driver's /me endpoints)."""

    return db.execute(
        select(BehaviorEvent)
        .where(BehaviorEvent.session_id == session_id)
        .order_by(
            BehaviorEvent.timestamp,
            BehaviorEvent.event_id
        )
        .limit(limit)
        .offset(offset)
    ).scalars().all()


@router.get(
    "/drivers/{driver_id}/sessions",
    response_model=list[SessionRead],
    tags=["Drivers"],
)
def list_driver_sessions(
    driver_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user=Depends(require_authenticated_user),
):
    """A driver's sessions, newest first."""

    if db.get(Driver, driver_id) is None:
        raise HTTPException(status_code=404, detail="Driver not found")

    return db.execute(
        select(MonitoringSession)
        .where(MonitoringSession.driver_id == driver_id)
        .order_by(MonitoringSession.started_at.desc())
    ).scalars().all()


@router.get(
    "/drivers/{driver_id}/statistics",
    response_model=DriverStatistics,
    tags=["Drivers"],
)
def driver_statistics(
    driver_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user=Depends(require_authenticated_user),
):
    """A driver's totals (sessions, driving time, events, alerts, each behavior)
    and the same counts for every session, newest first.

    Events are logged about once per second (and on every behavior change),
    so an event count is roughly the number of seconds spent in that behavior.
    """

    driver = db.get(Driver, driver_id)

    if driver is None:
        raise HTTPException(status_code=404, detail="Driver not found")

    return build_driver_statistics(db, driver)


def build_driver_statistics(db: Session, driver: Driver) -> DriverStatistics:
    """Totals and per-session counts for one driver
    (shared with the driver's own /me/statistics endpoint)."""

    driver_id = driver.driver_id

    sessions = db.execute(
        select(MonitoringSession)
        .where(MonitoringSession.driver_id == driver_id)
        .order_by(MonitoringSession.started_at.desc())
    ).scalars().all()

    # One query: number of events and alerts per session and behavior.
    rows = db.execute(
        select(
            BehaviorEvent.session_id,
            BehaviorEvent.behavior,
            func.count(),
            func.count().filter(
                BehaviorEvent.alert_triggered.is_(True)
            ),
        )
        .join(
            MonitoringSession,
            MonitoringSession.session_id == BehaviorEvent.session_id
        )
        .where(MonitoringSession.driver_id == driver_id)
        .group_by(
            BehaviorEvent.session_id,
            BehaviorEvent.behavior
        )
    ).all()

    per_session = {}

    for session_id, behavior, n, alerts in rows:
        entry = per_session.setdefault(
            session_id,
            {"counts": {}, "alerts": 0}
        )
        entry["counts"][behavior] = n
        entry["alerts"] += alerts

    summaries = []
    totals: dict[str, int] = {}

    for s in sessions:
        entry = per_session.get(
            s.session_id,
            {"counts": {}, "alerts": 0}
        )

        summary = SessionSummary.model_validate(s)
        summary.behavior_counts = entry["counts"]
        summary.event_count = sum(entry["counts"].values())
        summary.alert_count = entry["alerts"]
        summary.score = session_score(entry["counts"], s.status, s.verification_status)

        summaries.append(summary)

        for behavior, n in entry["counts"].items():
            totals[behavior] = totals.get(behavior, 0) + n

    return DriverStatistics(
        driver_id=driver.driver_id,
        full_name=driver.full_name,
        is_active=driver.is_active,
        total_sessions=len(sessions),
        completed_sessions=sum(
            1 for s in sessions if s.status == "completed"
        ),
        total_driving_seconds=sum(
            s.duration_seconds or 0 for s in sessions
        ),
        last_session_at=sessions[0].started_at if sessions else None,
        total_events=sum(totals.values()),
        total_alerts=sum(
            x.alert_count for x in summaries
        ),
        behavior_counts=totals,
        score=summarize([x.score for x in reversed(summaries) if x.score is not None]),
        sessions=summaries,
    )