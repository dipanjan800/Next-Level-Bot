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
    supabase_jwt_secret: str | None = None
    supabase_jwks_url: str | None = None
    app_url: str
    env: str = "development"

    def __init__(self, **data: Any) -> None:
        super().__init__(**data)
        if not self.supabase_url.strip() or self.supabase_url.strip() == _PLACEHOLDER_VALUE:
            raise ValueError(f"{ReasonCode.MISSING_ENV.value}: SUPABASE_URL not configured")
        if not self.supabase_url.strip().startswith(("http://", "https://")):
            raise ValueError("SUPABASE_URL must start with http:// or https://")
        if self.supabase_jwks_url is not None:
            cleaned_jwks = self.supabase_jwks_url.strip()
            if (
                cleaned_jwks
                and cleaned_jwks != _PLACEHOLDER_VALUE
                and not cleaned_jwks.startswith(("http://", "https://"))
            ):
                raise ValueError("SUPABASE_JWKS_URL must start with http:// or https://")
        if not self.supabase_db_url.strip() or self.supabase_db_url == _PLACEHOLDER_VALUE:
            raise ValueError(f"{ReasonCode.MISSING_ENV.value}: SUPABASE_DB_URL not configured")
        if not self.app_url.startswith(("http://", "https://")):
            raise ValueError("APP_URL must start with http:// or https://")

    @property
    def jwks_url(self) -> str:
        """Return Supabase JWKS endpoint URL, defaulting to SUPABASE_URL well-known path."""
        if self.supabase_jwks_url is not None:
            cleaned = self.supabase_jwks_url.strip()
            if cleaned and cleaned != _PLACEHOLDER_VALUE:
                return cleaned
        return f"{self.supabase_url.strip().rstrip('/')}/auth/v1/.well-known/jwks.json"

    @property
    def jwt_issuer(self) -> str:
        """Return expected Supabase Auth JWT issuer URL."""
        return f"{self.supabase_url.strip().rstrip('/')}/auth/v1"

    @property
    def jwt_audience(self) -> str:
        """Return expected Supabase Auth JWT audience."""
        return "authenticated"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached validated Settings instance."""
    return Settings()


def reset_settings() -> None:
    """For tests only — clears cache so monkeypatched env is picked up."""
    get_settings.cache_clear()
