"""Checks that Python can reach the PostgreSQL database in .env (Neon or local).

Run from the project root, with the venv active:
    python scripts/test_db_connection.py

It only READS: it prints the server version and the list of tables.
It never creates, changes or deletes anything.
"""

import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import create_engine, inspect, text

PROJECT_ROOT = Path(__file__).resolve().parents[1]
ENV_FILE = PROJECT_ROOT / ".env"


def get_database_url() -> str:
    if not ENV_FILE.exists():
        sys.exit(f"No .env file found at {ENV_FILE}\n"
                 "Create it in the project root (next to requirements.txt).")
    load_dotenv(ENV_FILE)
    url = os.getenv("DATABASE_URL")
    if not url:
        sys.exit(".env was found, but it has no DATABASE_URL=... line.")
    # Neon gives 'postgresql://...'; SQLAlchemy needs to be told to use psycopg 3
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url[len("postgresql://"):]
    return url


def hide_password(url: str) -> str:
    """postgresql+psycopg://user:SECRET@host/db -> postgresql+psycopg://user:***@host/db"""
    if "@" in url and "://" in url:
        scheme, rest = url.split("://", 1)
        creds, host = rest.rsplit("@", 1)
        user = creds.split(":", 1)[0]
        return f"{scheme}://{user}:***@{host}"
    return url


def main() -> None:
    url = get_database_url()
    print("Connecting to:", hide_password(url))
    engine = create_engine(url, pool_pre_ping=True)
    try:
        with engine.connect() as conn:
            version = conn.execute(text("SELECT version()")).scalar()
            database = conn.execute(text("SELECT current_database()")).scalar()
            user = conn.execute(text("SELECT current_user")).scalar()
        tables = inspect(engine).get_table_names()
    except Exception as e:
        print("\nCONNECTION FAILED")
        print(type(e).__name__ + ":", str(e).splitlines()[0])
        print("\nCheck: internet connection, the DATABASE_URL in .env, "
              "and that it ends with ?sslmode=require (Neon).")
        sys.exit(1)
    finally:
        engine.dispose()

    print("\nCONNECTED OK")
    print("Server:  ", version.split(",")[0])
    print("Database:", database)
    print("User:    ", user)
    print("Tables:  ", ", ".join(tables) if tables else "(none yet - that's expected)")


if __name__ == "__main__":
    main()