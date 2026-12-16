"""Encryption of the drivers' documents (licence and national ID).

The number and the photo of every document are encrypted with Fernet (AES-128
in CBC mode + an HMAC check) before they go into the database, and decrypted only
when the admin asks to see them. So a stolen copy of the database, or someone
reading the tables in the Neon console, sees only scrambled bytes.

The key is DOCUMENTS_KEY in .env (the same value for everyone who uses the same
database). Make a new one with:

    python -m backend.app.crypto
"""

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken

from backend.app.config import settings


def _key() -> bytes:
    if settings.documents_key and settings.documents_key.strip():
        return settings.documents_key.strip().encode()
    # No DOCUMENTS_KEY: a stable key made from JWT_SECRET_KEY
    digest = hashlib.sha256(("dms-documents:" + settings.jwt_secret_key).encode()).digest()
    return base64.urlsafe_b64encode(digest)


def encrypt(data: bytes) -> bytes:
    return Fernet(_key()).encrypt(data)


def decrypt(token: bytes) -> bytes:
    """Raises ValueError if the key is not the one the data was encrypted with."""
    try:
        return Fernet(_key()).decrypt(bytes(token))
    except InvalidToken:
        raise ValueError("This document was saved with another DOCUMENTS_KEY "
                         "(check that everyone has the same key in .env)")


if __name__ == "__main__":
    print("Put this line in .env (the same for everyone who uses the database):")
    print("DOCUMENTS_KEY=" + Fernet.generate_key().decode())
