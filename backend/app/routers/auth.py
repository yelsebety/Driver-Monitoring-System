
"""Authentication endpoints and current-user authorization."""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from jwt.exceptions import InvalidTokenError
from sqlalchemy import select
from sqlalchemy.orm import Session
from backend.app.config import settings
from hmac import compare_digest
from fastapi import Header

from backend.app.database import get_db
from backend.app.models import User
from backend.app.schemas import (
    LoginRequest,
    TokenResponse,
    CurrentUserRead,
)
from backend.app.security import (
    verify_password,
    create_access_token,
    decode_access_token,
)


router = APIRouter(
    prefix="/auth",
    tags=["Authentication"],
)

# Swagger uses this scheme to accept an existing JWT.
bearer_scheme = HTTPBearer()


# ---------------------------------------------------------
# LOGIN
# ---------------------------------------------------------

@router.post("/login", response_model=TokenResponse)
def login(
    credentials: LoginRequest,
    db: Session = Depends(get_db),
):
    """Authenticate a user and return an access token."""

    email = str(credentials.email).strip().lower()

    user = db.scalar(
        select(User).where(User.email == email)
    )

    # Same response for unknown email and incorrect password.
    if not user or not verify_password(
        credentials.password,
        user.password_hash,
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This account has been deactivated",
        )

    access_token = create_access_token(
        user_id=user.user_id,
        role=user.role,
    )

    return TokenResponse(
        access_token=access_token
    )


# ---------------------------------------------------------
# CURRENT AUTHENTICATED USER
# ---------------------------------------------------------

def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(
        bearer_scheme
    ),
    db: Session = Depends(get_db),
) -> User:
    """Validate the JWT and retrieve the current user from Neon."""

    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or expired authentication token",
        headers={"WWW-Authenticate": "Bearer"},
    )

    try:
        token = credentials.credentials

        payload = decode_access_token(token)

        user_id = payload.get("sub")

        if not user_id:
            raise credentials_exception

        # Convert the JWT subject into a UUID.
        user_uuid = UUID(user_id)

    except (InvalidTokenError, ValueError, TypeError):
        raise credentials_exception

    # Always retrieve the latest account information from Neon.
    user = db.scalar(
        select(User).where(User.user_id == user_uuid)
    )

    if user is None or not user.is_active:
        raise credentials_exception

    if user.role not in ("admin", "observer"):
        raise credentials_exception

    return user


# ---------------------------------------------------------
# CURRENT USER ENDPOINT
# ---------------------------------------------------------

@router.get("/me", response_model=CurrentUserRead)
def get_me(
    current_user: User = Depends(get_current_user),
):
    """Return the authenticated user's public information."""

    return current_user



# ---------------------------------------------------------
# ROLE-BASED ACCESS CONTROL
# ---------------------------------------------------------

def require_authenticated_user(
    current_user: User = Depends(get_current_user),
) -> User:
    """Allow any active authenticated user."""

    return current_user


def require_admin(
    current_user: User = Depends(get_current_user),
) -> User:
    """Allow only Admin accounts."""

    if current_user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin privileges required",
        )

    return current_user


# ---------------------------------------------------------
# CAMERA SERVICE AUTHENTICATION
# ---------------------------------------------------------



def require_camera_service(
    x_camera_api_key: str | None = Header(default=None, alias="X-Camera-API-Key"),
):
    """Allow requests authenticated with the dedicated camera API key."""

    if (
        x_camera_api_key is None
        or not compare_digest(x_camera_api_key, settings.camera_api_key)
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing camera service API key",
        )

    return True
