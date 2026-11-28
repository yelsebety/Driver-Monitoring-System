"""The connection to PostgreSQL.

engine        = the connection to the database (one for the whole program)
SessionLocal  = makes a "database session": a short conversation with the
                database in which we read/write rows, then commit or roll back
Base          = the parent class of every table in models.py
"""

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from backend.app.config import settings

engine = create_engine(
    settings.sqlalchemy_url,
    pool_pre_ping=True,   # Neon sleeps when idle: test the connection before using it
)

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