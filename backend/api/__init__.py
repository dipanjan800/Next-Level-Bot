"""FastAPI REST API route modules."""

from __future__ import annotations

from backend.api.auth import router as auth_router

__all__ = ["auth_router"]
