"""Supabase ES256 JWKS verification and FastAPI authentication dependency."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx
import jwt
from fastapi import Header, HTTPException, Request
from jwt.exceptions import ExpiredSignatureError, InvalidTokenError, PyJWKError
from pydantic import BaseModel, ConfigDict

from backend.config import get_settings
from shared.logging_config import get_logger

__all__ = [
    "ALLOWED_JWT_ALGORITHM",
    "AuthUser",
    "JWKS_CACHE_TTL_SEC",
    "JWKS_HTTP_TIMEOUT_SEC",
    "JWKS_REFRESH_COOLDOWN_SEC",
    "REQUIRED_USER_ROLE",
    "get_current_user",
    "reset_jwks_cache",
    "set_jwks_http_client",
    "verify_supabase_jwt",
]

logger = get_logger(__name__)

ALLOWED_JWT_ALGORITHM = "ES256"
REQUIRED_USER_ROLE = "authenticated"
JWKS_CACHE_TTL_SEC = 300.0
JWKS_REFRESH_COOLDOWN_SEC = 2.0
JWKS_HTTP_TIMEOUT_SEC = 5.0

_WWW_AUTH_HEADER = {"WWW-Authenticate": "Bearer"}


@dataclass(slots=True)
class _CachedJWKSet:
    """In-memory cached JWKS entries keyed by kid with refresh tracking."""

    keys_by_kid: dict[str, jwt.PyJWK]
    fetched_at: float
    last_forced_refresh_at: float | None = None


_jwks_cache: dict[str, _CachedJWKSet] = {}
_jwks_locks: dict[asyncio.AbstractEventLoop, asyncio.Lock] = {}
_custom_http_client: httpx.AsyncClient | None = None


def set_jwks_http_client(client: httpx.AsyncClient | None) -> None:
    """Override the HTTP client used to fetch JWKS (for unit tests with MockTransport)."""
    global _custom_http_client
    _custom_http_client = client


def reset_jwks_cache() -> None:
    """Clear in-memory JWKS cache and locks (used in tests and key-cache resets)."""
    _jwks_cache.clear()
    _jwks_locks.clear()


def _get_loop_lock() -> asyncio.Lock:
    """Return an asyncio.Lock bound to the currently running event loop."""
    loop = asyncio.get_running_loop()
    lock = _jwks_locks.get(loop)
    if lock is None:
        lock = asyncio.Lock()
        _jwks_locks[loop] = lock
    return lock


async def _fetch_jwks(jwks_url: str) -> dict[str, jwt.PyJWK]:
    """Fetch and validate Supabase JWKS JSON from jwks_url; fail closed on error."""
    try:
        if _custom_http_client is not None:
            response = await _custom_http_client.get(jwks_url, timeout=JWKS_HTTP_TIMEOUT_SEC)
        else:
            async with httpx.AsyncClient(timeout=JWKS_HTTP_TIMEOUT_SEC) as client:
                response = await client.get(jwks_url)
    except Exception as exc:
        logger.error(
            "jwks_fetch_failed",
            jwks_url=jwks_url,
            error_type=type(exc).__name__,
        )
        raise HTTPException(
            status_code=503,
            detail="Authentication service unavailable",
        ) from None

    if response.status_code != 200:
        logger.error(
            "jwks_fetch_failed",
            jwks_url=jwks_url,
            status_code=response.status_code,
        )
        raise HTTPException(
            status_code=503,
            detail="Authentication service unavailable",
        )

    try:
        raw_payload = response.json()
        if not isinstance(raw_payload, dict) or not isinstance(raw_payload.get("keys"), list):
            raise ValueError("Invalid JWKS payload structure")
        jwk_set = jwt.PyJWKSet.from_dict(raw_payload)
    except (ValueError, PyJWKError) as exc:
        logger.error(
            "jwks_parse_failed",
            jwks_url=jwks_url,
            error_type=type(exc).__name__,
        )
        raise HTTPException(
            status_code=503,
            detail="Authentication service unavailable",
        ) from None

    keys_by_kid: dict[str, jwt.PyJWK] = {}
    for key in jwk_set.keys:
        if key.key_id:
            keys_by_kid[key.key_id] = key

    if not keys_by_kid:
        logger.error("jwks_empty_keyset", jwks_url=jwks_url)
        raise HTTPException(
            status_code=503,
            detail="Authentication service unavailable",
        )

    return keys_by_kid


async def _get_signing_key(jwks_url: str, kid: str) -> jwt.PyJWK:
    """Resolve JWK by kid from TTL cache, refreshing once on unknown kid (rotation)."""
    now = time.monotonic()
    cached = _jwks_cache.get(jwks_url)
    if cached is not None and (now - cached.fetched_at) < JWKS_CACHE_TTL_SEC:
        signing_key = cached.keys_by_kid.get(kid)
        if signing_key is not None:
            return signing_key

    async with _get_loop_lock():
        now = time.monotonic()
        cached = _jwks_cache.get(jwks_url)
        if cached is None or (now - cached.fetched_at) >= JWKS_CACHE_TTL_SEC:
            keys_by_kid = await _fetch_jwks(jwks_url)
            cached = _CachedJWKSet(
                keys_by_kid=keys_by_kid,
                fetched_at=time.monotonic(),
                last_forced_refresh_at=None,
            )
            _jwks_cache[jwks_url] = cached
        elif kid not in cached.keys_by_kid:
            can_force_refresh = (
                cached.last_forced_refresh_at is None
                or (now - cached.last_forced_refresh_at) >= JWKS_REFRESH_COOLDOWN_SEC
            )
            if can_force_refresh:
                keys_by_kid = await _fetch_jwks(jwks_url)
                refresh_ts = time.monotonic()
                cached = _CachedJWKSet(
                    keys_by_kid=keys_by_kid,
                    fetched_at=refresh_ts,
                    last_forced_refresh_at=refresh_ts,
                )
                _jwks_cache[jwks_url] = cached

        signing_key = cached.keys_by_kid.get(kid)
        if signing_key is None:
            raise HTTPException(
                status_code=401,
                detail="Invalid token",
                headers=_WWW_AUTH_HEADER,
            )
        return signing_key


class AuthUser(BaseModel):
    """Authenticated user identity extracted from a validated Supabase JWT."""

    model_config = ConfigDict(frozen=True)

    id: str
    email: str | None = None
    role: str = REQUIRED_USER_ROLE
    expires_at: datetime


async def verify_supabase_jwt(
    token: str,
    *,
    jwks_url: str,
    issuer: str,
    audience: str = REQUIRED_USER_ROLE,
) -> AuthUser:
    """Validate a Supabase ES256 JWT via JWKS and extract the authenticated user.

    Never trusts unverified payload claims: inspects only the JWT header to enforce
    ES256 and extract ``kid``, resolves the public ECC P-256 JWK (with key rotation
    refresh), and verifies signature, ``exp``, ``aud``, ``iss``, and user claims.
    """
    try:
        header = jwt.get_unverified_header(token)
    except InvalidTokenError as exc:
        raise HTTPException(
            status_code=401,
            detail="Invalid token",
            headers=_WWW_AUTH_HEADER,
        ) from exc

    alg = header.get("alg")
    kid = header.get("kid")
    if alg != ALLOWED_JWT_ALGORITHM or not isinstance(kid, str) or not kid.strip():
        raise HTTPException(
            status_code=401,
            detail="Invalid token",
            headers=_WWW_AUTH_HEADER,
        )

    signing_key = await _get_signing_key(jwks_url, kid)

    try:
        payload: dict[str, Any] = jwt.decode(
            token,
            signing_key.key,
            algorithms=[ALLOWED_JWT_ALGORITHM],
            audience=audience,
            issuer=issuer,
            options={
                "verify_exp": True,
                "verify_aud": True,
                "verify_iss": True,
                "require": ["exp", "sub", "iss", "aud"],
            },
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
    role = payload.get("role")
    if (
        not isinstance(sub, str)
        or not sub.strip()
        or isinstance(exp, bool)
        or not isinstance(exp, int | float)
        or role != REQUIRED_USER_ROLE
    ):
        raise HTTPException(
            status_code=401,
            detail="Invalid token",
            headers=_WWW_AUTH_HEADER,
        )

    raw_email = payload.get("email")
    email = raw_email if isinstance(raw_email, str) else None

    return AuthUser(
        id=sub,
        email=email,
        role=REQUIRED_USER_ROLE,
        expires_at=datetime.fromtimestamp(float(exp), UTC),
    )


async def get_current_user(
    request: Request,
    authorization: str | None = Header(default=None),
) -> AuthUser:
    """FastAPI dependency enforcing Bearer Supabase ES256 JWT authentication."""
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
    settings = get_settings()

    try:
        user = await verify_supabase_jwt(
            token,
            jwks_url=settings.jwks_url,
            issuer=settings.jwt_issuer,
            audience=settings.jwt_audience,
        )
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
