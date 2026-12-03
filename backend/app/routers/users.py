"""Login accounts (admin only).

    GET   /users                       every account (no password hashes)
    POST  /users                       create an admin, observer or driver login
    PATCH /users/{user_id}             change name / email, or (de)activate
    POST  /users/{user_id}/password    set a new starting password

A driver login belongs to exactly one driver profile (driver_id). The admin sets
a starting password and gives it to the driver; the driver can change it later
with POST /auth/change-password.
"""

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.database import get_db
from backend.app.models import Driver, User
from backend.app.routers.auth import require_admin
from backend.app.schemas import PasswordReset, UserCreate, UserRead, UserUpdate
from backend.app.security import password_hasher

router = APIRouter(prefix="/users", tags=["Login accounts (admin)"])


def _to_read(db: Session, user: User) -> UserRead:
    out = UserRead.model_validate(user)
    if user.driver_id is not None:
        driver = db.get(Driver, user.driver_id)
        out.driver_name = driver.full_name if driver else None
    return out


def _get_user_or_404(db: Session, user_id: uuid.UUID) -> User:
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="Account not found")
    return user


def _check_email_free(db: Session, email: str, except_user: uuid.UUID | None = None):
    query = select(User).where(User.email == email)
    if except_user is not None:
        query = query.where(User.user_id != except_user)
    if db.scalar(query) is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists",
        )


@router.get("", response_model=list[UserRead])
def list_users(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    """Every login account, admins first, then observers, then drivers."""
    order = {"admin": 0, "observer": 1, "driver": 2}
    users = db.execute(select(User)).scalars().all()
    users = sorted(users, key=lambda u: (order.get(u.role, 9), u.full_name.lower()))
    return [_to_read(db, u) for u in users]


@router.post("", response_model=UserRead, status_code=status.HTTP_201_CREATED)
def create_user(
    body: UserCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    """Create a login. A driver login needs driver_id (one login per driver)."""

    full_name = body.full_name

    if body.role == "driver":
        if body.driver_id is None:
            raise HTTPException(status_code=422, detail="Choose the driver this login belongs to")
        driver = db.get(Driver, body.driver_id)
        if driver is None:
            raise HTTPException(status_code=404, detail="Driver not found")
        if not driver.is_active:
            raise HTTPException(status_code=400, detail="This driver is deactivated")
        if db.scalar(select(User).where(User.driver_id == driver.driver_id)) is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"{driver.full_name} already has a login",
            )
        full_name = full_name or driver.full_name
    else:
        if body.driver_id is not None:
            raise HTTPException(
                status_code=422,
                detail="Only driver logins are linked to a driver",
            )
        if not full_name:
            raise HTTPException(status_code=422, detail="Enter the person's name")

    _check_email_free(db, str(body.email))

    user = User(
        full_name=full_name,
        email=str(body.email),
        password_hash=password_hasher.hash(body.password),
        role=body.role,
        driver_id=body.driver_id if body.role == "driver" else None,
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return _to_read(db, user)


@router.patch("/{user_id}", response_model=UserRead)
def update_user(
    user_id: uuid.UUID,
    body: UserUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    """Change the name or email, or deactivate / reactivate an account."""

    user = _get_user_or_404(db, user_id)
    changes = body.model_dump(exclude_unset=True)

    if "full_name" in changes and changes["full_name"] is None:
        raise HTTPException(status_code=422, detail="The name cannot be empty")
    if "email" in changes:
        if changes["email"] is None:
            raise HTTPException(status_code=422, detail="The email cannot be empty")
        _check_email_free(db, changes["email"], except_user=user.user_id)
    if changes.get("is_active") is False and user.user_id == current_user.user_id:
        raise HTTPException(status_code=400, detail="You cannot deactivate your own account")

    for field, value in changes.items():
        setattr(user, field, value)
    db.commit()
    db.refresh(user)
    return _to_read(db, user)


@router.post("/{user_id}/password", status_code=status.HTTP_204_NO_CONTENT)
def reset_password(
    user_id: uuid.UUID,
    body: PasswordReset,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    """Set a new starting password (e.g. the driver forgot theirs)."""
    user = _get_user_or_404(db, user_id)
    user.password_hash = password_hasher.hash(body.new_password)
    db.commit()