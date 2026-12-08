"""Delta Exchange India HMAC-SHA256 request signing and conditional TOTP helper."""

from __future__ import annotations

import hashlib
import hmac
import time

import pyotp

__all__ = ["build_delta_auth_headers", "generate_totp_code"]

_ENV_PLACEHOLDER = "REPLACE_ME"
_DEFAULT_USER_AGENT = "next-level-bot/0.1"


def generate_totp_code(totp_secret: str) -> str:
    """Generate a fresh RFC 6238 6-digit TOTP code without logging secret or output."""
    cleaned = totp_secret.strip()
    if not cleaned or cleaned == _ENV_PLACEHOLDER:
        raise ValueError("totp_secret must be a non-empty base32 secret")
    return pyotp.TOTP(cleaned).now()


def build_delta_auth_headers(
    api_key: str,
    api_secret: str,
    method: str,
    path: str,
    query_string: str = "",
    body: str = "",
    totp_secret: str | None = None,
    *,
    timestamp: str | None = None,
) -> dict[str, str]:
    """Build signed Delta v2 REST auth headers, attaching X-TOTP only when configured."""
    resolved_ts = timestamp if timestamp is not None else str(int(time.time()))
    message = f"{method.upper()}{resolved_ts}{path}{query_string}{body}"
    signature = hmac.new(
        api_secret.encode("utf-8"),
        message.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()

    headers: dict[str, str] = {
        "api-key": api_key,
        "timestamp": resolved_ts,
        "signature": signature,
        "Content-Type": "application/json",
        "User-Agent": _DEFAULT_USER_AGENT,
    }

    if totp_secret is not None:
        cleaned_totp = totp_secret.strip()
        if cleaned_totp and cleaned_totp != _ENV_PLACEHOLDER:
            headers["X-TOTP"] = generate_totp_code(cleaned_totp)

    return headers
