"""Alembic settings for the Driver Monitoring System.

Alembic compares the tables described in backend/app/models.py with the tables
that really exist in the database, and writes migration files that make the
database match. The database address comes from .env (never from alembic.ini),
so no password is ever committed to GitHub.
"""

from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, pool

from backend.app.config import settings
from backend.app.database import Base
import backend.app.models  # noqa: F401  (registers the 5 tables on Base)

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# The tables Alembic should create and keep up to date
target_metadata = Base.metadata


def run_migrations_offline() -> None:
    """Writes the SQL to the screen instead of running it (alembic upgrade head --sql)."""
    context.configure(
        url=settings.sqlalchemy_url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Connects to the database in .env and runs the migrations."""
    connectable = create_engine(settings.sqlalchemy_url, poolclass=pool.NullPool)

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()