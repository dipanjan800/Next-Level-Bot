"""FastAPI application entrypoint, lifespan management, and security wiring."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from backend.api import auth_router
from backend.config import get_settings
from backend.db import close_backend_pool, init_backend_pool
from backend.middleware import DynamicCORSMiddleware, SecurityHeadersMiddleware
from shared.logging_config import get_logger

__all__ = [
    "API_VERSION",
    "app",
    "health_check",
    "lifespan",
]

API_VERSION = "0.1.0"

logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Validate runtime settings and manage the backend asyncpg pool lifecycle."""
    settings = get_settings()
    await init_backend_pool(settings.supabase_db_url)
    logger.info("backend_started", version=API_VERSION, env=settings.env)
    try:
        yield
    finally:
        await close_backend_pool()
        logger.info("backend_shutdown")


app = FastAPI(
    title="Next Level Bot API",
    version=API_VERSION,
    debug=False,
    lifespan=lifespan,
)

app.add_middleware(DynamicCORSMiddleware)
app.add_middleware(SecurityHeadersMiddleware)


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, _exc: Exception) -> JSONResponse:
    """Return a generic 500 JSON error without exposing stack traces."""
    logger.error(
        "unhandled_exception",
        path=request.url.path,
        method=request.method,
        error_type=type(_exc).__name__,
        exc_info=True,
    )
    return JSONResponse(status_code=500, content={"detail": "Internal server error"})


@app.get("/health", tags=["system"])
async def health_check() -> dict[str, str]:
    """Public liveness check with zero database or authentication dependency."""
    return {"status": "ok", "version": API_VERSION}


app.include_router(auth_router, prefix="/api/v1/auth")
