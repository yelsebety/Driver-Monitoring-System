
"""Create an Observer account.

Run from the project root:
    python -m backend.create_observer
"""

import getpass

from pwdlib import PasswordHash
from sqlalchemy import select

from backend.app.database import SessionLocal
from backend.app.models import User

password_hasher = PasswordHash.recommended()


def create_observer():
    print("\n=== Driver Monitoring System | Observer Setup ===\n")

    full_name = input("Observer full name: ").strip()
    email = input("Observer email: ").strip().lower()

    if not full_name or not email:
        print("Name and email are required.")
        return

    password = getpass.getpass("Observer password: ")
    confirm_password = getpass.getpass("Confirm password: ")

    if len(password) < 8:
        print("Password must contain at least 8 characters.")
        return

    if password != confirm_password:
        print("Passwords do not match.")
        return

    db = SessionLocal()

    try:
        existing_user = db.scalar(
            select(User).where(User.email == email)
        )

        if existing_user:
            print("An account with this email already exists.")
            return

        observer = User(
            full_name=full_name,
            email=email,
            password_hash=password_hasher.hash(password),
            role="observer",
            is_active=True,
        )

        db.add(observer)
        db.commit()
        db.refresh(observer)

        print("\nObserver account created successfully!")
        print(f"Name: {observer.full_name}")
        print(f"Email: {observer.email}")
        print(f"Role: {observer.role}")

    except Exception as e:
        db.rollback()
        print(f"Could not create Observer account: {type(e).__name__}")

    finally:
        db.close()


if __name__ == "__main__":
    create_observer()
