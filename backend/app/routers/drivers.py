"""Driver endpoints: create, list, view, edit and deactivate drivers.

    POST   /drivers               create a driver (Admin only)
    GET    /drivers               list drivers (authenticated users)
    GET    /drivers/overview      all drivers with face-sample and session counts
    GET    /drivers/{driver_id}   one driver (authenticated users)
    PUT    /drivers/{driver_id}   edit a driver (Admin only)
    DELETE /drivers/{driver_id}  deactivate a driver (Admin only)
    GET    /drivers/{driver_id}/settings   the driver's detection settings (Admin, Observer)
    PUT    /drivers/{driver_id}/settings   give the driver their own values (Admin only)

Camera service:
    GET    /drivers/camera/lookup  look up active drivers (Camera API key)

Deleting never removes the row: the driver is marked is_active = false, so
their sessions and statistics are kept.
"""

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.database import get_db
from backend.app.models import Driver, FaceEmbedding, MonitoringSession
from backend.app import driver_settings
from backend.app.schemas import (
    DriverCreate,
    DriverRead,
    DriverSettingsRead,
    DriverSettingsUpdate,
    DriverUpdate,
    SettingLimit,
)
from backend.app.routers.auth import (
    require_admin,
    require_authenticated_user,
    require_camera_service,
)

router = APIRouter(prefix="/drivers", tags=["Drivers"])


def _get_driver_or_404(db: Session, driver_id: uuid.UUID) -> Driver:
    driver = db.get(Driver, driver_id)
    if driver is None:
        raise HTTPException(status_code=404, detail="Driver not found")
    return driver


def _email_taken(
    db: Session,
    email: str | None,
    exclude_id: uuid.UUID | None = None
) -> bool:
    if email is None:
        return False

    query = select(Driver.driver_id).where(
        func.lower(Driver.email) == email
    )

    if exclude_id is not None:
        query = query.where(Driver.driver_id != exclude_id)

    return db.execute(query).first() is not None


# -------------------------------------------------
# CREATE DRIVER (ADMIN ONLY)
# -------------------------------------------------

@router.post(
    "",
    response_model=DriverRead,
    status_code=status.HTTP_201_CREATED
)
def create_driver(
    data: DriverCreate,
    db: Session = Depends(get_db),
    current_user=Depends(require_admin),
):
    """Adds a new driver. Admin only."""

    if _email_taken(db, data.email):
        raise HTTPException(
            status_code=409,
            detail="A driver with this email already exists"
        )

    driver = Driver(
        full_name=data.full_name,
        email=data.email
    )

    db.add(driver)

    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="A driver with this email already exists"
        )

    db.refresh(driver)
    return driver


# -------------------------------------------------
# LIST DRIVERS (ADMIN AND OBSERVER)
# -------------------------------------------------

@router.get("", response_model=list[DriverRead])
def list_drivers(
    include_inactive: bool = Query(
        False,
        description="Also show deactivated drivers"
    ),
    search: str | None = Query(
        None,
        description="Part of the name or email"
    ),
    db: Session = Depends(get_db),
    current_user=Depends(require_authenticated_user),
):
    """Lists drivers, sorted by name. Admin and Observer."""

    query = select(Driver)

    if not include_inactive:
        query = query.where(Driver.is_active.is_(True))

    if search:
        pattern = f"%{search.strip()}%"
        query = query.where(
            or_(
                Driver.full_name.ilike(pattern),
                Driver.email.ilike(pattern)
            )
        )

    query = query.order_by(Driver.full_name)

    return db.execute(query).scalars().all()


# -------------------------------------------------
# ALL DRIVERS WITH COUNTS, IN ONE REQUEST (ADMIN AND OBSERVER)
# Must stay above /{driver_id}, or "overview" is read as a driver id.
# -------------------------------------------------

class DriverOverview(DriverRead):
    face_samples: int = 0          # active face embeddings
    session_count: int = 0
    total_driving_seconds: int = 0
    last_session_at: datetime | None = None


@router.get("/overview", response_model=list[DriverOverview])
def drivers_overview(
    include_inactive: bool = Query(True, description="Also show deactivated drivers"),
    search: str | None = Query(None, description="Part of the name or email"),
    db: Session = Depends(get_db),
    current_user=Depends(require_authenticated_user),
):
    """Every driver with the number of face samples and sessions (the Admin
    tab's list), computed by the database in one query instead of two
    requests per driver."""

    samples = (
        select(FaceEmbedding.driver_id, func.count().label("n"))
        .where(FaceEmbedding.is_active.is_(True))
        .group_by(FaceEmbedding.driver_id)
        .subquery()
    )
    sessions = (
        select(MonitoringSession.driver_id,
               func.count().label("n"),
               func.coalesce(func.sum(MonitoringSession.duration_seconds), 0).label("seconds"),
               func.max(MonitoringSession.started_at).label("last"))
        .group_by(MonitoringSession.driver_id)
        .subquery()
    )
    query = (
        select(Driver, func.coalesce(samples.c.n, 0), func.coalesce(sessions.c.n, 0),
               func.coalesce(sessions.c.seconds, 0), sessions.c.last)
        .outerjoin(samples, samples.c.driver_id == Driver.driver_id)
        .outerjoin(sessions, sessions.c.driver_id == Driver.driver_id)
        .order_by(Driver.full_name)
    )
    if not include_inactive:
        query = query.where(Driver.is_active.is_(True))
    if search:
        pattern = f"%{search.strip()}%"
        query = query.where(or_(Driver.full_name.ilike(pattern), Driver.email.ilike(pattern)))

    out = []
    for driver, n_samples, n_sessions, seconds, last in db.execute(query).all():
        item = DriverOverview.model_validate(driver)
        item.face_samples = n_samples
        item.session_count = n_sessions
        item.total_driving_seconds = int(seconds or 0)
        item.last_session_at = last
        out.append(item)
    return out


# -------------------------------------------------
# GET ONE DRIVER (ADMIN AND OBSERVER)
# -------------------------------------------------

@router.get("/{driver_id}", response_model=DriverRead)
def get_driver(
    driver_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user=Depends(require_authenticated_user),
):
    """Returns one driver (active or not). Admin and Observer."""

    return _get_driver_or_404(db, driver_id)


# -------------------------------------------------
# UPDATE DRIVER (ADMIN ONLY)
# -------------------------------------------------

@router.put("/{driver_id}", response_model=DriverRead)
def update_driver(
    driver_id: uuid.UUID,
    data: DriverUpdate,
    db: Session = Depends(get_db),
    current_user=Depends(require_admin),
):
    """Edits a driver. Admin only.

    Send {"is_active": true} to re-activate a deactivated driver.
    """

    driver = _get_driver_or_404(db, driver_id)

    changes = data.model_dump(exclude_unset=True)

    if "full_name" in changes and changes["full_name"] is None:
        raise HTTPException(
            status_code=422,
            detail="full_name cannot be empty"
        )

    if "is_active" in changes and changes["is_active"] is None:
        raise HTTPException(
            status_code=422,
            detail="is_active must be true or false"
        )

    if (
        "email" in changes
        and _email_taken(db, changes["email"], exclude_id=driver_id)
    ):
        raise HTTPException(
            status_code=409,
            detail="A driver with this email already exists"
        )

    for field, value in changes.items():
        setattr(driver, field, value)

    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="A driver with this email already exists"
        )

    db.refresh(driver)
    return driver


# -------------------------------------------------
# DEACTIVATE DRIVER (ADMIN ONLY)
# -------------------------------------------------

@router.delete("/{driver_id}", response_model=DriverRead)
def deactivate_driver(
    driver_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user=Depends(require_admin),
):
    """Deactivates a driver (soft delete). Admin only."""

    driver = _get_driver_or_404(db, driver_id)

    if driver.is_active:
        driver.is_active = False
        db.commit()
        db.refresh(driver)

    return driver


# -------------------------------------------------
# THE DRIVER'S OWN DETECTION SETTINGS (backend/app/driver_settings.py)
# -------------------------------------------------

def _settings_read(driver: Driver) -> DriverSettingsRead:
    custom = driver_settings.clean(driver.detection_settings)
    return DriverSettingsRead(
        driver_id=driver.driver_id,
        defaults=driver_settings.defaults(),
        custom=custom,
        effective=driver_settings.effective(custom),
        limits={k: SettingLimit(min=low, max=high, help=text)
                for k, (_path, low, high, text) in driver_settings.SETTINGS.items()},
    )


@router.get("/{driver_id}/settings", response_model=DriverSettingsRead)
def get_driver_settings(
    driver_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user=Depends(require_authenticated_user),
):
    """config.yaml's values, the driver's own values, and what the camera uses."""
    return _settings_read(_get_driver_or_404(db, driver_id))


@router.put("/{driver_id}/settings", response_model=DriverSettingsRead)
def update_driver_settings(
    driver_id: uuid.UUID,
    body: DriverSettingsUpdate,
    db: Session = Depends(get_db),
    current_user=Depends(require_admin),
):
    """The driver's own values (the full list: a value not sent = config.yaml's).
    A value equal to config.yaml's is not stored, so the driver keeps following
    config.yaml for it. Used from the next session on."""
    driver = _get_driver_or_404(db, driver_id)
    defaults = driver_settings.defaults()
    custom = {k: v for k, v in body.model_dump(exclude_none=True).items()
              if abs(v - defaults[k]) > 1e-9}
    driver.detection_settings = custom or None
    db.commit()
    db.refresh(driver)
    return _settings_read(driver)


# -------------------------------------------------
# CAMERA DRIVER LOOKUP (CAMERA API KEY ONLY)
# -------------------------------------------------

@router.get("/camera/lookup", response_model=list[DriverRead])
def camera_lookup_drivers(
    search: str = Query(..., min_length=1),
    db: Session = Depends(get_db),
    camera_service=Depends(require_camera_service),
):
    """Allows the camera service to look up active drivers by name."""

    pattern = f"%{search.strip()}%"

    query = (
        select(Driver)
        .where(
            Driver.is_active.is_(True),
            Driver.full_name.ilike(pattern),
        )
        .order_by(Driver.full_name)
    )

    return db.execute(query).scalars().all()