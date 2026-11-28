"""Driver endpoints: create, list, view, edit and deactivate drivers.

    POST   /drivers               create a driver
    GET    /drivers               list drivers (active only, unless asked)
    GET    /drivers/{driver_id}   one driver
    PUT    /drivers/{driver_id}   edit a driver (only the fields sent)
    DELETE /drivers/{driver_id}   DEACTIVATE a driver (soft delete)

Deleting never removes the row: the driver is marked is_active = false, so
their sessions and statistics are kept.
"""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.database import get_db
from backend.app.models import Driver
from backend.app.schemas import DriverCreate, DriverRead, DriverUpdate

router = APIRouter(prefix="/drivers", tags=["Drivers"])


def _get_driver_or_404(db: Session, driver_id: uuid.UUID) -> Driver:
    driver = db.get(Driver, driver_id)
    if driver is None:
        raise HTTPException(status_code=404, detail="Driver not found")
    return driver


def _email_taken(db: Session, email: str | None, exclude_id: uuid.UUID | None = None) -> bool:
    if email is None:
        return False
    query = select(Driver.driver_id).where(func.lower(Driver.email) == email)
    if exclude_id is not None:
        query = query.where(Driver.driver_id != exclude_id)
    return db.execute(query).first() is not None


@router.post("", response_model=DriverRead, status_code=status.HTTP_201_CREATED)
def create_driver(data: DriverCreate, db: Session = Depends(get_db)):
    """Adds a new driver. The database gives the driver_id automatically."""
    if _email_taken(db, data.email):
        raise HTTPException(status_code=409, detail="A driver with this email already exists")

    driver = Driver(full_name=data.full_name, email=data.email)
    db.add(driver)
    try:
        db.commit()
    except IntegrityError:          # safety net if two requests race
        db.rollback()
        raise HTTPException(status_code=409, detail="A driver with this email already exists")
    db.refresh(driver)              # loads driver_id, created_at ... set by the database
    return driver


@router.get("", response_model=list[DriverRead])
def list_drivers(
    include_inactive: bool = Query(False, description="Also show deactivated drivers"),
    search: str | None = Query(None, description="Part of the name or email"),
    db: Session = Depends(get_db),
):
    """Lists drivers, sorted by name."""
    query = select(Driver)
    if not include_inactive:
        query = query.where(Driver.is_active.is_(True))
    if search:
        pattern = f"%{search.strip()}%"
        query = query.where(or_(Driver.full_name.ilike(pattern), Driver.email.ilike(pattern)))
    query = query.order_by(Driver.full_name)
    return db.execute(query).scalars().all()


@router.get("/{driver_id}", response_model=DriverRead)
def get_driver(driver_id: uuid.UUID, db: Session = Depends(get_db)):
    """Returns one driver (active or not)."""
    return _get_driver_or_404(db, driver_id)


@router.put("/{driver_id}", response_model=DriverRead)
def update_driver(driver_id: uuid.UUID, data: DriverUpdate, db: Session = Depends(get_db)):
    """Edits a driver. Only the fields you send are changed.
    Send {"is_active": true} to re-activate a deactivated driver."""
    driver = _get_driver_or_404(db, driver_id)
    changes = data.model_dump(exclude_unset=True)

    if "full_name" in changes and changes["full_name"] is None:
        raise HTTPException(status_code=422, detail="full_name cannot be empty")
    if "is_active" in changes and changes["is_active"] is None:
        raise HTTPException(status_code=422, detail="is_active must be true or false")
    if "email" in changes and _email_taken(db, changes["email"], exclude_id=driver_id):
        raise HTTPException(status_code=409, detail="A driver with this email already exists")

    for field, value in changes.items():
        setattr(driver, field, value)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="A driver with this email already exists")
    db.refresh(driver)
    return driver


@router.delete("/{driver_id}", response_model=DriverRead)
def deactivate_driver(driver_id: uuid.UUID, db: Session = Depends(get_db)):
    """Deactivates a driver (soft delete). Their sessions stay in the database.
    The driver can be re-activated later with PUT {"is_active": true}."""
    driver = _get_driver_or_404(db, driver_id)
    if driver.is_active:
        driver.is_active = False
        db.commit()
        db.refresh(driver)
    return driver