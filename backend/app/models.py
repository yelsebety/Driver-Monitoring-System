"""SQLAlchemy models matching the existing Neon PostgreSQL schema."""

import uuid
from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    Sequence,
    String,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, deferred, mapped_column, relationship
from pgvector.sqlalchemy import Vector

from backend.app.database import Base


# ---------------------------------------------------------
# 1. DRIVERS
# ---------------------------------------------------------
class Driver(Base):
    __tablename__ = "drivers"

    driver_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=func.gen_random_uuid(),
    )

    full_name: Mapped[str] = mapped_column(String(100), nullable=False)
    email: Mapped[str | None] = mapped_column(String(255), unique=True)

    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="true"
    )

    # When the driver agreed to have their face data stored (None = not asked yet)
    face_consent_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # This driver's own detection settings (e.g. a lower eye threshold for
    # naturally narrow eyes). Only the values the admin changed are stored;
    # None / a missing key = the value from config.yaml. See driver_settings.py.
    detection_settings: Mapped[dict | None] = mapped_column(JSONB, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    face_embeddings: Mapped[list["FaceEmbedding"]] = relationship(
        back_populates="driver",
        cascade="all, delete-orphan",
    )

    sessions: Mapped[list["MonitoringSession"]] = relationship(
        back_populates="driver",
        foreign_keys="MonitoringSession.driver_id"
    )

    def __repr__(self):
        return f"<Driver {self.full_name} ({self.driver_id})>"


# ---------------------------------------------------------
# 2. FACE EMBEDDINGS
# ---------------------------------------------------------
class FaceEmbedding(Base):
    __tablename__ = "face_embeddings"

    embedding_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=func.gen_random_uuid(),
    )

    driver_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("drivers.driver_id", ondelete="CASCADE"),
        nullable=False,
    )

    embedding: Mapped[list[float]] = mapped_column(
        Vector(128), nullable=False
    )

    model_name: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
        server_default="OpenCV SFace",
    )

    capture_method: Mapped[str] = mapped_column(
        String(20), nullable=False
    )

    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="true"
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    driver: Mapped["Driver"] = relationship(
        back_populates="face_embeddings"
    )

    __table_args__ = (
        CheckConstraint(
            "capture_method IN ('photo_upload', 'live_scan')",
            name="face_embeddings_capture_method_check",
        ),
        Index("idx_face_embeddings_driver", "driver_id"),
    )


# ---------------------------------------------------------
# 3. SESSIONS
# ---------------------------------------------------------
# Session codes (S01, S02, ...) are numbered by this database counter, so every
# camera gets the next number, even two cameras at the same moment.
# Created by migration 3a7c9e5d2b10; declared here so tests can create it too.
session_code_seq = Sequence("session_code_seq", metadata=Base.metadata)


class MonitoringSession(Base):
    __tablename__ = "sessions"

    session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=func.gen_random_uuid(),
    )

    session_code: Mapped[str] = mapped_column(
        String(50), unique=True, nullable=False
    )

    driver_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("drivers.driver_id", ondelete="SET NULL"),
    )

    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    ended_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )

    duration_seconds: Mapped[int | None] = mapped_column(Integer)

    status: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default="running"
    )

    termination_reason: Mapped[str | None] = mapped_column(String(100))

    # Who drove: 'recognized' by face, confirmed 'manual'ly, or 'unknown'.
    # An unknown session has no driver_id, so it never mixes into a driver's history.
    identity_status: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default="unknown"
    )

    # How similar the face was to the enrolled driver (SFace cosine score)
    recognition_score: Mapped[float | None] = mapped_column(Float)

    # Sessions a driver started from "My dashboard" (identity_status 'login'):
    # does the face match the logged-in driver?
    #   pending      still checking
    #   verified     the face is the logged-in driver
    #   mismatch     the face is ANOTHER enrolled driver (observed_driver_id)
    #   not_verified no enrolled driver matched (stranger, no photos, bad light)
    #   reviewed     an admin checked it and decided who drove
    # Only mismatch / not_verified sessions are left out of scores, until reviewed.
    verification_status: Mapped[str | None] = mapped_column(String(20))

    observed_driver_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("drivers.driver_id", ondelete="SET NULL"),
    )

    # The car the driver chose at Start (None: older sessions, the camera program)
    car_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("cars.car_id", ondelete="SET NULL"),
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    driver: Mapped["Driver | None"] = relationship(
        back_populates="sessions", foreign_keys=[driver_id]
    )

    # loaded in the same query as the session (one LEFT JOIN, no extra request)
    car: Mapped["Car | None"] = relationship(lazy="joined")

    @property
    def car_label(self) -> str | None:
        return self.car.label if self.car is not None else None

    events: Mapped[list["BehaviorEvent"]] = relationship(
        back_populates="session",
        cascade="all, delete-orphan",
    )

    __table_args__ = (
        CheckConstraint(
            "status IN ('running', 'completed', 'interrupted')",
            name="valid_session_status",
        ),
        CheckConstraint(
            "duration_seconds IS NULL OR duration_seconds >= 0",
            name="valid_duration",
        ),
        CheckConstraint(
            "ended_at IS NULL OR ended_at >= started_at",
            name="valid_session_times",
        ),
        CheckConstraint(
            "identity_status IN ('recognized', 'unknown', 'manual', 'login')",
            name="valid_identity_status",
        ),
        CheckConstraint(
            "termination_reason IS NULL OR termination_reason IN "
            "('manual_stop', 'face_missing_timeout', 'camera_failure', "
            "'system_interruption', 'driver_changed', 'other')",
            name="valid_termination_reason",
        ),
        CheckConstraint(
            "verification_status IS NULL OR verification_status IN "
            "('pending', 'verified', 'mismatch', 'not_verified', 'reviewed')",
            name="valid_verification_status",
        ),
        CheckConstraint(
            "recognition_score IS NULL OR recognition_score BETWEEN -1 AND 1",
            name="valid_recognition_score",
        ),
        Index("idx_sessions_driver_started", "driver_id", "started_at"),
        Index("idx_sessions_car", "car_id"),
    )


# ---------------------------------------------------------
# 4. BEHAVIOR EVENTS
# ---------------------------------------------------------
class BehaviorEvent(Base):
    __tablename__ = "behavior_events"

    event_id: Mapped[int] = mapped_column(
        BigInteger, primary_key=True, autoincrement=True
    )

    session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("sessions.session_id", ondelete="CASCADE"),
        nullable=False,
    )

    timestamp: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    behavior: Mapped[str] = mapped_column(
        String(50), nullable=False
    )

    ear: Mapped[float | None] = mapped_column(Float)
    head_pose: Mapped[str | None] = mapped_column(String(50))
    confidence: Mapped[float | None] = mapped_column(Float)

    alert_triggered: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false"
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    session: Mapped["MonitoringSession"] = relationship(
        back_populates="events"
    )

    __table_args__ = (
        CheckConstraint(
            "behavior IN ('Normal', 'Drowsy', 'Distracted', "
            "'Using Phone', 'Eating', 'Drinking')",
            name="valid_behavior_label",
        ),
        CheckConstraint(
            "confidence IS NULL OR confidence BETWEEN 0 AND 1",
            name="valid_behavior_confidence",
        ),
        Index(
            "idx_behavior_events_session_timestamp",
            "session_id",
            "timestamp",
        ),
    )


# ---------------------------------------------------------
# 5. USERS
# ---------------------------------------------------------
class User(Base):
    __tablename__ = "users"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=func.gen_random_uuid(),
    )

    full_name: Mapped[str] = mapped_column(
        String(100), nullable=False
    )

    email: Mapped[str] = mapped_column(
        String(255), unique=True, nullable=False
    )

    password_hash: Mapped[str] = mapped_column(
        Text, nullable=False
    )

    role: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default="observer"
    )

    # Only for role 'driver': the driver profile this login belongs to
    driver_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("drivers.driver_id", ondelete="RESTRICT"),
        unique=True,
        nullable=True,
    )

    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="true"
    )

    # The account's picture (a small square JPEG, about 10 KB), shown at the top
    # of the dashboard. deferred: only loaded when the picture itself is asked for.
    photo: Mapped[bytes | None] = deferred(mapped_column(LargeBinary, nullable=True))
    photo_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    @property
    def has_photo(self) -> bool:
        return self.photo_updated_at is not None

    __table_args__ = (
        CheckConstraint(
            "role IN ('admin', 'observer', 'driver')",
            name="valid_user_role",
        ),
        # A driver login must point to a driver; admins and observers must not
        CheckConstraint(
            "(role = 'driver' AND driver_id IS NOT NULL) OR "
            "(role <> 'driver' AND driver_id IS NULL)",
            name="valid_user_driver_link",
        ),
        Index("idx_users_email", "email"),
    )

# ---------------------------------------------------------
# 6. EMERGENCIES (SOS button, S key, "driver not responding")
# ---------------------------------------------------------
class Emergency(Base):
    """A call for help. The system never calls emergency numbers itself: the
    admin / observer sees the alarm on the dashboard and makes the call."""

    __tablename__ = "emergencies"

    emergency_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=func.gen_random_uuid(),
    )

    session_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("sessions.session_id", ondelete="SET NULL"),
    )

    driver_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("drivers.driver_id", ondelete="SET NULL"),
    )

    # accident / medical / robbery / fire / sos / not_responding
    kind: Mapped[str] = mapped_column(String(20), nullable=False)

    # driver_button (My dashboard) / camera_key (S key) / automatic (not responding)
    source: Mapped[str] = mapped_column(String(20), nullable=False)

    # true: no sound or message in the car (e.g. a robbery)
    silent: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")

    # open -> acknowledged (someone is handling it) -> resolved
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="open")

    details: Mapped[str | None] = mapped_column(Text)
    note: Mapped[str | None] = mapped_column(Text)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    acknowledged_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.user_id", ondelete="SET NULL"),
    )

    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint(
            "kind IN ('accident', 'medical', 'robbery', 'fire', 'sos', 'not_responding')",
            name="valid_emergency_kind",
        ),
        CheckConstraint(
            "source IN ('driver_button', 'camera_key', 'automatic')",
            name="valid_emergency_source",
        ),
        CheckConstraint(
            "status IN ('open', 'acknowledged', 'resolved')",
            name="valid_emergency_status",
        ),
        Index("idx_emergencies_status_created", "status", "created_at"),
    )



# ---------------------------------------------------------
# 7. CARS and which drivers may drive them
# ---------------------------------------------------------
class Car(Base):
    """A car of the fleet. The admin assigns drivers to it; a driver picks one of
    their cars before pressing Start, and the session remembers the car."""

    __tablename__ = "cars"

    car_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=func.gen_random_uuid(),
    )

    name: Mapped[str] = mapped_column(String(100), nullable=False)        # "Car 1", "Blue van"
    plate_number: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    model: Mapped[str | None] = mapped_column(String(100))                 # "Toyota Corolla 2022"

    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    assignments: Mapped[list["CarAssignment"]] = relationship(
        back_populates="car", cascade="all, delete-orphan"
    )

    @property
    def label(self) -> str:
        """How the car is shown everywhere: "Car 1 (ABC 123)"."""
        return f"{self.name} ({self.plate_number})"

    def __repr__(self):
        return f"<Car {self.label}>"


class CarAssignment(Base):
    """Driver X may drive car Y. A driver can have several cars, a car several drivers."""

    __tablename__ = "car_assignments"

    car_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("cars.car_id", ondelete="CASCADE"), primary_key=True
    )
    driver_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("drivers.driver_id", ondelete="CASCADE"), primary_key=True
    )
    assigned_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    car: Mapped["Car"] = relationship(back_populates="assignments")

    __table_args__ = (
        Index("idx_car_assignments_driver", "driver_id"),
    )



# ---------------------------------------------------------
# 8. THE DRIVER'S DOCUMENTS: driving licence and national ID
# ---------------------------------------------------------
class DriverDocument(Base):
    """One document of a driver: the driver uploads it, the admin approves it.

    The number and the photo are stored ENCRYPTED (backend/app/crypto.py): a copy
    of the database alone shows neither. number_masked ("2990******0021") is what
    observers see; only the admin can see the full number and the photo, and every
    time they do it is written in document_access_log.
    One row per driver and kind: a new upload replaces the old one."""

    __tablename__ = "driver_documents"

    document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    driver_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("drivers.driver_id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(20), nullable=False)        # licence / national_id

    number_encrypted: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    number_masked: Mapped[str] = mapped_column(String(40), nullable=False)
    expires_on: Mapped[date | None] = mapped_column(Date)                 # licence only

    photo_encrypted: Mapped[bytes] = deferred(mapped_column(LargeBinary, nullable=False))

    # pending -> approved / rejected (by an admin)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="pending")
    reject_reason: Mapped[str | None] = mapped_column(Text)

    uploaded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.user_id", ondelete="SET NULL")
    )

    __table_args__ = (
        CheckConstraint("kind IN ('licence', 'national_id')", name="valid_document_kind"),
        CheckConstraint("status IN ('pending', 'approved', 'rejected')", name="valid_document_status"),
        CheckConstraint("kind = 'national_id' OR expires_on IS NOT NULL", name="licence_has_expiry"),
        Index("uq_driver_documents_driver_kind", "driver_id", "kind", unique=True),
    )


class DocumentAccess(Base):
    """Who looked at / decided on a document, and when (the admin can read it)."""

    __tablename__ = "document_access_log"

    log_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    driver_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("drivers.driver_id", ondelete="CASCADE")
    )
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    # upload / view_number / view_photo / approve / reject
    action: Mapped[str] = mapped_column(String(20), nullable=False)
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.user_id", ondelete="SET NULL")
    )
    at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint("action IN ('upload', 'view_number', 'view_photo', 'approve', 'reject')",
                        name="valid_document_action"),
        Index("idx_document_access_at", "at"),
    )
