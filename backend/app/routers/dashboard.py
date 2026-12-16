"""Endpoints that feed the whole R dashboard (Overview, Statistics,
Session Explorer, Live Monitor) and the statistics script.

    GET /sessions          every session, with its driver's name (filters optional)
    GET /events/export     every event of every session, in the same columns
                           as the CSV files (one request for the whole dataset)
    GET /live/state        the newest session and its latest events
                           (for the Live Monitor, refreshed every second)
"""

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.database import get_db
from backend.app.models import BehaviorEvent, Driver, MonitoringSession
from backend.app.routers import camera_control
from backend.app.routers.auth import require_authenticated_user

router = APIRouter(tags=["Dashboard"])


# ---------------------------------------------------------------------------
# Response shapes (kept here so this file does not touch schemas.py)
# ---------------------------------------------------------------------------

class SessionListItem(BaseModel):
    session_id: uuid.UUID
    session_code: str
    driver_id: uuid.UUID | None
    driver_name: str | None
    identity_status: str
    started_at: datetime
    ended_at: datetime | None
    duration_seconds: int | None
    status: str
    termination_reason: str | None
    car_label: str | None = None


class ExportedEvent(BaseModel):
    """One event with the same information as one CSV row, plus the driver."""

    session_code: str
    driver_name: str | None
    identity_status: str
    timestamp: datetime
    behavior: str
    ear: float | None
    head_pose: str | None
    confidence: float | None
    alert_triggered: bool


class LiveEvent(BaseModel):
    timestamp: datetime
    behavior: str
    ear: float | None
    head_pose: str | None
    confidence: float | None
    alert_triggered: bool


class LiveState(BaseModel):
    has_session: bool
    session_code: str | None = None
    driver_name: str | None = None
    identity_status: str | None = None
    status: str | None = None
    started_at: datetime | None = None
    last_event_at: datetime | None = None
    seconds_since_last_event: float | None = None
    recent_events: list[LiveEvent] = []
    verification_status: str | None = None
    car_label: str | None = None
    # The camera program (one request gives the Live Monitor everything)
    camera_online: bool = False
    camera_session_code: str | None = None   # the session the camera records now


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@router.get("/sessions", response_model=list[SessionListItem], tags=["Sessions"])
def list_sessions(
    driver_id: uuid.UUID | None = Query(
        None, description="Only this driver's sessions"
    ),
    identity_status: str | None = Query(
        None, description="recognized, unknown or manual"
    ),
    status: str | None = Query(
        None, description="running, completed or interrupted"
    ),
    db: Session = Depends(get_db),
    current_user=Depends(require_authenticated_user),
):
    """Every session (newest first), with the driver's name."""

    query = (
        select(MonitoringSession, Driver.full_name)
        .outerjoin(Driver, Driver.driver_id == MonitoringSession.driver_id)
        .order_by(MonitoringSession.started_at.desc())
    )

    if driver_id is not None:
        query = query.where(MonitoringSession.driver_id == driver_id)

    if identity_status is not None:
        query = query.where(
            MonitoringSession.identity_status == identity_status
        )

    if status is not None:
        query = query.where(MonitoringSession.status == status)

    return [
        SessionListItem(
            session_id=s.session_id,
            session_code=s.session_code,
            driver_id=s.driver_id,
            driver_name=name,
            identity_status=s.identity_status,
            started_at=s.started_at,
            ended_at=s.ended_at,
            duration_seconds=s.duration_seconds,
            status=s.status,
            termination_reason=s.termination_reason,
            car_label=s.car_label,
        )
        for s, name in db.execute(query).all()
    ]


@router.get("/events/export", response_model=list[ExportedEvent])
def export_events(
    driver_id: uuid.UUID | None = Query(
        None, description="Only this driver's sessions"
    ),
    db: Session = Depends(get_db),
    current_user=Depends(require_authenticated_user),
):
    """All events of all sessions, ordered by session and time.

    The dashboard and run_statistics.R turn this into the same table
    they used to read from the CSV files.
    """

    query = (
        select(
            MonitoringSession.session_code,
            Driver.full_name,
            MonitoringSession.identity_status,
            BehaviorEvent.timestamp,
            BehaviorEvent.behavior,
            BehaviorEvent.ear,
            BehaviorEvent.head_pose,
            BehaviorEvent.confidence,
            BehaviorEvent.alert_triggered,
        )
        .join(
            MonitoringSession,
            MonitoringSession.session_id == BehaviorEvent.session_id,
        )
        .outerjoin(
            Driver,
            Driver.driver_id == MonitoringSession.driver_id,
        )
        .order_by(
            MonitoringSession.session_code,
            BehaviorEvent.timestamp,
            BehaviorEvent.event_id,
        )
    )

    if driver_id is not None:
        query = query.where(MonitoringSession.driver_id == driver_id)

    return [
        ExportedEvent(
            session_code=code,
            driver_name=name,
            identity_status=ident,
            timestamp=ts,
            behavior=behavior,
            ear=ear,
            head_pose=head,
            confidence=conf,
            alert_triggered=alert,
        )
        for code, name, ident, ts, behavior, ear, head, conf, alert
        in db.execute(query).all()
    ]


@router.get("/live/state", response_model=LiveState)
def live_state(
    recent: int = Query(
        15, ge=1, le=100,
        description="How many recent events to return",
    ),
    db: Session = Depends(get_db),
    current_user=Depends(require_authenticated_user),
):
    """The newest session (running if there is one) and its latest events.

    The camera sends events every few seconds, so 'live' is a few seconds behind.
    """

    row = db.execute(
        select(MonitoringSession, Driver.full_name)
        .outerjoin(
            Driver,
            Driver.driver_id == MonitoringSession.driver_id,
        )
        .order_by(
            (MonitoringSession.status == "running").desc(),
            MonitoringSession.started_at.desc(),
        )
        .limit(1)
    ).first()

    with camera_control.camera.lock:
        camera_online = camera_control.camera.online()
        active_id = camera_control.camera.active_session_id if camera_online else None

    if row is None:
        return LiveState(has_session=False, camera_online=camera_online)

    session, name = row

    events = db.execute(
        select(BehaviorEvent)
        .where(BehaviorEvent.session_id == session.session_id)
        .order_by(
            BehaviorEvent.timestamp.desc(),
            BehaviorEvent.event_id.desc(),
        )
        .limit(recent)
    ).scalars().all()

    last = events[0].timestamp if events else None

    return LiveState(
        has_session=True,
        session_code=session.session_code,
        driver_name=name,
        identity_status=session.identity_status,
        status=session.status,
        started_at=session.started_at,
        verification_status=session.verification_status,
        car_label=session.car_label,
        camera_online=camera_online,
        camera_session_code=session.session_code if active_id == session.session_id else None,
        last_event_at=last,
        seconds_since_last_event=(
            (datetime.now(timezone.utc) - last).total_seconds()
            if last
            else None
        ),
        recent_events=[
            LiveEvent(
                timestamp=e.timestamp,
                behavior=e.behavior,
                ear=e.ear,
                head_pose=e.head_pose,
                confidence=e.confidence,
                alert_triggered=e.alert_triggered,
            )
            for e in events
        ],
    )