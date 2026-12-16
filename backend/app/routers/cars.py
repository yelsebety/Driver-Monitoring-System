"""Cars of the fleet, and which drivers may drive them.

    GET    /cars                    every car with its drivers and number of sessions (admin, observer)
    POST   /cars                    add a car (admin)
    PUT    /cars/{car_id}           edit / deactivate / re-activate a car (admin)
    PUT    /cars/{car_id}/drivers   the drivers who may drive this car (admin)
    DELETE /cars/{car_id}           delete a car that has NO sessions, e.g. added by mistake (admin)
    GET    /me/cars                 a driver: the active cars they may drive

A driver picks one of their cars in My dashboard before pressing Start (if they
have only one, it is picked for them). The session remembers the car
(sessions.car_id), so every session shows which car it was driven in.
A car with sessions is never deleted, only deactivated: its sessions keep it.
"""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.database import get_db
from backend.app.models import Car, CarAssignment, Driver, MonitoringSession, User
from backend.app.routers.auth import require_admin, require_authenticated_user, require_driver
from backend.app.schemas import CarCreate, CarDriver, CarDrivers, CarRead, CarUpdate, MyCar

router = APIRouter(tags=["Cars"])


def _get_car_or_404(db: Session, car_id: uuid.UUID) -> Car:
    car = db.get(Car, car_id)
    if car is None:
        raise HTTPException(status_code=404, detail="Car not found")
    return car


def _plate_taken(db: Session, plate: str, except_car: uuid.UUID | None = None) -> bool:
    query = select(Car.car_id).where(Car.plate_number == plate)
    if except_car is not None:
        query = query.where(Car.car_id != except_car)
    return db.execute(query).first() is not None


def _read(db: Session, cars: list[Car]) -> list[CarRead]:
    """Cars with their drivers and session counts: 2 queries for all the cars."""
    ids = [c.car_id for c in cars]
    if not ids:
        return []
    drivers: dict[uuid.UUID, list[CarDriver]] = {i: [] for i in ids}
    for car_id, d_id, name, active in db.execute(
        select(CarAssignment.car_id, Driver.driver_id, Driver.full_name, Driver.is_active)
        .join(Driver, Driver.driver_id == CarAssignment.driver_id)
        .where(CarAssignment.car_id.in_(ids))
        .order_by(Driver.full_name)
    ).all():
        drivers[car_id].append(CarDriver(driver_id=d_id, full_name=name, is_active=active))
    counts = dict(db.execute(
        select(MonitoringSession.car_id, func.count())
        .where(MonitoringSession.car_id.in_(ids))
        .group_by(MonitoringSession.car_id)
    ).all())
    out = []
    for c in cars:
        item = CarRead.model_validate(c)
        item.drivers = drivers[c.car_id]
        item.session_count = counts.get(c.car_id, 0)
        out.append(item)
    return out


def my_cars(db: Session, driver_id: uuid.UUID) -> list[Car]:
    """The ACTIVE cars a driver may drive, by name."""
    return list(db.execute(
        select(Car)
        .join(CarAssignment, CarAssignment.car_id == Car.car_id)
        .where(CarAssignment.driver_id == driver_id, Car.is_active.is_(True))
        .order_by(Car.name, Car.plate_number)
    ).scalars().all())


def car_for_driver(db: Session, driver_id: uuid.UUID, car_id) -> Car:
    """The car a driver chose at Start, after checking they may drive it.
    Raises ValueError with a message for the driver."""
    cars = my_cars(db, driver_id)
    if not cars:
        raise ValueError("You have no car yet. Ask the admin to assign you a car.")
    if not car_id:
        if len(cars) == 1:
            return cars[0]
        raise ValueError("Choose the car you are driving first.")
    try:
        wanted = uuid.UUID(str(car_id))
    except ValueError:
        raise ValueError("Choose the car you are driving first.")
    for c in cars:
        if c.car_id == wanted:
            return c
    raise ValueError("You are not assigned to this car (or it was deactivated). Choose another one.")


# ---------------------------------------------------------------------------
# Admin and observer
# ---------------------------------------------------------------------------

@router.get("/cars", response_model=list[CarRead])
def list_cars(
    include_inactive: bool = Query(True, description="Also show deactivated cars"),
    db: Session = Depends(get_db),
    current_user=Depends(require_authenticated_user),
):
    query = select(Car).order_by(Car.is_active.desc(), Car.name, Car.plate_number)
    if not include_inactive:
        query = query.where(Car.is_active.is_(True))
    return _read(db, list(db.execute(query).scalars().all()))


@router.post("/cars", response_model=CarRead, status_code=status.HTTP_201_CREATED)
def create_car(
    body: CarCreate,
    db: Session = Depends(get_db),
    current_user=Depends(require_admin),
):
    if _plate_taken(db, body.plate_number):
        raise HTTPException(status_code=409, detail=f"A car with plate {body.plate_number} already exists")
    car = Car(name=body.name, plate_number=body.plate_number, model=body.model)
    db.add(car)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail=f"A car with plate {body.plate_number} already exists")
    db.refresh(car)
    return _read(db, [car])[0]


@router.put("/cars/{car_id}", response_model=CarRead)
def update_car(
    car_id: uuid.UUID,
    body: CarUpdate,
    db: Session = Depends(get_db),
    current_user=Depends(require_admin),
):
    car = _get_car_or_404(db, car_id)
    changes = body.model_dump(exclude_unset=True)
    if "name" in changes:
        if not changes["name"]:
            raise HTTPException(status_code=422, detail="The car needs a name")
        car.name = changes["name"]
    if "plate_number" in changes:
        plate = changes["plate_number"]
        if not plate or len(plate) < 2:
            raise HTTPException(status_code=422, detail="The plate number needs at least 2 characters")
        if _plate_taken(db, plate, except_car=car.car_id):
            raise HTTPException(status_code=409, detail=f"A car with plate {plate} already exists")
        car.plate_number = plate
    if "model" in changes:
        car.model = changes["model"] or None
    if changes.get("is_active") is not None:
        car.is_active = changes["is_active"]
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="A car with this plate already exists")
    db.refresh(car)
    return _read(db, [car])[0]


@router.put("/cars/{car_id}/drivers", response_model=CarRead)
def set_car_drivers(
    car_id: uuid.UUID,
    body: CarDrivers,
    db: Session = Depends(get_db),
    current_user=Depends(require_admin),
):
    """Replaces the list of drivers who may drive this car."""
    car = _get_car_or_404(db, car_id)
    wanted = set(body.driver_ids)
    if wanted:
        found = set(db.execute(select(Driver.driver_id).where(Driver.driver_id.in_(wanted))).scalars())
        missing = wanted - found
        if missing:
            raise HTTPException(status_code=404, detail="Driver not found")
    db.execute(delete(CarAssignment).where(CarAssignment.car_id == car.car_id))
    for d in wanted:
        db.add(CarAssignment(car_id=car.car_id, driver_id=d))
    db.commit()
    db.refresh(car)
    return _read(db, [car])[0]


@router.delete("/cars/{car_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_car(
    car_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user=Depends(require_admin),
):
    car = _get_car_or_404(db, car_id)
    used = db.scalar(select(func.count()).where(MonitoringSession.car_id == car.car_id))
    if used:
        raise HTTPException(status_code=409,
                            detail=f"This car has {used} session(s), so it cannot be deleted. "
                                   "Deactivate it instead: its sessions keep the car.")
    db.delete(car)
    db.commit()


# ---------------------------------------------------------------------------
# Driver
# ---------------------------------------------------------------------------

@router.get("/me/cars", response_model=list[MyCar])
def list_my_cars(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_driver),
):
    return my_cars(db, current_user.driver_id)
