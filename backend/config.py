"""Backend runtime settings loaded from environment variables with fail-closed validation."""

from __future__ import annotations

from functools import lru_cache
from typing import Any

from pydantic_settings import BaseSettings, SettingsConfigDict

from shared.constants.reason_codes import ReasonCode

__all__ = [
    "Settings",
    "get_settings",
    "reset_settings",
]

_PLACEHOLDER_VALUE = "REPLACE_ME"


class Settings(BaseSettings):
    """Validated backend configuration loaded from environment or .env."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    supabase_url: str
    supabase_anon_key: str
    supabase_service_key: str
    supabase_db_url: str
    supabase_jwt_secret: str
    app_url: str
    env: str = "development"

    def __init__(self, **data: Any) -> None:
        super().__init__(**data)
        if not self.supabase_jwt_secret.strip() or self.supabase_jwt_secret == _PLACEHOLDER_VALUE:
            raise ValueError(f"{ReasonCode.MISSING_ENV.value}: SUPABASE_JWT_SECRET not configured")
        if not self.supabase_db_url.strip() or self.supabase_db_url == _PLACEHOLDER_VALUE:
            raise ValueError(f"{ReasonCode.MISSING_ENV.value}: SUPABASE_DB_URL not configured")
        if not self.app_url.startswith(("http://", "https://")):
            raise ValueError("APP_URL must start with http:// or https://")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached validated Settings instance."""
    return Settings()


def reset_settings() -> None:
    """For tests only — clears cache so monkeypatched env is picked up."""
    get_settings.cache_clear()
