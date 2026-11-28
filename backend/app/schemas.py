"""Pydantic schemas: the shape of the JSON the API accepts and returns.

models.py   = what is stored in the DATABASE (tables)
schemas.py  = what travels over the API (requests and responses)

Keeping them separate means we choose exactly what the outside world can send
and see. For example, a driver's face embeddings are never part of a driver
response.
"""

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator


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
    created_at: datetime
    updated_at: datetime