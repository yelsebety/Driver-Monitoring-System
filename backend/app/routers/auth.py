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
from backend.app.models import Driver, User
from backend.app.schemas import (
    LoginRequest,
    TokenResponse,
    CurrentUserRead,
    PasswordChange,
)
from backend.app.security import (
    verify_password,
    create_access_token,
    decode_access_token,
    password_hasher,
)

ROLES = ("admin", "observer", "driver")
STAFF_ROLES = ("admin", "observer")


def _account_is_usable(db: Session, user: User) -> bool:
    """Active account, and for a driver login: the driver profile is active too."""
    if not user.is_active:
        return False
    if user.role == "driver":
        driver = db.get(Driver, user.driver_id) if user.driver_id else None
        return driver is not None and driver.is_active
    return True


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

    if not _account_is_usable(db, user):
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

def user_from_token(token: str, db: Session) -> User | None:
    """The active user a login token belongs to, or None (bad / expired token,
    deactivated account). Also used by the camera WebSocket (live_camera.py)."""
    try:
        payload = decode_access_token(token)
        user_id = payload.get("sub")
        if not user_id:
            return None
        # Convert the JWT subject into a UUID.
        user_uuid = UUID(user_id)
    except (InvalidTokenError, ValueError, TypeError, AttributeError):
        return None

    # Always retrieve the latest account information from Neon: the account and
    # (for a driver login) whether the driver profile is active, in ONE query.
    row = db.execute(
        select(User, Driver.is_active)
        .outerjoin(Driver, Driver.driver_id == User.driver_id)
        .where(User.user_id == user_uuid)
    ).first()

    if row is None:
        return None
    user, driver_is_active = row
    if not user.is_active or (user.role == "driver" and not driver_is_active):
        return None
    if user.role not in ROLES:
        return None
    return user


def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(
        bearer_scheme
    ),
    db: Session = Depends(get_db),
) -> User:
    """Validate the JWT and retrieve the current user from Neon."""

    user = user_from_token(credentials.credentials, db)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired authentication token",
            headers={"WWW-Authenticate": "Bearer"},
        )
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


@router.post("/refresh", response_model=TokenResponse)
def refresh_token(current_user: User = Depends(get_current_user)):
    """A new token for someone who is still logged in (the dashboard asks every
    10 minutes), so an open dashboard is not logged out after 30 minutes while it
    is being used. A closed dashboard still runs out after 30 minutes, and a
    deactivated account gets no new token (get_current_user refuses it)."""
    return TokenResponse(
        access_token=create_access_token(user_id=current_user.user_id, role=current_user.role)
    )


@router.post("/change-password", status_code=status.HTTP_204_NO_CONTENT)
def change_password(
    body: PasswordChange,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Any logged-in user changes their own password (the current one is required)."""

    if not verify_password(body.current_password, current_user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="The current password is not correct",
        )
    if body.new_password == body.current_password:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="The new password must be different from the current one",
        )

    current_user.password_hash = password_hasher.hash(body.new_password)
    db.commit()


# ---------------------------------------------------------
# ROLE-BASED ACCESS CONTROL
# ---------------------------------------------------------
# admin    : everything
# observer : reads every driver's data (no changes)
# driver   : ONLY their own data, through the /me endpoints

def require_authenticated_user(
    current_user: User = Depends(get_current_user),
) -> User:
    """Allow Admin and Observer accounts (the staff).

    Driver logins are refused here: every endpoint that uses this shows data of
    ALL drivers. Drivers use the /me endpoints instead."""

    if current_user.role not in STAFF_ROLES:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Drivers can only see their own data (use /me)",
        )

    return current_user


def require_driver(
    current_user: User = Depends(get_current_user),
) -> User:
    """Allow only Driver accounts (linked to a driver profile)."""

    if current_user.role != "driver" or current_user.driver_id is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This page is only for driver accounts",
        )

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