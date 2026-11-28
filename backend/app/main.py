"""FastAPI backend for the Driver Monitoring System.

Run from the project root, with the venv active:
    uvicorn backend.app.main:app --reload

Then open in the browser:
    http://127.0.0.1:8000/docs      <- interactive page to try every endpoint

This first version has no driver/session endpoints yet. It only checks that
the server runs and that it can reach the database.
"""

from fastapi import FastAPI, HTTPException
from sqlalchemy import text

from backend.app.database import engine

app = FastAPI(
    title="Driver Monitoring System API",
    description="Backend for drivers, face enrollment, sessions and behavior events.",
    version="0.1.0",
)


@app.get("/", tags=["General"])
def root():
    """A simple welcome message: proves the server is running."""
    return {
        "message": "Driver Monitoring System API is running",
        "docs": "/docs",
    }


@app.get("/health", tags=["General"])
def health():
    """Is the API alive? (does not touch the database)"""
    return {"status": "ok"}


@app.get("/health/db", tags=["General"])
def health_db():
    """Can the API reach the database? Also shows the tables and the
    current Alembic migration, so you can see the database is up to date."""
    try:
        with engine.connect() as conn:
            database = conn.execute(text("SELECT current_database()")).scalar()
            tables = conn.execute(text(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema = 'public' ORDER BY table_name"
            )).scalars().all()
            migration = None
            if "alembic_version" in tables:
                migration = conn.execute(
                    text("SELECT version_num FROM alembic_version")
                ).scalar()
    except Exception as e:
        # 503 = "service unavailable": the API works, but the database does not answer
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