"""Emergencies: the driver's SOS button, the camera's S key, and the automatic
"driver not responding" alarm (eyes closed for 10 seconds despite the alerts).

    POST  /me/emergency           driver: SOS from My dashboard (with a type)
    GET   /me/emergencies         driver: my latest calls for help and their status
    POST  /emergencies/camera     camera key: S key or "not responding"
    GET   /emergencies            admin / observer: the list (open ones first)
    PATCH /emergencies/{id}       admin / observer: Seen (acknowledged) or Resolved

The system never calls emergency numbers itself. The alarm appears on every
dashboard page of the admins and observers with the number to call; a person
makes the call. Egypt: police 122, ambulance 123, fire brigade 180.
"""

import uuid
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import case, select
from sqlalchemy.orm import Session, aliased

from backend.app.database import get_db
from backend.app.models import Driver, Emergency, MonitoringSession, User
from backend.app.routers.auth import (
    require_authenticated_user,
    require_camera_service,
    require_driver,
)

router = APIRouter(tags=["Emergencies (SOS)"])

# Who to call, per type (Egypt)
CALL = {
    "accident": "Ambulance 123 and police 122",
    "medical": "Ambulance 123",
    "robbery": "Police 122",
    "fire": "Fire brigade 180 (and ambulance 123 if anyone is hurt)",
    "sos": "Call the driver first; police 122 / ambulance 123 if needed",
    "not_responding": "Call the driver now; ambulance 123 if there is no answer",
}
REPEAT_WINDOW = timedelta(seconds=60)    # a second press within 60 s is the same call


class EmergencyRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    emergency_id: uuid.UUID
    kind: str
    source: str
    silent: bool
    status: str
    details: str | None = None
    note: str | None = None
    created_at: datetime
    acknowledged_at: datetime | None = None
    resolved_at: datetime | None = None
    session_id: uuid.UUID | None = None
    driver_id: uuid.UUID | None = None
    # filled in by the API
    driver_name: str | None = None
    session_code: str | None = None
    acknowledged_by_name: str | None = None
    call: str | None = None


class DriverSOS(BaseModel):
    kind: Literal["accident", "medical", "robbery", "fire", "sos"] = "sos"
    silent: bool = False


class CameraEmergency(BaseModel):
    kind: Literal["sos", "not_responding"]
    session_id: uuid.UUID | None = None
    details: str | None = Field(default=None, max_length=500)


class EmergencyUpdate(BaseModel):
    status: Literal["acknowledged", "resolved"]
    note: str | None = Field(default=None, max_length=1000)


def _with_names():
    """One query that brings each emergency with its driver's name, session code
    and the name of who saw it (was 3 extra queries per emergency: slow with Neon)."""
    seen_by = aliased(User)
    return (
        select(Emergency, Driver.full_name, MonitoringSession.session_code, seen_by.full_name)
        .outerjoin(Driver, Driver.driver_id == Emergency.driver_id)
        .outerjoin(MonitoringSession, MonitoringSession.session_id == Emergency.session_id)
        .outerjoin(seen_by, seen_by.user_id == Emergency.acknowledged_by)
        .execution_options(populate_existing=True)     # always the newest values
    )


def _to_read(row) -> EmergencyRead:
    e, driver_name, session_code, seen_by_name = row
    out = EmergencyRead.model_validate(e)
    out.driver_name = driver_name
    out.session_code = session_code
    out.acknowledged_by_name = seen_by_name
    out.call = CALL.get(e.kind)
    return out


def _read(db: Session, e: Emergency) -> EmergencyRead:
    row = db.execute(_with_names().where(Emergency.emergency_id == e.emergency_id)).one()
    return _to_read(row)


def _create(db: Session, *, kind, source, driver_id, session_id, silent=False, details=None):
    """Creates the emergency, or returns the same driver's open call of the same
    kind from the last 60 seconds (pressing twice does not raise two alarms)."""
    since = datetime.now(timezone.utc) - REPEAT_WINDOW
    if driver_id is not None:
        recent = db.scalar(
            select(Emergency)
            .where(Emergency.driver_id == driver_id, Emergency.kind == kind,
                   Emergency.status == "open", Emergency.created_at >= since)
            .order_by(Emergency.created_at.desc())
        )
        if recent is not None:
            return recent
    e = Emergency(kind=kind, source=source, driver_id=driver_id, session_id=session_id,
                  silent=silent, details=details, status="open")
    db.add(e)
    db.commit()
    print(f"[EMERGENCY] {kind} ({source}) driver={driver_id} session={session_id}")
    return e


# ---------------------------------------------------------------------------
# Driver
# ---------------------------------------------------------------------------

@router.post("/me/emergency", response_model=EmergencyRead, status_code=201)
def driver_sos(
    body: DriverSOS,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_driver),
):
    """The driver asks for help. Linked to their running session, if any."""
    running = db.scalar(
        select(MonitoringSession.session_id)
        .where(MonitoringSession.driver_id == current_user.driver_id,
               MonitoringSession.status == "running")
        .order_by(MonitoringSession.started_at.desc())
    )
    e = _create(db, kind=body.kind, source="driver_button", driver_id=current_user.driver_id,
                session_id=running, silent=body.silent or body.kind == "robbery")
    return _read(db, e)


@router.get("/me/emergencies", response_model=list[EmergencyRead])
def my_emergencies(
    limit: int = Query(5, ge=1, le=50),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_driver),
):
    """My latest calls for help, newest first (to show "Seen by the control room")."""
    rows = db.execute(
        _with_names().where(Emergency.driver_id == current_user.driver_id)
        .order_by(Emergency.created_at.desc()).limit(limit)
    ).all()
    return [_to_read(r) for r in rows]


# ---------------------------------------------------------------------------
# Camera program
# ---------------------------------------------------------------------------

@router.post("/emergencies/camera", response_model=EmergencyRead, status_code=201)
def camera_emergency(
    body: CameraEmergency,
    db: Session = Depends(get_db),
    camera_service=Depends(require_camera_service),
):
    """The S key in the camera window, or the automatic 'not responding' alarm."""
    driver_id = None
    if body.session_id is not None:
        s = db.get(MonitoringSession, body.session_id)
        if s is None:
            raise HTTPException(status_code=404, detail="Session not found")
        driver_id = s.driver_id
    e = _create(db, kind=body.kind,
                source="camera_key" if body.kind == "sos" else "automatic",
                driver_id=driver_id, session_id=body.session_id, details=body.details)
    return _read(db, e)


# ---------------------------------------------------------------------------
# Admin / observer
# ---------------------------------------------------------------------------

@router.get("/emergencies", response_model=list[EmergencyRead])
def list_emergencies(
    status: Literal["open", "active", "all"] = Query(
        "all", description="open, active (open or acknowledged) or all"),
    limit: int = Query(100, ge=1, le=1000),
    db: Session = Depends(get_db),
    current_user=Depends(require_authenticated_user),
):
    """Calls for help: open first, then being handled, then resolved; newest first."""
    query = _with_names()
    if status == "open":
        query = query.where(Emergency.status == "open")
    elif status == "active":
        query = query.where(Emergency.status.in_(("open", "acknowledged")))
    order = case((Emergency.status == "open", 0), (Emergency.status == "acknowledged", 1), else_=2)
    rows = db.execute(query.order_by(order, Emergency.created_at.desc()).limit(limit)).all()
    return [_to_read(r) for r in rows]


@router.patch("/emergencies/{emergency_id}", response_model=EmergencyRead)
def update_emergency(
    emergency_id: uuid.UUID,
    body: EmergencyUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_authenticated_user),
):
    """Seen (someone is handling it) or Resolved. The driver sees the change."""
    e = db.get(Emergency, emergency_id)
    if e is None:
        raise HTTPException(status_code=404, detail="Emergency not found")
    if e.status == "resolved":
        raise HTTPException(status_code=409, detail="Already resolved")
    now = datetime.now(timezone.utc)
    if e.acknowledged_at is None:
        e.acknowledged_at = now
        e.acknowledged_by = current_user.user_id
    if body.status == "resolved":
        e.resolved_at = now
    e.status = body.status
    if body.note:
        e.note = body.note.strip()
    db.commit()
    return _read(db, e)
