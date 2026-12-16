"""The drivers' documents: driving licence and national ID.

Driver (My dashboard):
    GET  /me/documents                     my documents: status, masked number, expiry
    PUT  /me/documents/{kind}              upload (photo + number [+ expiry]) -> pending
    GET  /me/documents/{kind}/photo        my own photo

Admin and observer:
    GET  /drivers/{driver_id}/documents    the documents, numbers MASKED (no photos)
    GET  /documents/overview               every driver's licence / ID status (Drivers tab, Alerts)
    GET  /drivers/{driver_id}/photo        the driver's account picture

Admin only (each call is written in document_access_log):
    GET  /drivers/{driver_id}/documents/{kind}/number   the full number
    GET  /drivers/{driver_id}/documents/{kind}/photo    the photo
    POST /drivers/{driver_id}/documents/{kind}/review   approve, or reject with a reason
    GET  /documents/access-log             who looked at which document, and when

kind = "licence" or "national_id". The number and photo are encrypted in the
database (backend/app/crypto.py); the photo is re-saved as a plain JPEG first, so
hidden data in the file (for example the GPS position of the phone) is dropped.

A driver can only START a session with an approved licence that has not expired
(licence_problem(), used by camera_control.py and live_camera.py); config.yaml
documents.require_licence: false keeps only the "expired" rule.
"""

import uuid
from datetime import date, datetime, timezone

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app import crypto
from backend.app.database import get_db
from backend.app.models import DocumentAccess, Driver, DriverDocument, User
from backend.app.national_id import check_licence_number, check_national_id, mask
from backend.app.routers.auth import require_admin, require_authenticated_user, require_driver

router = APIRouter(tags=["Driver documents"])

KINDS = {"licence": "driving licence", "national_id": "national ID"}
MAX_UPLOAD_BYTES = 8 * 1024 * 1024
MAX_SIDE = 1600


def _settings():
    from backend.core.camera import load_config
    cfg = (load_config() or {}).get("documents", {}) or {}
    return {"require_licence": bool(cfg.get("require_licence", True)),
            "expiring_days": int(cfg.get("expiring_days", 30))}


# ---------------------------------------------------------------------------
# Response shapes
# ---------------------------------------------------------------------------

class DocumentRead(BaseModel):
    kind: str
    number_masked: str
    expires_on: date | None = None
    status: str                       # pending / approved / rejected
    reject_reason: str | None = None
    uploaded_at: datetime
    reviewed_at: datetime | None = None
    reviewed_by_name: str | None = None
    # the licence only: valid / expiring / expired (+ days_left, negative = days ago)
    validity: str | None = None
    days_left: int | None = None
    message: str | None = None


class LicenceStatus(BaseModel):
    state: str                        # missing / pending / rejected / expired / expiring / valid
    expires_on: date | None = None
    days_left: int | None = None
    message: str
    blocks_start: bool


class DocumentOverview(BaseModel):
    driver_id: uuid.UUID
    full_name: str
    is_active: bool
    has_photo: bool = False
    licence: LicenceStatus
    national_id_status: str           # missing / pending / approved / rejected
    national_id_masked: str | None = None


class ReviewBody(BaseModel):
    decision: str = Field(pattern="^(approve|reject)$")
    reason: str | None = Field(default=None, max_length=300)


class AccessRow(BaseModel):
    at: datetime
    driver_name: str | None
    kind: str
    action: str
    user_name: str | None


# ---------------------------------------------------------------------------
# The licence rules
# ---------------------------------------------------------------------------

def how_long(days: int) -> str:
    """43 -> '1 month 13 days', 400 -> '1 year 1 month'."""
    days = abs(days)
    if days == 0:
        return "today"
    years, rest = divmod(days, 365)
    months, d = divmod(rest, 30)
    parts = []
    if years:
        parts.append(f"{years} year{'s' if years > 1 else ''}")
    if months:
        parts.append(f"{months} month{'s' if months > 1 else ''}")
    if d and not years:
        parts.append(f"{d} day{'s' if d > 1 else ''}")
    return " ".join(parts[:2])


def licence_status(doc: DriverDocument | None, today: date | None = None) -> LicenceStatus:
    """Where the driver's licence stands, and whether it stops them from driving."""
    today = today or date.today()
    s = _settings()
    if doc is None:
        return LicenceStatus(state="missing", blocks_start=s["require_licence"],
                             message="No driving licence uploaded yet.")
    days = (doc.expires_on - today).days if doc.expires_on else None
    if days is not None and days < 0:
        return LicenceStatus(state="expired", expires_on=doc.expires_on, days_left=days, blocks_start=True,
                             message=f"The licence expired {how_long(days)} ago "
                                     f"({doc.expires_on:%d %b %Y}).")
    if doc.status == "pending":
        return LicenceStatus(state="pending", expires_on=doc.expires_on, days_left=days,
                             blocks_start=s["require_licence"],
                             message="The licence is waiting for the admin's approval.")
    if doc.status == "rejected":
        return LicenceStatus(state="rejected", expires_on=doc.expires_on, days_left=days,
                             blocks_start=s["require_licence"],
                             message="The licence was rejected"
                                     + (f": {doc.reject_reason}" if doc.reject_reason else "")
                                     + ". Upload it again.")
    if days == 0:
        return LicenceStatus(state="expiring", expires_on=doc.expires_on, days_left=0, blocks_start=False,
                             message="The licence expires TODAY.")
    if days <= s["expiring_days"]:
        return LicenceStatus(state="expiring", expires_on=doc.expires_on, days_left=days, blocks_start=False,
                             message=f"The licence expires in {how_long(days)} ({doc.expires_on:%d %b %Y}).")
    return LicenceStatus(state="valid", expires_on=doc.expires_on, days_left=days, blocks_start=False,
                         message=f"Valid: expires in {how_long(days)} ({doc.expires_on:%d %b %Y}).")


def _doc(db: Session, driver_id, kind: str) -> DriverDocument | None:
    return db.scalar(select(DriverDocument).where(DriverDocument.driver_id == driver_id,
                                                  DriverDocument.kind == kind))


def licence_problem(db: Session, driver_id) -> str | None:
    """A message for the driver if they may NOT start a session, else None."""
    st = licence_status(_doc(db, driver_id, "licence"))
    if not st.blocks_start:
        return None
    if st.state == "missing":
        return "You cannot start yet: upload your driving licence below. The admin approves it."
    if st.state == "pending":
        return "You cannot start yet: your driving licence is waiting for the admin's approval."
    if st.state == "rejected":
        return "You cannot start: " + st.message[0].lower() + st.message[1:]
    return f"You cannot start: your driving licence expired on {st.expires_on:%d %b %Y}. Upload the new one."


def _read(db: Session, doc: DriverDocument) -> DocumentRead:
    out = DocumentRead(kind=doc.kind, number_masked=doc.number_masked, expires_on=doc.expires_on,
                       status=doc.status, reject_reason=doc.reject_reason, uploaded_at=doc.uploaded_at,
                       reviewed_at=doc.reviewed_at)
    if doc.reviewed_by:
        u = db.get(User, doc.reviewed_by)
        out.reviewed_by_name = u.full_name if u else None
    if doc.kind == "licence":
        st = licence_status(doc)
        out.validity = {"expired": "expired", "expiring": "expiring"}.get(st.state, "valid")
        out.days_left, out.message = st.days_left, st.message
    return out


def _log(db: Session, driver_id, kind: str, action: str, user: User | None):
    db.add(DocumentAccess(driver_id=driver_id, kind=kind, action=action,
                          user_id=user.user_id if user else None))


def _check_kind(kind: str):
    if kind not in KINDS:
        raise HTTPException(status_code=404, detail="Unknown document (use licence or national_id)")


def _clean_photo(data: bytes) -> bytes:
    """Any JPG / PNG -> a plain JPEG (at most 1600 px). ValueError if not a picture."""
    import cv2
    import numpy as np

    image = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError("This file is not a picture. Take a photo (JPG or PNG) of the document.")
    h, w = image.shape[:2]
    if min(h, w) < 200:
        raise ValueError("The photo is too small to read. Take a clearer photo.")
    scale = MAX_SIDE / max(h, w)
    if scale < 1:
        image = cv2.resize(image, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
    ok, jpeg = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 88])
    if not ok:
        raise ValueError("The photo could not be saved.")
    return jpeg.tobytes()


# ---------------------------------------------------------------------------
# Driver
# ---------------------------------------------------------------------------

@router.get("/me/documents", response_model=list[DocumentRead])
def my_documents(db: Session = Depends(get_db), current_user: User = Depends(require_driver)):
    docs = db.execute(select(DriverDocument).where(DriverDocument.driver_id == current_user.driver_id)
                      .order_by(DriverDocument.kind)).scalars().all()
    return [_read(db, d) for d in docs]


@router.get("/me/licence", response_model=LicenceStatus)
def my_licence(db: Session = Depends(get_db), current_user: User = Depends(require_driver)):
    return licence_status(_doc(db, current_user.driver_id, "licence"))


@router.put("/me/documents/{kind}", response_model=DocumentRead)
async def upload_my_document(
    kind: str,
    file: UploadFile = File(..., description="A photo of the document (JPG or PNG, up to 8 MB)"),
    number: str = Form(..., description="The number written on the document"),
    expires_on: date | None = Form(None, description="Licence only: the expiry date (YYYY-MM-DD)"),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_driver),
):
    _check_kind(kind)
    try:
        clean = check_national_id(number) if kind == "national_id" else check_licence_number(number)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    if kind == "licence":
        if expires_on is None:
            raise HTTPException(status_code=422, detail="Enter the licence's expiry date.")
        if expires_on < date.today():
            raise HTTPException(status_code=422, detail="This licence has already expired: upload the new one.")
    else:
        expires_on = None
    data = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="The photo is larger than 8 MB.")
    try:
        photo = _clean_photo(data)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))

    doc = _doc(db, current_user.driver_id, kind)
    if doc is None:
        doc = DriverDocument(driver_id=current_user.driver_id, kind=kind)
        db.add(doc)
    doc.number_encrypted = crypto.encrypt(clean.encode())
    doc.number_masked = mask(clean)
    doc.expires_on = expires_on
    doc.photo_encrypted = crypto.encrypt(photo)
    doc.status, doc.reject_reason = "pending", None            # the admin checks the new upload
    doc.uploaded_at, doc.reviewed_at, doc.reviewed_by = datetime.now(timezone.utc), None, None
    _log(db, current_user.driver_id, kind, "upload", current_user)
    db.commit()
    db.refresh(doc)
    return _read(db, doc)


@router.get("/me/documents/{kind}/photo", responses={200: {"content": {"image/jpeg": {}}}})
def my_document_photo(kind: str, db: Session = Depends(get_db),
                      current_user: User = Depends(require_driver)):
    _check_kind(kind)
    doc = _doc(db, current_user.driver_id, kind)
    if doc is None:
        raise HTTPException(status_code=404, detail="Not uploaded yet")
    return _photo_response(doc)


def _photo_response(doc: DriverDocument) -> Response:
    try:
        jpeg = crypto.decrypt(doc.photo_encrypted)
    except ValueError as e:
        raise HTTPException(status_code=500, detail=str(e))
    return Response(content=jpeg, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


# ---------------------------------------------------------------------------
# Admin and observer
# ---------------------------------------------------------------------------

def _driver_or_404(db: Session, driver_id: uuid.UUID) -> Driver:
    d = db.get(Driver, driver_id)
    if d is None:
        raise HTTPException(status_code=404, detail="Driver not found")
    return d


@router.get("/drivers/{driver_id}/documents", response_model=list[DocumentRead])
def driver_documents(driver_id: uuid.UUID, db: Session = Depends(get_db),
                     current_user=Depends(require_authenticated_user)):
    """Numbers are MASKED here, for admins too: the admin opens the full number
    with .../number (which is logged)."""
    _driver_or_404(db, driver_id)
    docs = db.execute(select(DriverDocument).where(DriverDocument.driver_id == driver_id)
                      .order_by(DriverDocument.kind)).scalars().all()
    return [_read(db, d) for d in docs]


@router.get("/documents/overview", response_model=list[DocumentOverview])
def documents_overview(include_inactive: bool = Query(False), db: Session = Depends(get_db),
                       current_user=Depends(require_authenticated_user)):
    """Every driver with their licence status and ID status, in two queries."""
    query = select(Driver).order_by(Driver.full_name)
    if not include_inactive:
        query = query.where(Driver.is_active.is_(True))
    drivers = db.execute(query).scalars().all()
    docs = {(d.driver_id, d.kind): d for d in db.execute(select(DriverDocument)).scalars().all()}
    with_photo = set(db.execute(select(User.driver_id).where(User.driver_id.is_not(None),
                                                             User.photo_updated_at.is_not(None))).scalars())
    out = []
    for d in drivers:
        nid = docs.get((d.driver_id, "national_id"))
        out.append(DocumentOverview(
            driver_id=d.driver_id, full_name=d.full_name, is_active=d.is_active,
            has_photo=d.driver_id in with_photo,
            licence=licence_status(docs.get((d.driver_id, "licence"))),
            national_id_status=nid.status if nid else "missing",
            national_id_masked=nid.number_masked if nid else None))
    return out


@router.get("/drivers/{driver_id}/photo", responses={200: {"content": {"image/jpeg": {}}}})
def driver_account_photo(driver_id: uuid.UUID, db: Session = Depends(get_db),
                         current_user=Depends(require_authenticated_user)):
    """The picture the driver put on their account (not a document)."""
    user = db.scalar(select(User).where(User.driver_id == driver_id))
    if user is None or user.photo_updated_at is None or user.photo is None:
        raise HTTPException(status_code=404, detail="No picture")
    return Response(content=user.photo, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@router.get("/drivers/{driver_id}/documents/{kind}/number")
def document_full_number(driver_id: uuid.UUID, kind: str, db: Session = Depends(get_db),
                         current_user: User = Depends(require_admin)):
    _check_kind(kind)
    doc = _doc(db, driver_id, kind)
    if doc is None:
        raise HTTPException(status_code=404, detail="Not uploaded yet")
    try:
        number = crypto.decrypt(doc.number_encrypted).decode()
    except ValueError as e:
        raise HTTPException(status_code=500, detail=str(e))
    _log(db, driver_id, kind, "view_number", current_user)
    db.commit()
    return {"kind": kind, "number": number}


@router.get("/drivers/{driver_id}/documents/{kind}/photo", responses={200: {"content": {"image/jpeg": {}}}})
def document_photo(driver_id: uuid.UUID, kind: str, db: Session = Depends(get_db),
                   current_user: User = Depends(require_admin)):
    _check_kind(kind)
    doc = _doc(db, driver_id, kind)
    if doc is None:
        raise HTTPException(status_code=404, detail="Not uploaded yet")
    response = _photo_response(doc)
    _log(db, driver_id, kind, "view_photo", current_user)
    db.commit()
    return response


@router.post("/drivers/{driver_id}/documents/{kind}/review", response_model=DocumentRead)
def review_document(driver_id: uuid.UUID, kind: str, body: ReviewBody, db: Session = Depends(get_db),
                    current_user: User = Depends(require_admin)):
    _check_kind(kind)
    doc = _doc(db, driver_id, kind)
    if doc is None:
        raise HTTPException(status_code=404, detail="Not uploaded yet")
    if body.decision == "reject" and not (body.reason or "").strip():
        raise HTTPException(status_code=422, detail="Write the reason, so the driver knows what to fix.")
    doc.status = "approved" if body.decision == "approve" else "rejected"
    doc.reject_reason = None if body.decision == "approve" else body.reason.strip()
    doc.reviewed_at, doc.reviewed_by = datetime.now(timezone.utc), current_user.user_id
    _log(db, driver_id, kind, body.decision, current_user)
    db.commit()
    db.refresh(doc)
    return _read(db, doc)


@router.get("/documents/access-log", response_model=list[AccessRow])
def access_log(limit: int = Query(200, ge=1, le=1000), db: Session = Depends(get_db),
               current_user: User = Depends(require_admin)):
    rows = db.execute(
        select(DocumentAccess, Driver.full_name, User.full_name)
        .outerjoin(Driver, Driver.driver_id == DocumentAccess.driver_id)
        .outerjoin(User, User.user_id == DocumentAccess.user_id)
        .order_by(DocumentAccess.at.desc()).limit(limit)
    ).all()
    return [AccessRow(at=a.at, driver_name=d, kind=a.kind, action=a.action, user_name=u) for a, d, u in rows]
