"""Authentication package for FastAPI backend."""

from __future__ import annotations

from backend.auth.deps import get_current_user
from backend.auth.jwt import AuthUser, verify_supabase_jwt

__all__ = [
    "AuthUser",
    "get_current_user",
    "verify_supabase_jwt",
]
