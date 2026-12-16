"""Alerts: everything about the drivers that needs someone's attention, in one list.

    GET /alerts     (admin and observer)

    danger    licence expired (the driver cannot drive)
    warning   licence expires within 30 days (config.yaml documents.expiring_days)
              no licence / licence rejected (the driver cannot drive)
              the driving score is falling (10+ points worse lately)
    action    a document is waiting for the admin's approval
    info      no car assigned, no national ID uploaded

Computed when asked (a few queries), nothing is stored.
"""

import uuid

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.database import get_db
from backend.app.models import CarAssignment, Car, Driver, DriverDocument
from backend.app.routers.auth import require_authenticated_user
from backend.app.routers.documents import KINDS, licence_status
from backend.app.scoring import all_driver_scores, score_trend

router = APIRouter(tags=["Alerts"])

FALLING_POINTS = 10          # a trend of -10 or worse is an alert
LEVEL_ORDER = {"danger": 0, "warning": 1, "action": 2, "info": 3}


class AlertItem(BaseModel):
    level: str                  # danger / warning / action / info
    kind: str                   # licence_expired, licence_expiring, licence_missing, licence_rejected,
                                # document_pending, score_falling, no_car, national_id_missing
    driver_id: uuid.UUID
    driver_name: str
    title: str
    detail: str


class Alerts(BaseModel):
    counts: dict[str, int]
    items: list[AlertItem]


@router.get("/alerts", response_model=Alerts)
def alerts(db: Session = Depends(get_db), current_user=Depends(require_authenticated_user)):
    drivers = db.execute(select(Driver).where(Driver.is_active.is_(True))
                         .order_by(Driver.full_name)).scalars().all()
    docs = {(d.driver_id, d.kind): d for d in db.execute(select(DriverDocument)).scalars().all()}
    with_car = set(db.execute(
        select(CarAssignment.driver_id).join(Car, Car.car_id == CarAssignment.car_id)
        .where(Car.is_active.is_(True))).scalars())
    scores = all_driver_scores(db)

    items: list[AlertItem] = []

    def add(level, kind, d, title, detail):
        items.append(AlertItem(level=level, kind=kind, driver_id=d.driver_id, driver_name=d.full_name,
                               title=title, detail=detail))

    for d in drivers:
        lic = licence_status(docs.get((d.driver_id, "licence")))
        if lic.state == "expired":
            add("danger", "licence_expired", d, "Licence expired", lic.message + " They cannot start a session.")
        elif lic.state == "expiring":
            add("warning", "licence_expiring", d, "Licence expiring soon", lic.message)
        elif lic.state == "missing":
            add("warning", "licence_missing", d, "No driving licence",
                "The driver has not uploaded a licence" + (", so they cannot start a session." if lic.blocks_start else "."))
        elif lic.state == "rejected":
            add("warning", "licence_rejected", d, "Licence rejected", lic.message)

        for kind, label in KINDS.items():
            doc = docs.get((d.driver_id, kind))
            if doc is not None and doc.status == "pending":
                add("action", "document_pending", d, f"Approve the {label}",
                    f"Uploaded on {doc.uploaded_at:%d %b %Y %H:%M}. Open the driver in the Admin tab to check it.")

        if (d.driver_id, "national_id") not in docs:
            add("info", "national_id_missing", d, "No national ID", "The driver has not uploaded their national ID.")
        if d.driver_id not in with_car:
            add("info", "no_car", d, "No car", "Assign a car in the Cars tab, or the driver cannot start.")

        trend = score_trend(scores.get(d.driver_id, []))
        if trend is not None and trend <= -FALLING_POINTS:
            add("warning", "score_falling", d, "Driving score falling",
                f"The last sessions scored {abs(trend):.0f} points lower than the ones before.")

    items.sort(key=lambda a: (LEVEL_ORDER[a.level], a.driver_name.lower(), a.kind))
    counts = {lvl: sum(1 for a in items if a.level == lvl) for lvl in LEVEL_ORDER}
    return Alerts(counts=counts, items=items)
