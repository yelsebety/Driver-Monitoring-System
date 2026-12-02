"""Password hashing and JWT authentication utilities."""

from datetime import datetime, timedelta, timezone
from uuid import UUID

import jwt
from pwdlib import PasswordHash

from backend.app.config import settings


# Argon2 password hashing and verification
password_hasher = PasswordHash.recommended()


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Check a submitted password against its stored Argon2 hash."""
    return password_hasher.verify(plain_password, hashed_password)


def create_access_token(user_id: UUID, role: str) -> str:
    """Generate a signed JWT for an authenticated user."""

    expires_at = datetime.now(timezone.utc) + timedelta(
        minutes=settings.access_token_expire_minutes
    )

    payload = {
        "sub": str(user_id),
        "role": role,
        "exp": expires_at,
    }

    return jwt.encode(
        payload,
        settings.jwt_secret_key,
        algorithm="HS256",
    )


def decode_access_token(token: str) -> dict:
    """Validate a JWT and return its payload."""

    return jwt.decode(
        token,
        settings.jwt_secret_key,
        algorithms=["HS256"],
    )