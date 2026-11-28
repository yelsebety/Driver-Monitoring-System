"""Reads settings (like the database address) from the .env file.

The .env file lives in the project root and is never pushed to GitHub,
so passwords never appear in the code.
"""

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    # Must match the line in .env:  DATABASE_URL=postgresql://...
    database_url: str

    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",          # other lines in .env are allowed
    )

    @property
    def sqlalchemy_url(self) -> str:
        """Neon gives 'postgresql://...'. SQLAlchemy must be told to use the
        psycopg (version 3) driver, so we turn it into 'postgresql+psycopg://...'."""
        url = self.database_url.strip()
        if url.startswith("postgres://"):
            url = "postgresql://" + url[len("postgres://"):]
        if url.startswith("postgresql://"):
            url = "postgresql+psycopg://" + url[len("postgresql://"):]
        return url


settings = Settings()