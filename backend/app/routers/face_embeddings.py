
"""Face embedding endpoints: register, list, deactivate and retrieve embeddings."""

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.database import get_db
from backend.app.models import Driver, FaceEmbedding
from backend.app.schemas import (
    FaceEmbeddingCreate,
    FaceEmbeddingRead,
    FaceEmbeddingVectorRead,
)
from backend.app.routers.auth import require_admin, require_camera_service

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
# Deactivate a face embedding - ADMIN ONLY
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
    """Deactivate an embedding without permanently deleting it."""

    embedding = db.get(FaceEmbedding, embedding_id)

    if embedding is None:
        raise HTTPException(
            status_code=404,
            detail="Face embedding not found",
        )

    if embedding.is_active:
        embedding.is_active = False
        db.commit()
        db.refresh(embedding)

    return embedding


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
