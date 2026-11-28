"""The database tables, written as Python classes (SQLAlchemy ORM).

    drivers ──< face_embeddings      one driver has many face samples
    drivers ──< sessions ──< behavior_events
                                     one driver has many sessions,
                                     one session has many events
    users                            admin / viewer logins (used later)

Each class = one table. Each attribute = one column.
"""

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    REAL,
    String,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.database import Base

# Allowed values, kept in one place so Python and the database agree
BEHAVIORS = ("Normal", "Drowsy", "Distracted", "Using Phone", "Eating", "Drinking")
ENROLLMENT_STATUSES = ("not_enrolled", "enrolled", "disabled")
SESSION_STATUSES = ("active", "completed", "interrupted")
IDENTITY_STATUSES = ("recognized", "unknown", "manual")
TERMINATION_REASONS = (
    "manual_stop",
    "face_missing_timeout",   # the existing 10-second auto-shutdown
    "camera_failure",
    "system_interruption",
    "other",
)
ROLES = ("admin", "viewer")

EMBEDDING_SIZE = 128          # SFace produces 128 numbers per face


def _in(column: str, values: tuple) -> str:
    """Builds the SQL text:  column IN ('a', 'b', ...)"""
    return f"{column} IN (" + ", ".join(f"'{v}'" for v in values) + ")"


# ---------------------------------------------------------------------------
# 1. DRIVERS
# ---------------------------------------------------------------------------
class Driver(Base):
    __tablename__ = "drivers"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True,
                                          default=uuid.uuid4)
    full_name: Mapped[str] = mapped_column(String(100))
    email: Mapped[str | None] = mapped_column(String(255), unique=True)
    phone: Mapped[str | None] = mapped_column(String(30))
    # Soft delete: a deactivated driver keeps all their sessions
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    enrollment_status: Mapped[str] = mapped_column(
        String(20), default="not_enrolled", server_default="not_enrolled")
    # When the driver agreed to have their face data stored (None = no consent yet)
    face_consent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),
                                                 server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),
                                                 server_default=func.now(),
                                                 onupdate=func.now())

    face_embeddings: Mapped[list["FaceEmbedding"]] = relationship(back_populates="driver")
    sessions: Mapped[list["MonitoringSession"]] = relationship(back_populates="driver")

    __table_args__ = (
        CheckConstraint(_in("enrollment_status", ENROLLMENT_STATUSES),
                        name="ck_drivers_enrollment_status"),
    )

    def __repr__(self) -> str:
        return f"<Driver {self.full_name} ({self.id})>"


# ---------------------------------------------------------------------------
# 2. FACE EMBEDDINGS  (numbers only - no photos are ever stored)
# ---------------------------------------------------------------------------
class FaceEmbedding(Base):
    __tablename__ = "face_embeddings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # ondelete=CASCADE: deleting a driver's biometric data is one clean operation
    driver_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("drivers.id", ondelete="CASCADE"), index=True)
    embedding: Mapped[list[float]] = mapped_column(ARRAY(REAL))
    model_version: Mapped[str] = mapped_column(String(50),
                                               default="sface_2021dec",
                                               server_default="sface_2021dec")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),
                                                 server_default=func.now())

    driver: Mapped["Driver"] = relationship(back_populates="face_embeddings")

    __table_args__ = (
        CheckConstraint(f"array_length(embedding, 1) = {EMBEDDING_SIZE}",
                        name="ck_face_embeddings_size"),
    )


# ---------------------------------------------------------------------------
# 3. SESSIONS  (one monitoring run, from start to stop)
#    Named MonitoringSession in Python so it is not confused with a
#    *database* session (SessionLocal).
# ---------------------------------------------------------------------------
class MonitoringSession(Base):
    __tablename__ = "sessions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True,
                                          default=uuid.uuid4)
    # NULL only when the driver was NOT recognized (identity_status = 'unknown'),
    # so an unknown person never ends up in a registered driver's history
    driver_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("drivers.id", ondelete="RESTRICT"), index=True)
    identity_status: Mapped[str] = mapped_column(String(20))
    recognition_score: Mapped[float | None] = mapped_column(Float)   # cosine similarity
    # Old CSV name such as "S21", so existing recordings can be imported
    legacy_code: Mapped[str | None] = mapped_column(String(20), unique=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duration_seconds: Mapped[float | None] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(20), default="active",
                                        server_default="active")
    termination_reason: Mapped[str | None] = mapped_column(String(30))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),
                                                 server_default=func.now())

    driver: Mapped["Driver | None"] = relationship(back_populates="sessions")
    events: Mapped[list["BehaviorEvent"]] = relationship(back_populates="session")

    __table_args__ = (
        CheckConstraint(_in("identity_status", IDENTITY_STATUSES),
                        name="ck_sessions_identity_status"),
        CheckConstraint(_in("status", SESSION_STATUSES),
                        name="ck_sessions_status"),
        CheckConstraint(f"termination_reason IS NULL OR "
                        f"{_in('termination_reason', TERMINATION_REASONS)}",
                        name="ck_sessions_termination_reason"),
        # A recognized or manually confirmed session MUST have a driver
        CheckConstraint("identity_status = 'unknown' OR driver_id IS NOT NULL",
                        name="ck_sessions_driver_required"),
        Index("ix_sessions_driver_started", "driver_id", "started_at"),
    )


# ---------------------------------------------------------------------------
# 4. BEHAVIOR EVENTS  (the same columns as the CSV files)
# ---------------------------------------------------------------------------
class BehaviorEvent(Base):
    __tablename__ = "behavior_events"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("sessions.id", ondelete="CASCADE"))
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    behavior: Mapped[str] = mapped_column(String(20))
    ear: Mapped[float | None] = mapped_column(Float)          # empty when no face
    head_pose: Mapped[str | None] = mapped_column(String(20))
    confidence: Mapped[float] = mapped_column(Float)
    alert_triggered: Mapped[bool] = mapped_column(Boolean)

    session: Mapped["MonitoringSession"] = relationship(back_populates="events")

    __table_args__ = (
        CheckConstraint(_in("behavior", BEHAVIORS), name="ck_behavior_events_behavior"),
        CheckConstraint("confidence >= 0 AND confidence <= 1",
                        name="ck_behavior_events_confidence"),
        Index("ix_behavior_events_session_time", "session_id", "timestamp"),
    )


# ---------------------------------------------------------------------------
# 5. USERS  (admin / viewer logins - used in the authentication phase)
# ---------------------------------------------------------------------------
class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True,
                                          default=uuid.uuid4)
    username: Mapped[str] = mapped_column(String(50), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))   # never the real password
    role: Mapped[str] = mapped_column(String(10), default="viewer",
                                      server_default="viewer")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),
                                                 server_default=func.now())

    __table_args__ = (
        CheckConstraint(_in("role", ROLES), name="ck_users_role"),
    )