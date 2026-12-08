"""Async Delta Exchange India execution client for atomic bracket order placement.

Enforces docs/RULES.md Section 4 safety guarantees:
- Zero automatic retries on order submission or leverage calls.
- Fail-closed 30s explicit HTTP timeout on every Delta REST call.
- Optional Redis rate limiter check prior to each outbound request.
- Sets order leverage per product BEFORE placing the bracket order.
"""

from __future__ import annotations

import json
import os
from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import httpx

from shared.constants.reason_codes import ReasonCode
from shared.logging_config import get_logger
from shared.redis_client import DeltaRateLimiter
from worker.data.rest_client import DELTA_REST_TIMEOUT_SEC, resolve_rest_url
from worker.execution.auth import build_delta_auth_headers
from worker.execution.models import BracketExecutionError, OrderResult
from worker.risk.models import PositionIntent, ProductInfo

__all__ = [
    "DEFAULT_STOP_TRIGGER_METHOD",
    "DeltaOrderClient",
    "get_default_delta_client",
    "set_default_delta_client",
    "snap_leverage",
]

DEFAULT_STOP_TRIGGER_METHOD = "mark_price"
_ORDERS_PATH = "/v2/orders"
_ENV_PLACEHOLDER = "REPLACE_ME"
_ERROR_TEXT_MAX_LEN = 500

_default_client: DeltaOrderClient | None = None

logger = get_logger(__name__)


def set_default_delta_client(client: DeltaOrderClient | None) -> None:
    """Register or clear process-wide DeltaOrderClient singleton for cycle execution."""
    global _default_client
    _default_client = client


def get_default_delta_client() -> DeltaOrderClient | None:
    """Return process-wide DeltaOrderClient singleton if initialized."""
    return _default_client


def snap_leverage(intent_leverage: Decimal, slider_values: Sequence[int]) -> int:
    """Snap down to nearest valid slider leverage; floor prevents over-leverage."""
    valid = sorted(slider_values)
    if not valid:
        raise ValueError("slider_values must not be empty")
    for val in reversed(valid):
        if Decimal(val) <= intent_leverage:
            return val
    return valid[0]


class DeltaOrderClient:
    """Async REST client setting leverage and submitting atomic Delta bracket orders."""

    def __init__(
        self,
        base_url: str | None = None,
        api_key: str = "",
        api_secret: str = "",
        totp_secret: str | None = None,
        http_client: httpx.AsyncClient | None = None,
        rate_limiter: DeltaRateLimiter | None = None,
    ) -> None:
        resolved_key = api_key.strip()
        resolved_secret = api_secret.strip()
        if not resolved_key or resolved_key == _ENV_PLACEHOLDER:
            raise RuntimeError(f"{ReasonCode.MISSING_ENV}: DELTA_API_KEY")
        if not resolved_secret or resolved_secret == _ENV_PLACEHOLDER:
            raise RuntimeError(f"{ReasonCode.MISSING_ENV}: DELTA_API_SECRET")

        resolved_url = base_url if base_url is not None else resolve_rest_url()
        self._base_url = resolved_url.rstrip("/")
        self._api_key = resolved_key
        self._api_secret = resolved_secret
        cleaned_totp = totp_secret.strip() if totp_secret is not None else ""
        self._totp_secret = (
            cleaned_totp if cleaned_totp and cleaned_totp != _ENV_PLACEHOLDER else None
        )
        self._owns_client = http_client is None
        self._http = (
            http_client
            if http_client is not None
            else httpx.AsyncClient(timeout=DELTA_REST_TIMEOUT_SEC)
        )
        self._rate_limiter = rate_limiter

    @classmethod
    def from_env(
        cls,
        *,
        base_url: str | None = None,
        http_client: httpx.AsyncClient | None = None,
        rate_limiter: DeltaRateLimiter | None = None,
    ) -> DeltaOrderClient:
        """Construct DeltaOrderClient using DELTA_API_KEY, DELTA_API_SECRET, DELTA_TOTP_SECRET."""
        return cls(
            base_url=base_url,
            api_key=os.environ.get("DELTA_API_KEY", ""),
            api_secret=os.environ.get("DELTA_API_SECRET", ""),
            totp_secret=os.environ.get("DELTA_TOTP_SECRET"),
            http_client=http_client,
            rate_limiter=rate_limiter,
        )

    async def close(self) -> None:
        """Close the underlying httpx.AsyncClient if owned by this instance."""
        if self._owns_client:
            await self._http.aclose()

    async def _post_signed(
        self,
        path: str,
        body: dict[str, Any],
        *,
        scope: str,
    ) -> dict[str, Any]:
        """Execute a single zero-retry signed POST request and validate JSON success."""
        if self._rate_limiter is not None and not await self._rate_limiter.acquire(
            weight=1,
            scope=scope,
        ):
            raise BracketExecutionError(reason="rate_limit_exceeded")

        # Sign exact wire bytes so signature matches HTTP body byte-for-byte.
        body_str = json.dumps(body, separators=(",", ":"))
        headers = build_delta_auth_headers(
            self._api_key,
            self._api_secret,
            "POST",
            path,
            body=body_str,
            totp_secret=self._totp_secret,
        )
        url = f"{self._base_url}{path}"

        try:
            response = await self._http.post(
                url,
                content=body_str,
                headers=headers,
                timeout=DELTA_REST_TIMEOUT_SEC,
            )
        except httpx.TimeoutException as exc:
            raise BracketExecutionError(
                reason="request_timeout",
                delta_error=str(exc)[:_ERROR_TEXT_MAX_LEN],
            ) from exc
        except httpx.HTTPError as exc:
            raise BracketExecutionError(
                reason="http_transport_error",
                delta_error=f"{type(exc).__name__}: {exc}"[:_ERROR_TEXT_MAX_LEN],
            ) from exc

        if response.status_code >= 400:
            raise BracketExecutionError(
                reason=f"http_{response.status_code}",
                http_status=response.status_code,
                delta_error=response.text[:_ERROR_TEXT_MAX_LEN],
            )

        try:
            data = response.json()
        except ValueError as exc:
            raise BracketExecutionError(
                reason="invalid_json",
                http_status=response.status_code,
                delta_error=response.text[:_ERROR_TEXT_MAX_LEN],
            ) from exc

        if not isinstance(data, dict) or not data.get("success"):
            err = data.get("error", "") if isinstance(data, dict) else data
            raise BracketExecutionError(
                reason="api_error",
                http_status=response.status_code,
                delta_error=str(err)[:_ERROR_TEXT_MAX_LEN],
            )
        return data

    async def set_leverage(
        self,
        product_id: int,
        leverage: int | Decimal,
        *,
        slider_values: Sequence[int] | None = None,
        symbol: str | None = None,
    ) -> None:
        """Set target order leverage on Delta before order submission (fail-closed).

        Production callers MUST pass ``slider_values`` (from ProductInfo) so fractional
        or non-step leverages floor safely onto valid exchange slider values.
        """
        if product_id <= 0:
            raise BracketExecutionError(reason="invalid_product_id")
        if leverage <= 0:
            raise BracketExecutionError(reason="invalid_leverage")

        target_leverage: int | Decimal = leverage
        if slider_values is None:
            logger.warning(
                "set_leverage_called_without_sliders",
                product_id=product_id,
                symbol=symbol,
                leverage=str(leverage),
            )
        else:
            snapped = snap_leverage(Decimal(leverage), slider_values)
            if Decimal(snapped) != Decimal(leverage):
                logger.info(
                    "leverage_snapped",
                    symbol=symbol,
                    product_id=product_id,
                    original=str(leverage),
                    snapped=snapped,
                )
            target_leverage = snapped

        path = f"/v2/products/{product_id}/orders/leverage"
        await self._post_signed(
            path,
            {"leverage": str(target_leverage)},
            scope=f"product_{product_id}_leverage",
        )

    async def place_bracket_order(
        self,
        intent: PositionIntent,
        product: ProductInfo,
        client_order_id: str,
        order_type: str = "limit_order",
        time_in_force: str = "ioc",
    ) -> OrderResult:
        """Snap leverage to exchange slider steps, sync leverage, then place bracket order."""
        await self.set_leverage(
            product.product_id,
            intent.leverage,
            slider_values=product.leverage_slider_values,
            symbol=product.symbol,
        )

        body: dict[str, Any] = {
            "product_id": product.product_id,
            "size": intent.qty,
            "side": "buy" if intent.side == "LONG" else "sell",
            "order_type": order_type,
            "time_in_force": time_in_force,
            "client_order_id": client_order_id,
            "bracket_stop_loss_price": str(intent.sl_price_usd),
            "bracket_take_profit_price": str(intent.tp_price_usd),
            "bracket_stop_trigger_method": DEFAULT_STOP_TRIGGER_METHOD,
        }
        if order_type == "limit_order":
            body["limit_price"] = str(intent.entry_price_usd)

        data = await self._post_signed(_ORDERS_PATH, body, scope=intent.symbol)
        result = data.get("result")
        if not isinstance(result, dict) or result.get("id") is None:
            raise BracketExecutionError(
                reason="missing_order_id",
                delta_error=str(data)[:_ERROR_TEXT_MAX_LEN],
            )

        raw_state = result.get("state")
        return OrderResult(
            client_order_id=client_order_id,
            broker_order_id=int(result["id"]),
            symbol=intent.symbol,
            side=intent.side,
            qty=intent.qty,
            status="submitted",
            raw_state=str(raw_state) if raw_state is not None else "unknown",
            submitted_at=datetime.now(UTC),
            error_detail=None,
        )
