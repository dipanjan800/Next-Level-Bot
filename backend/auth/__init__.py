"""Authentication package for FastAPI backend."""

from __future__ import annotations

from backend.auth.deps import get_current_user
from backend.auth.jwt import (
    AuthUser,
    reset_jwks_cache,
    set_jwks_http_client,
    verify_supabase_jwt,
)

__all__ = [
    "AuthUser",
    "get_current_user",
    "reset_jwks_cache",
    "set_jwks_http_client",
    "verify_supabase_jwt",
]
