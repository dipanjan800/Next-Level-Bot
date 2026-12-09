"""FastAPI authentication dependencies."""

from __future__ import annotations

from backend.auth.jwt import AuthUser, get_current_user

__all__ = [
    "AuthUser",
    "get_current_user",
]
