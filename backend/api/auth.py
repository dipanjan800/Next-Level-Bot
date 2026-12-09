"""Authenticated session API routes."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict

from backend.auth import AuthUser, get_current_user

__all__ = [
    "SessionResponse",
    "get_auth_session",
    "router",
]

router = APIRouter(tags=["auth"])


class SessionResponse(BaseModel):
    """Current authenticated session details returned by GET /api/v1/auth/session."""

    model_config = ConfigDict(frozen=True)

    user_id: str
    email: str | None
    role: str
    expires_at: datetime


@router.get("/session", response_model=SessionResponse)
async def get_auth_session(
    user: Annotated[AuthUser, Depends(get_current_user)],
) -> SessionResponse:
    """Return authenticated user metadata derived from the Supabase JWT."""
    return SessionResponse(
        user_id=user.id,
        email=user.email,
        role=user.role,
        expires_at=user.expires_at,
    )
