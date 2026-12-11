"""The connection to PostgreSQL.

engine        = the connection to the database (one for the whole program)
SessionLocal  = makes a "database session": a short conversation with the
                database in which we read/write rows, then commit or roll back
Base          = the parent class of every table in models.py
"""

import time

from sqlalchemy import create_engine, event, exc
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from backend.app.config import settings

engine = create_engine(
    settings.sqlalchemy_url,
    pool_size=10,         # keep up to 10 connections open: opening a new one to Neon
    max_overflow=10,      # takes about a second (the camera and every tab use the API at once)
)

# Neon sleeps when idle and then closes its connections, so a connection that
# rested in the pool must be tested before it is used. Testing it costs one trip
# to Neon, so we only test connections that rested longer than 30 seconds (the
# old pool_pre_ping=True tested EVERY request, which made every request slower).
CHECK_IF_IDLE_SECONDS = 30


@event.listens_for(engine, "checkin")
def _remember_return_time(dbapi_connection, record):
    record.info["returned_at"] = time.monotonic()


@event.listens_for(engine, "checkout")
def _test_rested_connection(dbapi_connection, record, proxy):
    returned = record.info.get("returned_at")
    if returned is None or time.monotonic() - returned < CHECK_IF_IDLE_SECONDS:
        return
    try:
        cursor = dbapi_connection.cursor()
        cursor.execute("SELECT 1")
        cursor.close()
        dbapi_connection.rollback()
    except Exception:
        # dead connection: the pool throws it away and opens a new one
        raise exc.DisconnectionError()

SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


def get_db():
    """Gives one database session and always closes it afterwards.
    FastAPI will use this later for every request."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()