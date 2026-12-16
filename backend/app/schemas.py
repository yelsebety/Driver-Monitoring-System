"""Pydantic schemas: the shape of the JSON the API accepts and returns.

models.py   = what is stored in the DATABASE (tables)
schemas.py  = what travels over the API (requests and responses)

Keeping them separate means we choose exactly what the outside world can send
and see. For example, a driver's face embeddings are never part of a driver
response.
"""

import uuid
from datetime import datetime
from typing import Literal
import math
from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    field_validator,
)


def _clean_email(value):
    """'' or '   ' -> None, and 'Ali@Mail.com ' -> 'ali@mail.com'."""
    if value is None:
        return None
    value = str(value).strip().lower()
    return value or None


# ---------------------------------------------------------------------------
# Drivers
# ---------------------------------------------------------------------------
class DriverCreate(BaseModel):
    """What the client sends to CREATE a driver (POST /drivers)."""
    full_name: str = Field(min_length=2, max_length=100, examples=["Ali Ahmed"])
    email: EmailStr | None = Field(default=None, examples=["ali@example.com"])

    @field_validator("full_name")
    @classmethod
    def strip_name(cls, v: str) -> str:
        v = " ".join(v.split())          # removes extra spaces
        if len(v) < 2:
            raise ValueError("full_name must have at least 2 characters")
        return v

    @field_validator("email", mode="before")
    @classmethod
    def clean_email(cls, v):
        return _clean_email(v)


class DriverUpdate(BaseModel):
    """What the client sends to EDIT a driver (PUT /drivers/{id}).
    Every field is optional: only the fields you send are changed."""
    full_name: str | None = Field(default=None, min_length=2, max_length=100)
    email: EmailStr | None = None
    is_active: bool | None = None

    @field_validator("full_name")
    @classmethod
    def strip_name(cls, v: str | None) -> str | None:
        if v is None:
            return v
        v = " ".join(v.split())
        if len(v) < 2:
            raise ValueError("full_name must have at least 2 characters")
        return v

    @field_validator("email", mode="before")
    @classmethod
    def clean_email(cls, v):
        return _clean_email(v)


class DriverRead(BaseModel):
    """What the API sends BACK for a driver. No biometric data in here."""
    model_config = ConfigDict(from_attributes=True)   # read from SQLAlchemy objects

    driver_id: uuid.UUID
    full_name: str
    email: str | None
    is_active: bool
    face_consent_at: datetime | None = None    # when the driver agreed to face storage
    created_at: datetime
    updated_at: datetime

# ---------------------------------------------------------------------------
# Sessions and behavior events
# ---------------------------------------------------------------------------
# Timestamps must include the time zone (e.g. "2026-11-29T22:30:00+02:00"),
# so a time from Cairo is never mistaken for UTC.

Behavior = Literal["Normal", "Drowsy", "Distracted", "Using Phone", "Eating", "Drinking"]
IdentityStatus = Literal["recognized", "unknown", "manual", "login"]
TerminationReason = Literal[
    "manual_stop", "face_missing_timeout", "camera_failure", "system_interruption",
    "driver_changed", "other"
]
VerificationStatus = Literal["pending", "verified", "mismatch", "not_verified", "reviewed"]

MAX_EVENTS_PER_BATCH = 500


class SessionStart(BaseModel):
    """What the camera program sends to START a session (POST /sessions/start)."""
    identity_status: IdentityStatus = Field(
        description="'login' (the driver pressed Start in My dashboard), 'recognized' by face, "
                    "'manual' (a person chose the driver) or 'unknown'")
    driver_id: uuid.UUID | None = Field(
        default=None, description="Required unless identity_status is 'unknown'")
    recognition_score: float | None = Field(default=None, ge=-1, le=1)
    started_at: AwareDatetime | None = Field(
        default=None, description="Leave empty to use the server's current time")
    session_code: str | None = Field(
        default=None, pattern=r"^S\d{2,4}$", examples=["S22"],
        description="Leave EMPTY: the database gives the next code (S36, S37, ...) "
                    "and the camera names its CSV backup after it. Only the CSV "
                    "import script sends a code (the old file's code, if still free).")


class SessionStop(BaseModel):
    """What the camera program sends to STOP a session (POST /sessions/{id}/stop)."""
    termination_reason: TerminationReason
    ended_at: AwareDatetime | None = Field(
        default=None, description="Leave empty to use the server's current time")

class ManualIdentityAssign(BaseModel):
    """Admin request to manually assign a driver to an existing session."""
    driver_id: uuid.UUID


class EventIn(BaseModel):
    """One behavior event: the same information as one CSV row."""
    timestamp: AwareDatetime
    behavior: Behavior
    ear: float | None = Field(default=None, ge=0)
    head_pose: str | None = Field(default=None, max_length=50)
    confidence: float | None = Field(default=None, ge=0, le=1)
    alert_triggered: bool = False


class EventBatch(BaseModel):
    """Several events sent together (POST /sessions/{id}/events)."""
    events: list[EventIn] = Field(min_length=1, max_length=MAX_EVENTS_PER_BATCH)


class EventBatchResult(BaseModel):
    session_id: uuid.UUID
    inserted: int


class EventRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    event_id: int
    timestamp: datetime
    behavior: str
    ear: float | None
    head_pose: str | None
    confidence: float | None
    alert_triggered: bool


class SessionRead(BaseModel):
    """A session as the API returns it."""
    model_config = ConfigDict(from_attributes=True)

    session_id: uuid.UUID
    session_code: str
    driver_id: uuid.UUID | None
    identity_status: str
    recognition_score: float | None
    started_at: datetime
    ended_at: datetime | None
    duration_seconds: int | None
    status: str
    termination_reason: str | None
    verification_status: str | None = None     # only for sessions started with a login
    observed_driver_id: uuid.UUID | None = None
    car_id: uuid.UUID | None = None            # the car chosen at Start (older sessions: none)
    car_label: str | None = None               # "Car 1 (ABC 123)"


class SessionDetail(SessionRead):
    """One session plus a short summary of its events (GET /sessions/{id})."""
    driver_name: str | None = None
    event_count: int = 0
    alert_count: int = 0
    behavior_counts: dict[str, int] = {}

# ---------------------------------------------------------------------------
# Driver statistics (for the driver dashboard)
# ---------------------------------------------------------------------------
class SessionSummary(SessionRead):
    """One session with its event counts."""
    event_count: int = 0
    alert_count: int = 0
    behavior_counts: dict[str, int] = {}
    score: float | None = None            # 0-100 driving score (see scoring.py); None = too short / running


class ScoreSummary(BaseModel):
    """A driver's score: the mean of their session scores with a 95% confidence interval."""
    scored_sessions: int = 0
    mean: float | None = None
    sd: float | None = None
    ci_low: float | None = None
    ci_high: float | None = None
    trend: float | None = None            # last 3 sessions minus the 3 before (scoring.score_trend)


class DriverStatistics(BaseModel):
    """Everything a driver's dashboard needs, in one request."""
    driver_id: uuid.UUID
    full_name: str
    is_active: bool
    total_sessions: int
    completed_sessions: int
    total_driving_seconds: int
    last_session_at: datetime | None
    total_events: int
    total_alerts: int
    behavior_counts: dict[str, int]
    score: ScoreSummary = ScoreSummary()
    sessions: list[SessionSummary]        # newest first


class ScoreRules(BaseModel):
    """How the score is computed, so the dashboard can explain it."""
    weights: dict[str, float]
    min_events: int
    min_sessions_for_rank: int


class LeaderboardRow(ScoreSummary):
    rank: int | None = None               # None = not enough scored sessions to be ranked
    driver_id: uuid.UUID
    full_name: str
    session_scores: list[float] = []      # oldest first, for the comparison statistics


class Leaderboard(BaseModel):
    rules: ScoreRules
    ranked_drivers: int
    drivers: list[LeaderboardRow]         # ranked drivers first (best first), then the others


class MyRank(ScoreSummary):
    """A driver's own place, WITHOUT other drivers' names or scores."""
    rank: int | None = None
    ranked_drivers: int
    rules: ScoreRules

# ---------------------------------------------------------------------------
# Face embeddings
# ---------------------------------------------------------------------------

CaptureMethod = Literal["photo_upload", "live_scan"]


class FaceEmbeddingCreate(BaseModel):
    """Data sent to register a generated face embedding."""

    
    embedding: list[float] = Field(
        min_length=128,
        max_length=128,
        description="SFace 128-dimensional face embedding",
    )
    model_name: str = Field(
        default="OpenCV SFace",
        min_length=1,
        max_length=100,
    )
    capture_method: CaptureMethod

    @field_validator("embedding")
    @classmethod
    def validate_embedding(cls, values: list[float]) -> list[float]:
        if not all(math.isfinite(value) for value in values):
            raise ValueError("Embedding values must be finite numbers")
        return values


class FaceEmbeddingRead(BaseModel):
    """Metadata returned when listing face embeddings."""

    model_config = ConfigDict(from_attributes=True)

    embedding_id: uuid.UUID
    driver_id: uuid.UUID
    model_name: str
    capture_method: str
    is_active: bool
    created_at: datetime


class FaceEmbeddingVectorRead(FaceEmbeddingRead):
    """Embedding data returned for the recognition service."""

    embedding: list[float]


# ---------------------------------------------------------------------------
# Authentication
# ---------------------------------------------------------------------------

class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class CurrentUserRead(BaseModel):
    user_id: uuid.UUID
    full_name: str
    email: EmailStr
    role: Literal["admin", "observer", "driver"]
    driver_id: uuid.UUID | None = None      # only for role 'driver'
    has_photo: bool = False                 # GET /me/photo gives the picture
    photo_updated_at: datetime | None = None


class PasswordChange(BaseModel):
    """A logged-in user changes their own password."""
    current_password: str = Field(min_length=1)
    new_password: str = Field(min_length=8, max_length=128)


# ---------------------------------------------------------------------------
# Login accounts (admin only)
# ---------------------------------------------------------------------------

class UserCreate(BaseModel):
    """A new login. For role 'driver', driver_id says which driver it belongs to
    (the name defaults to the driver's name)."""
    full_name: str | None = Field(default=None, max_length=100)
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    role: Literal["admin", "observer", "driver"]
    driver_id: uuid.UUID | None = None

    @field_validator("email", mode="before")
    @classmethod
    def clean_email(cls, v):
        return _clean_email(v)

    @field_validator("full_name", mode="before")
    @classmethod
    def clean_name(cls, v):
        if v is None:
            return None
        v = str(v).strip()
        return v or None


class UserUpdate(BaseModel):
    """Only the fields that are sent are changed."""
    full_name: str | None = Field(default=None, min_length=1, max_length=100)
    email: EmailStr | None = None
    is_active: bool | None = None

    @field_validator("email", mode="before")
    @classmethod
    def clean_email(cls, v):
        return _clean_email(v)


class PasswordReset(BaseModel):
    """An admin sets a new starting password for an account."""
    new_password: str = Field(min_length=8, max_length=128)


class UserRead(BaseModel):
    """A login account. The password hash is never sent."""
    model_config = ConfigDict(from_attributes=True)

    user_id: uuid.UUID
    full_name: str
    email: str
    role: str
    driver_id: uuid.UUID | None = None
    driver_name: str | None = None
    is_active: bool
    has_photo: bool = False
    created_at: datetime


# ---------------------------------------------------------------------------
# Driver-started sessions (Start / End in "My dashboard")
# ---------------------------------------------------------------------------

class CameraCommand(BaseModel):
    """What the camera program should do now (GET /camera/command)."""
    action: Literal["none", "start", "stop"] = "none"
    driver_id: uuid.UUID | None = None
    driver_name: str | None = None
    session_id: uuid.UUID | None = None


class MySessionState(BaseModel):
    """The Start / End card of a driver (GET /me/session)."""
    camera_online: bool
    camera_busy: bool                    # another driver's session is running
    state: Literal["idle", "starting", "running", "stopping"]
    session: SessionRead | None = None
    message: str
    cars: list["MyCar"] = []             # the cars this driver may choose at Start
    last_car_id: uuid.UUID | None = None # the car of their last session (chosen first)
    blocked_reason: str | None = None    # why Start is not possible (licence, no car)


class CameraStatus(BaseModel):
    """For the staff: is the camera program connected, and what is it doing?"""
    online: bool
    seconds_since_seen: float | None
    active_session_id: uuid.UUID | None = None
    pending_action: str | None = None


class VerificationUpdate(BaseModel):
    """The camera reports who it sees in a driver-started session."""
    verification_status: Literal["verified", "mismatch", "not_verified"]
    observed_driver_id: uuid.UUID | None = None
    recognition_score: float | None = Field(default=None, ge=-1, le=1)


class ReviewDecision(BaseModel):
    """Admin: who really drove this session."""
    driver_id: uuid.UUID


class ReviewItem(SessionRead):
    driver_name: str | None = None
    observed_driver_name: str | None = None

# ---------------------------------------------------------------------------
# Cars (the admin assigns drivers; a driver picks one of their cars at Start)
# ---------------------------------------------------------------------------

def _clean_plate(value):
    """' abc  123 ' -> 'ABC 123' (so the same plate cannot be added twice)."""
    if value is None:
        return None
    return " ".join(str(value).upper().split())


class CarCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100, examples=["Car 1"])
    plate_number: str = Field(min_length=2, max_length=20, examples=["ABC 123"])
    model: str | None = Field(default=None, max_length=100, examples=["Toyota Corolla 2022"])

    @field_validator("name", "model", mode="before")
    @classmethod
    def strip_text(cls, v):
        if v is None:
            return None
        v = " ".join(str(v).split())
        return v or None

    @field_validator("plate_number", mode="before")
    @classmethod
    def clean_plate(cls, v):
        return _clean_plate(v)


class CarUpdate(BaseModel):
    """Only the fields that are sent are changed. model "" removes the model."""
    name: str | None = Field(default=None, min_length=1, max_length=100)
    plate_number: str | None = Field(default=None, min_length=2, max_length=20)
    model: str | None = Field(default=None, max_length=100)
    is_active: bool | None = None

    @field_validator("name", mode="before")
    @classmethod
    def strip_name(cls, v):
        return None if v is None else " ".join(str(v).split())

    @field_validator("model", mode="before")
    @classmethod
    def strip_model(cls, v):
        return None if v is None else " ".join(str(v).split())

    @field_validator("plate_number", mode="before")
    @classmethod
    def clean_plate(cls, v):
        return _clean_plate(v)


class CarDriver(BaseModel):
    driver_id: uuid.UUID
    full_name: str
    is_active: bool


class CarRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    car_id: uuid.UUID
    name: str
    plate_number: str
    model: str | None
    is_active: bool
    label: str                       # "Car 1 (ABC 123)"
    created_at: datetime
    drivers: list[CarDriver] = []    # who may drive it
    session_count: int = 0


class CarDrivers(BaseModel):
    """PUT /cars/{id}/drivers: the full list of drivers who may drive the car."""
    driver_ids: list[uuid.UUID] = Field(default_factory=list, max_length=500)


class MyCar(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    car_id: uuid.UUID
    name: str
    plate_number: str
    model: str | None
    label: str


# ---------------------------------------------------------------------------
# A driver's own detection settings (backend/app/driver_settings.py)
# ---------------------------------------------------------------------------

class SettingLimit(BaseModel):
    min: float
    max: float
    help: str


class DriverSettingsRead(BaseModel):
    driver_id: uuid.UUID
    defaults: dict[str, float]       # config.yaml
    custom: dict[str, float]         # only what the admin changed for this driver
    effective: dict[str, float]      # what the camera uses for this driver
    limits: dict[str, SettingLimit]


class DriverSettingsUpdate(BaseModel):
    """The driver's own values. A missing or null value = use config.yaml.
    Sending {} puts the driver back on config.yaml for everything."""
    model_config = ConfigDict(extra="forbid")

    ear_threshold: float | None = Field(default=None, ge=0.10, le=0.40)
    drowsy_seconds: float | None = Field(default=None, ge=0.5, le=10)
    yaw_threshold: float | None = Field(default=None, ge=10, le=60)
    pitch_down_threshold: float | None = Field(default=None, ge=5, le=45)
    away_seconds: float | None = Field(default=None, ge=0.5, le=10)
    object_use_seconds: float | None = Field(default=None, ge=0.5, le=10)


MySessionState.model_rebuild()
