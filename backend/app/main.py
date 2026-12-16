"""FastAPI backend for the Driver Monitoring System.

Run from the project root, with the venv active:
    uvicorn backend.app.main:app --reload

Then open in the browser:
    http://127.0.0.1:8000/docs
"""

import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Depends
from sqlalchemy import text

from backend.app import changes, live_camera
from backend.app.database import engine
from backend.app.routers import (
    alerts,
    auth,
    camera_control,
    cars,
    dashboard,
    deletion,
    documents,
    emergencies,
    drivers,
    face_embeddings,
    me,
    photos,
    scores,
    sessions,
    users,
)
from backend.app.routers.auth import require_authenticated_user


@asynccontextmanager
async def lifespan(app):
    """At start: load MediaPipe / YOLOv8s / SFace in the background, so the first
    Start in My dashboard is quick. DMS_PRELOAD_MODELS=0 skips it (the tests)."""
    if os.environ.get("DMS_PRELOAD_MODELS", "1") != "0":
        live_camera.preload_models()
    yield


app = FastAPI(
    lifespan=lifespan,
    title="Driver Monitoring System API",
    description="Backend for drivers, face enrollment, sessions and behavior events.",
    version="0.3.0",
)


# ---------------------------------------------------------------------------
# Register API routers
# ---------------------------------------------------------------------------

app.include_router(auth.router)
app.include_router(drivers.router)
app.include_router(camera_control.router)   # before sessions: /sessions/review is not a session id
app.include_router(deletion.router)
app.include_router(emergencies.router)
app.include_router(sessions.router)
app.include_router(face_embeddings.router)
app.include_router(dashboard.router)
app.include_router(users.router)
app.include_router(me.router)
app.include_router(photos.router)            # /me/photo: every account's picture
app.include_router(cars.router)              # /cars and /me/cars
app.include_router(documents.router)         # licence and national ID
app.include_router(alerts.router)            # GET /alerts
app.include_router(scores.router)
app.include_router(changes.router)        # GET /changes: what changed (for the dashboard)
app.include_router(live_camera.router)    # /ws/camera: the camera in My dashboard



# ---------------------------------------------------------------------------
# General endpoints
# ---------------------------------------------------------------------------

@app.get("/", tags=["General"])
def root():
    """A simple welcome message: proves the server is running."""
    return {
        "message": "Driver Monitoring System API is running",
        "docs": "/docs",
    }


@app.get("/health", tags=["General"])
def health():
    """Is the API alive? (does not touch the database)."""
    return {"status": "ok"}


@app.get("/health/db", tags=["General"])
def health_db(
    current_user=Depends(require_authenticated_user),
):
    """Check database connectivity, tables and current Alembic migration.

    Requires an authenticated user because it exposes database metadata.
    """

    try:
        with engine.connect() as conn:
            database = conn.execute(
                text("SELECT current_database()")
            ).scalar()

            tables = conn.execute(
                text(
                    "SELECT table_name FROM information_schema.tables "
                    "WHERE table_schema = 'public' ORDER BY table_name"
                )
            ).scalars().all()

            migration = None

            if "alembic_version" in tables:
                migration = conn.execute(
                    text("SELECT version_num FROM alembic_version")
                ).scalar()

    except Exception as e:
        raise HTTPException(
            status_code=503,
            detail=f"Database not reachable: {type(e).__name__}",
        )

    return {
        "status": "ok",
        "database": database,
        "tables": tables,
        "alembic_migration": migration,
    }