"""Security headers and restrictive APP_URL-scoped CORS middleware."""

from __future__ import annotations

import os
from collections.abc import MutableMapping

from fastapi.middleware.cors import CORSMiddleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from backend.config import get_settings

__all__ = [
    "API_CSP",
    "DOCS_CSP",
    "DynamicCORSMiddleware",
    "SecurityHeadersMiddleware",
]

API_CSP = "default-src 'none'; frame-ancestors 'none'"
DOCS_CSP = (
    "default-src 'self' https://cdn.jsdelivr.net; "
    "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
    "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
    "img-src 'self' data: https://fastapi.tiangolo.com; "
    "frame-ancestors 'none'"
)
_DOCS_PATHS: frozenset[str] = frozenset(
    {"/docs", "/docs/oauth2-redirect", "/redoc", "/openapi.json"}
)


def _resolve_runtime_origin_and_env() -> tuple[str, str]:
    """Read APP_URL and ENV dynamically without failing if other env vars are unset."""
    try:
        settings = get_settings()
        return settings.app_url.strip().rstrip("/"), settings.env.strip().lower()
    except Exception:
        app_url = os.environ.get("APP_URL", "").strip().rstrip("/")
        env = os.environ.get("ENV", "development").strip().lower()
        return app_url, env


class DynamicCORSMiddleware(CORSMiddleware):
    """Restrictive CORS enforcing exact APP_URL match resolved dynamically per request."""

    def __init__(self, app: ASGIApp) -> None:
        super().__init__(
            app,
            allow_origins=[],
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type"],
        )

    def is_allowed_origin(self, origin: str) -> bool:
        """Allow only exact origin match with configured APP_URL (no wildcards)."""
        configured_origin, _ = _resolve_runtime_origin_and_env()
        if not configured_origin:
            return False
        return origin.rstrip("/") == configured_origin


class SecurityHeadersMiddleware:
    """ASGI middleware injecting defensive HTTP security headers on every response."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Attach X-Content-Type-Options, X-Frame-Options, Referrer-Policy, CSP, and HSTS."""
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = str(scope.get("path", ""))
        csp = DOCS_CSP if path in _DOCS_PATHS else API_CSP
        app_url, env = _resolve_runtime_origin_and_env()
        enable_hsts = app_url.startswith("https://") or env == "production"

        async def send_with_security_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                raw_headers: list[tuple[bytes, bytes]] = list(message.get("headers", []))
                existing: MutableMapping[bytes, int] = {
                    name.lower(): idx for idx, (name, _) in enumerate(raw_headers)
                }

                def set_header(name: str, value: str) -> None:
                    key = name.lower().encode("latin-1")
                    pair = (key, value.encode("latin-1"))
                    if key in existing:
                        raw_headers[existing[key]] = pair
                    else:
                        existing[key] = len(raw_headers)
                        raw_headers.append(pair)

                set_header("x-content-type-options", "nosniff")
                set_header("x-frame-options", "DENY")
                set_header("referrer-policy", "no-referrer")
                set_header("content-security-policy", csp)
                if enable_hsts:
                    set_header(
                        "strict-transport-security",
                        "max-age=31536000; includeSubDomains",
                    )

                message["headers"] = raw_headers

            await send(message)

        await self.app(scope, receive, send_with_security_headers)
