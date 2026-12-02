
"""One-time script to create the first Admin account.

Run from the project root:
    python -m backend.create_admin
"""

import getpass

from pwdlib import PasswordHash
from sqlalchemy import select

from backend.app.database import SessionLocal
from backend.app.models import User

password_hasher = PasswordHash.recommended()


def create_admin():
    print("\n=== Driver Monitoring System | First Admin Setup ===\n")

    full_name = input("Admin full name: ").strip()
    email = input("Admin email: ").strip().lower()

    if not full_name or not email:
        print("Name and email are required.")
        return

    password = getpass.getpass("Admin password: ")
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

        admin = User(
            full_name=full_name,
            email=email,
            password_hash=password_hasher.hash(password),
            role="admin",
            is_active=True,
        )

        db.add(admin)
        db.commit()

        print("\nAdmin account created successfully!")
        print(f"Name: {admin.full_name}")
        print(f"Email: {admin.email}")
        print(f"Role: {admin.role}")

    except Exception:
        db.rollback()
        print("Could not create Admin account. Check the database connection.")

    finally:
        db.close()


if __name__ == "__main__":
    create_admin()
