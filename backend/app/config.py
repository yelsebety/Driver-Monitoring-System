
"""Reads settings from the project root .env file."""

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    # Database
    database_url: str

    # Dashboard authentication
    jwt_secret_key: str = Field(min_length=32)
    access_token_expire_minutes: int = Field(default=30, gt=0, le=1440)

    # Camera service authentication
    camera_api_key: str = Field(min_length=32)

    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def sqlalchemy_url(self) -> str:
        """Convert PostgreSQL URL to the psycopg 3 SQLAlchemy format."""
        url = self.database_url.strip()

        if url.startswith("postgres://"):
            url = "postgresql://" + url[len("postgres://"):]

        if url.startswith("postgresql://"):
            url = "postgresql+psycopg://" + url[len("postgresql://"):]

        return url


settings = Settings()
