"""Face embedding endpoints: register, list, deactivate and retrieve embeddings."""

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.database import get_db
from backend.app.models import Driver, FaceEmbedding
from backend.app.schemas import (
    FaceEmbeddingCreate,
    FaceEmbeddingRead,
    FaceEmbeddingVectorRead,
)
from backend.app.routers.auth import require_admin, require_camera_service
from backend.app.face_enrollment import find_other_driver_match, photo_to_embedding

router = APIRouter(tags=["Face Embeddings"])


# ---------------------------------------------------------------------------
# Register a face embedding - ADMIN ONLY
# ---------------------------------------------------------------------------

@router.post(
    "/drivers/{driver_id}/face-embeddings",
    response_model=FaceEmbeddingRead,
    status_code=status.HTTP_201_CREATED,
)
def create_face_embedding(
    driver_id: uuid.UUID,
    data: FaceEmbeddingCreate,
    db: Session = Depends(get_db),
    current_user=Depends(require_admin),
):
    """Register a generated face embedding for an existing active driver."""

    driver = db.get(Driver, driver_id)

    if driver is None:
        raise HTTPException(status_code=404, detail="Driver not found")

    if not driver.is_active:
        raise HTTPException(
            status_code=400,
            detail="Cannot register an embedding for an inactive driver",
        )

    embedding = FaceEmbedding(
        driver_id=driver_id,
        embedding=data.embedding,
        model_name=data.model_name,
        capture_method=data.capture_method,
    )

    db.add(embedding)
    db.commit()
    db.refresh(embedding)

    return embedding


# ---------------------------------------------------------------------------
# List a driver's face embeddings - ADMIN ONLY
# ---------------------------------------------------------------------------

@router.get(
    "/drivers/{driver_id}/face-embeddings",
    response_model=list[FaceEmbeddingRead],
)
def list_face_embeddings(
    driver_id: uuid.UUID,
    include_inactive: bool = False,
    db: Session = Depends(get_db),
    current_user=Depends(require_admin),
):
    """List a driver's face embeddings without exposing their vectors."""

    driver = db.get(Driver, driver_id)

    if driver is None:
        raise HTTPException(status_code=404, detail="Driver not found")

    query = select(FaceEmbedding).where(
        FaceEmbedding.driver_id == driver_id
    )

    if not include_inactive:
        query = query.where(FaceEmbedding.is_active.is_(True))

    query = query.order_by(FaceEmbedding.created_at.desc())

    return db.execute(query).scalars().all()


# ---------------------------------------------------------------------------
# Delete a face embedding - ADMIN ONLY
# ---------------------------------------------------------------------------

@router.delete(
    "/face-embeddings/{embedding_id}",
    response_model=FaceEmbeddingRead,
)
def deactivate_face_embedding(
    embedding_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user=Depends(require_admin),
):
    """Permanently delete a face sample. Face data is biometric data, so a removed
    sample is deleted for real, not just hidden. Returns it as it was."""

    embedding = db.get(FaceEmbedding, embedding_id)

    if embedding is None:
        raise HTTPException(
            status_code=404,
            detail="Face embedding not found",
        )

    removed = FaceEmbeddingRead.model_validate(embedding)
    removed.is_active = False
    db.delete(embedding)
    db.commit()

    return removed


# ---------------------------------------------------------------------------
# Get active embeddings for facial recognition - CAMERA SERVICE ONLY
# ---------------------------------------------------------------------------

@router.get(
    "/face-embeddings/recognition",
    response_model=list[FaceEmbeddingVectorRead],
)
def get_recognition_embeddings(
    db: Session = Depends(get_db),
    camera_service=Depends(require_camera_service),
):
    """Return active embeddings belonging to active drivers.

    Intended exclusively for the authenticated facial recognition service.
    """

    query = (
        select(FaceEmbedding)
        .join(Driver, FaceEmbedding.driver_id == Driver.driver_id)
        .where(
            FaceEmbedding.is_active.is_(True),
            Driver.is_active.is_(True),
        )
        .order_by(FaceEmbedding.driver_id)
    )

    return db.execute(query).scalars().all()


# ---------------------------------------------------------------------------
# Enroll a driver's face from photos (Admin dashboard)
# ---------------------------------------------------------------------------

MAX_PHOTOS = 10
MAX_PHOTO_BYTES = 5 * 1024 * 1024        # 5 MB per photo


class PhotoResult(BaseModel):
    filename: str
    saved: bool
    reason: str | None = None            # why a photo was not used
    embedding_id: uuid.UUID | None = None


class PhotoEnrollmentResult(BaseModel):
    driver_id: uuid.UUID
    saved: int
    rejected: int
    active_samples: int                  # the driver's active face samples now
    face_consent_at: datetime | None
    results: list[PhotoResult]


@router.post(
    "/drivers/{driver_id}/face-embeddings/photos",
    response_model=PhotoEnrollmentResult,
)
def enroll_face_from_photos(
    driver_id: uuid.UUID,
    photos: list[UploadFile] = File(..., description="1 to 10 photos (JPG/PNG) of the driver"),
    consent: bool = Form(..., description="The driver agreed to have their face data stored"),
    db: Session = Depends(get_db),
    current_user=Depends(require_admin),
):
    """Checks each photo, turns the face into an embedding and saves it.

    Each photo must show exactly one clear face. A face that matches ANOTHER
    driver is refused, so the wrong person is never enrolled. The photos
    themselves are never stored, only the 128 numbers."""

    driver = db.get(Driver, driver_id)
    if driver is None:
        raise HTTPException(status_code=404, detail="Driver not found")
    if not driver.is_active:
        raise HTTPException(status_code=400,
                            detail="Cannot enroll the face of an inactive driver")
    if not consent:
        raise HTTPException(status_code=422,
                            detail="The driver's consent is required before storing face data")
    if len(photos) > MAX_PHOTOS:
        raise HTTPException(status_code=422,
                            detail=f"At most {MAX_PHOTOS} photos at a time")

    # Active embeddings of every OTHER active driver, to catch a wrong person
    others = db.execute(
        select(FaceEmbedding.driver_id, Driver.full_name, FaceEmbedding.embedding)
        .join(Driver, Driver.driver_id == FaceEmbedding.driver_id)
        .where(FaceEmbedding.is_active.is_(True),
               Driver.is_active.is_(True),
               FaceEmbedding.driver_id != driver_id)
    ).all()

    results, new_rows = [], []
    for photo in photos:
        name = photo.filename or "photo"
        data = photo.file.read(MAX_PHOTO_BYTES + 1)
        if len(data) > MAX_PHOTO_BYTES:
            results.append(PhotoResult(filename=name, saved=False,
                                       reason="larger than 5 MB"))
            continue

        embedding, reason = photo_to_embedding(data)
        if reason is None:
            match = find_other_driver_match(embedding, others)
            if match is not None:
                reason = (f"looks like another driver ({match[0]}, "
                          f"similarity {match[1]:.2f}) - not saved")
        if reason is not None:
            results.append(PhotoResult(filename=name, saved=False, reason=reason))
            continue

        row = FaceEmbedding(
            driver_id=driver_id,
            embedding=embedding.tolist(),
            model_name="OpenCV SFace",
            capture_method="photo_upload",
        )
        db.add(row)
        new_rows.append(row)
        results.append(PhotoResult(filename=name, saved=True))

    if new_rows and driver.face_consent_at is None:
        driver.face_consent_at = datetime.now(timezone.utc)
    db.commit()

    # Fill in the ids of the saved samples
    saved_iter = iter(new_rows)
    for result in results:
        if result.saved:
            row = next(saved_iter)
            db.refresh(row)
            result.embedding_id = row.embedding_id

    active = db.execute(
        select(func.count()).where(FaceEmbedding.driver_id == driver_id,
                                   FaceEmbedding.is_active.is_(True))
    ).scalar_one()

    return PhotoEnrollmentResult(
        driver_id=driver_id,
        saved=len(new_rows),
        rejected=len(results) - len(new_rows),
        active_samples=active,
        face_consent_at=driver.face_consent_at,
        results=results,
    )