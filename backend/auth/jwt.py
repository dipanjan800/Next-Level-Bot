"""Supabase JWT verification and FastAPI authentication dependency."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import jwt
from fastapi import Header, HTTPException, Request
from jwt.exceptions import ExpiredSignatureError, InvalidTokenError
from pydantic import BaseModel, ConfigDict

from backend.config import get_settings
from shared.logging_config import get_logger

__all__ = [
    "AuthUser",
    "get_current_user",
    "verify_supabase_jwt",
]

logger = get_logger(__name__)

_WWW_AUTH_HEADER = {"WWW-Authenticate": "Bearer"}


class AuthUser(BaseModel):
    """Authenticated user identity extracted from a validated Supabase JWT."""

    model_config = ConfigDict(frozen=True)

    id: str
    email: str | None = None
    role: str = "authenticated"
    expires_at: datetime


def verify_supabase_jwt(token: str, secret: str) -> AuthUser:
    """Validate a Supabase HS256 JWT and extract the authenticated user.

    Explicitly enforces HS256 (rejects alg=none or mismatched algorithms),
    validates exp/aud with 30-second leeway, and requires exp + sub claims.
    """
    try:
        payload: dict[str, Any] = jwt.decode(
            token,
            secret,
            algorithms=["HS256"],
            options={
                "verify_exp": True,
                "verify_aud": True,
                "require": ["exp", "sub"],
            },
            audience="authenticated",
            leeway=30,
        )
    except ExpiredSignatureError as exc:
        raise HTTPException(
            status_code=401,
            detail="Token expired",
            headers=_WWW_AUTH_HEADER,
        ) from exc
    except InvalidTokenError as exc:
        raise HTTPException(
            status_code=401,
            detail="Invalid token",
            headers=_WWW_AUTH_HEADER,
        ) from exc

    sub = payload.get("sub")
    exp = payload.get("exp")
    if not isinstance(sub, str) or not sub.strip() or not isinstance(exp, int | float):
        raise HTTPException(
            status_code=401,
            detail="Invalid token",
            headers=_WWW_AUTH_HEADER,
        )

    raw_email = payload.get("email")
    email = raw_email if isinstance(raw_email, str) else None
    raw_role = payload.get("role")
    role = raw_role if isinstance(raw_role, str) and raw_role else "authenticated"

    return AuthUser(
        id=sub,
        email=email,
        role=role,
        expires_at=datetime.fromtimestamp(float(exp), UTC),
    )


async def get_current_user(
    request: Request,
    authorization: str | None = Header(default=None),
) -> AuthUser:
    """FastAPI dependency enforcing Bearer Supabase JWT authentication."""
    if authorization is None:
        logger.warning(
            "auth_failure",
            reason="missing_header",
            path=request.url.path,
            client_host=request.client.host if request.client else None,
        )
        raise HTTPException(
            status_code=401,
            detail="Missing authorization header",
            headers=_WWW_AUTH_HEADER,
        )

    if not authorization.startswith("Bearer "):
        logger.warning(
            "auth_failure",
            reason="malformed_header",
            path=request.url.path,
        )
        raise HTTPException(
            status_code=401,
            detail="Invalid authorization format",
            headers=_WWW_AUTH_HEADER,
        )

    token = authorization[7:]

    try:
        user = verify_supabase_jwt(token, get_settings().supabase_jwt_secret)
        logger.debug(
            "auth_success",
            user_id=user.id,
            path=request.url.path,
        )
        return user
    except HTTPException as exc:
        logger.warning(
            "auth_failure",
            reason=str(exc.detail).lower().replace(" ", "_"),
            path=request.url.path,
        )
        raise
