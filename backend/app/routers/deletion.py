"""Permanent deletion (admin only). Deactivating is still the normal way to stop
using a driver or account; these endpoints REMOVE data for good.

    DELETE /sessions/{id}?confirm_code=S42          a session and all its events
    DELETE /drivers/{id}/face-data                   all face data (consent withdrawn)
    DELETE /drivers/{id}/permanent?mode=...&confirm_name=...
           mode=erase_all   the driver, face data, login, sessions and events
           mode=anonymize   name, email, face data and login are removed; the sessions
                            stay as "Deleted driver xxxx" so the statistics keep their numbers
    DELETE /users/{id}                               a login account

The confirm_code / confirm_name must match, so a wrong click cannot delete
anything. Nothing can be deleted while it is part of a running session.
Face data is biometric data: it is always deleted for real, never just hidden.
"""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from backend.app.database import get_db
from backend.app.models import BehaviorEvent, Driver, FaceEmbedding, MonitoringSession, User
from backend.app.routers.auth import require_admin

router = APIRouter(tags=["Permanent deletion (admin)"])


class DeletionResult(BaseModel):
    deleted_sessions: int = 0
    deleted_events: int = 0
    deleted_face_samples: int = 0
    deleted_logins: int = 0
    anonymized_driver: str | None = None
    message: str


def _count(db: Session, query) -> int:
    return db.scalar(select(func.count()).select_from(query.subquery())) or 0


# ---------------------------------------------------------------------------
# Sessions
# ---------------------------------------------------------------------------

@router.delete("/sessions/{session_id}", response_model=DeletionResult)
def delete_session(
    session_id: uuid.UUID,
    confirm_code: str = Query(..., description="Type the session code (e.g. S42) to confirm"),
    db: Session = Depends(get_db),
    current_user=Depends(require_admin),
):
    """Deletes a finished session and all its behavior events."""
    s = db.get(MonitoringSession, session_id)
    if s is None:
        raise HTTPException(status_code=404, detail="Session not found")
    if confirm_code.strip().upper() != s.session_code.upper():
        raise HTTPException(status_code=422, detail=f"Type {s.session_code} to confirm")
    if s.status == "running":
        raise HTTPException(status_code=409, detail="The session is still running: end it first")

    events = _count(db, select(BehaviorEvent.event_id).where(BehaviorEvent.session_id == session_id))
    code = s.session_code
    db.execute(delete(BehaviorEvent).where(BehaviorEvent.session_id == session_id))
    db.delete(s)
    db.commit()
    return DeletionResult(deleted_sessions=1, deleted_events=events,
                          message=f"Session {code} and its {events} events were deleted.")


# ---------------------------------------------------------------------------
# Drivers
# ---------------------------------------------------------------------------

def _driver_or_404(db: Session, driver_id: uuid.UUID) -> Driver:
    d = db.get(Driver, driver_id)
    if d is None:
        raise HTTPException(status_code=404, detail="Driver not found")
    return d


def _delete_face_data(db: Session, driver: Driver) -> int:
    n = _count(db, select(FaceEmbedding.embedding_id).where(FaceEmbedding.driver_id == driver.driver_id))
    db.execute(delete(FaceEmbedding).where(FaceEmbedding.driver_id == driver.driver_id))
    driver.face_consent_at = None
    return n


@router.delete("/drivers/{driver_id}/face-data", response_model=DeletionResult)
def delete_face_data(
    driver_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user=Depends(require_admin),
):
    """Deletes ALL of a driver's face samples and clears the consent date
    (the driver withdrew consent). The camera can no longer verify them."""
    d = _driver_or_404(db, driver_id)
    n = _delete_face_data(db, d)
    db.commit()
    return DeletionResult(deleted_face_samples=n,
                          message=f"All face data of {d.full_name} was deleted ({n} samples).")


@router.delete("/drivers/{driver_id}/permanent", response_model=DeletionResult)
def delete_driver_permanently(
    driver_id: uuid.UUID,
    mode: str = Query(..., pattern="^(erase_all|anonymize)$",
                      description="erase_all or anonymize"),
    confirm_name: str = Query(..., description="Type the driver's full name to confirm"),
    db: Session = Depends(get_db),
    current_user=Depends(require_admin),
):
    """erase_all: removes the driver and everything about them.
    anonymize: removes everything personal; the sessions stay, without a name."""
    d = _driver_or_404(db, driver_id)
    if confirm_name.strip().lower() != d.full_name.strip().lower():
        raise HTTPException(status_code=422, detail=f'Type the name "{d.full_name}" to confirm')
    running = db.scalar(select(MonitoringSession.session_id).where(
        MonitoringSession.driver_id == driver_id, MonitoringSession.status == "running"))
    if running is not None:
        raise HTTPException(status_code=409, detail="This driver has a running session: end it first")

    name = d.full_name
    samples = _delete_face_data(db, d)
    logins = db.execute(delete(User).where(User.driver_id == driver_id)).rowcount or 0
    # the licence and national ID (photos and numbers) and who looked at them: always erased
    from backend.app.models import CarAssignment, DocumentAccess, DriverDocument
    db.execute(delete(DriverDocument).where(DriverDocument.driver_id == driver_id))
    db.execute(delete(DocumentAccess).where(DocumentAccess.driver_id == driver_id))
    db.execute(delete(CarAssignment).where(CarAssignment.driver_id == driver_id))

    if mode == "anonymize":
        d.full_name = f"Deleted driver {str(driver_id)[:4]}"
        d.email = None
        d.is_active = False
        d.detection_settings = None
        # Their sessions keep the driver id, so the statistics keep their numbers;
        # other drivers' sessions only "looked like" them: forget that.
        db.execute(update(MonitoringSession)
                   .where(MonitoringSession.observed_driver_id == driver_id)
                   .values(observed_driver_id=None))
        db.commit()
        return DeletionResult(deleted_face_samples=samples, deleted_logins=logins,
                              anonymized_driver=d.full_name,
                              message=f"{name}'s personal data was deleted; their sessions remain "
                                      f"as \"{d.full_name}\".")

    session_ids = select(MonitoringSession.session_id).where(MonitoringSession.driver_id == driver_id)
    events = _count(db, select(BehaviorEvent.event_id).where(BehaviorEvent.session_id.in_(session_ids)))
    sessions = _count(db, session_ids)
    db.execute(delete(BehaviorEvent).where(BehaviorEvent.session_id.in_(session_ids)))
    db.execute(delete(MonitoringSession).where(MonitoringSession.driver_id == driver_id))
    db.delete(d)          # sessions that only "looked like" this driver lose that link (SET NULL)
    db.commit()
    return DeletionResult(deleted_sessions=sessions, deleted_events=events,
                          deleted_face_samples=samples, deleted_logins=logins,
                          message=f"{name} was deleted with {sessions} sessions and {events} events.")


# ---------------------------------------------------------------------------
# Login accounts
# ---------------------------------------------------------------------------

@router.delete("/users/{user_id}", response_model=DeletionResult)
def delete_user(
    user_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    """Deletes a login account. Not your own, and not the last active admin."""
    u = db.get(User, user_id)
    if u is None:
        raise HTTPException(status_code=404, detail="Account not found")
    if u.user_id == current_user.user_id:
        raise HTTPException(status_code=400, detail="You cannot delete your own account")
    if u.role == "admin" and u.is_active:
        admins = db.scalar(select(func.count()).select_from(User).where(
            User.role == "admin", User.is_active.is_(True))) or 0
        if admins <= 1:
            raise HTTPException(status_code=400, detail="The last active admin cannot be deleted")
    email = u.email
    db.delete(u)
    db.commit()
    return DeletionResult(deleted_logins=1, message=f"The account {email} was deleted.")