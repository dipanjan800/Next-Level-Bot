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
from decimal import Decimal, InvalidOperation
from typing import Any, Literal
from urllib.parse import urlencode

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
_CANCEL_ALL_ORDERS_PATH = "/v2/orders/all"
_POSITIONS_PATH = "/v2/positions"
_MARGINED_POSITIONS_PATH = "/v2/positions/margined"
_FILLS_PATH = "/v2/fills"
_TICKERS_PATH_PREFIX = "/v2/tickers"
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

    async def _send_signed_json(
        self,
        method: Literal["POST", "DELETE"],
        path: str,
        body: dict[str, Any],
        *,
        scope: str,
    ) -> dict[str, Any]:
        """Execute a single zero-retry signed JSON request and validate JSON success."""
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
            method,
            path,
            body=body_str,
            totp_secret=self._totp_secret,
        )
        url = f"{self._base_url}{path}"

        try:
            response = await self._http.request(
                method,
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

    async def _post_signed(
        self,
        path: str,
        body: dict[str, Any],
        *,
        scope: str,
    ) -> dict[str, Any]:
        """Execute a single zero-retry signed POST request."""
        return await self._send_signed_json("POST", path, body, scope=scope)

    async def _delete_signed(
        self,
        path: str,
        body: dict[str, Any],
        *,
        scope: str,
    ) -> dict[str, Any] | None:
        """Execute a fail-soft signed DELETE request, logging Warning on failure."""
        try:
            return await self._send_signed_json("DELETE", path, body, scope=scope)
        except BracketExecutionError as exc:
            logger.warning(
                "delta_delete_failed",
                path=path,
                scope=scope,
                reason=exc.reason,
                http_status=exc.http_status,
            )
            return None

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

    async def _get_signed(
        self,
        path: str,
        *,
        query_params: dict[str, str | int] | None = None,
        scope: str,
    ) -> dict[str, Any] | None:
        """Execute a read-only signed GET request (fail-soft returning None, no KILL count)."""
        if self._rate_limiter is not None and not await self._rate_limiter.acquire(
            weight=1,
            scope=scope,
        ):
            logger.warning("delta_get_rate_limited", path=path, scope=scope)
            return None

        query_string = f"?{urlencode(query_params)}" if query_params else ""
        headers = build_delta_auth_headers(
            self._api_key,
            self._api_secret,
            "GET",
            path,
            query_string=query_string,
            body="",
            totp_secret=self._totp_secret,
        )
        url = f"{self._base_url}{path}{query_string}"

        try:
            response = await self._http.get(
                url,
                headers=headers,
                timeout=DELTA_REST_TIMEOUT_SEC,
            )
        except httpx.TimeoutException:
            logger.warning("delta_get_timeout", path=path, scope=scope)
            return None
        except httpx.HTTPError as exc:
            logger.warning(
                "delta_get_transport_error",
                path=path,
                scope=scope,
                error_type=type(exc).__name__,
            )
            return None

        if response.status_code >= 400:
            logger.warning(
                "delta_get_http_error",
                path=path,
                scope=scope,
                http_status=response.status_code,
            )
            return None

        try:
            data = response.json()
        except ValueError:
            logger.warning("delta_get_invalid_json", path=path, scope=scope)
            return None

        if not isinstance(data, dict) or not data.get("success"):
            logger.warning("delta_get_api_error", path=path, scope=scope)
            return None
        return data

    async def get_order(self, order_id: str | int) -> dict[str, Any] | None:
        """Fetch single Delta order status via GET /v2/orders/{id}; returns None on error."""
        data = await self._get_signed(f"{_ORDERS_PATH}/{order_id}", scope=f"order_{order_id}")
        if data is None:
            return None
        result = data.get("result")
        return result if isinstance(result, dict) else None

    async def get_position(self, product_id: int) -> dict[str, Any] | None:
        """Fetch active position for product_id; returns {} when flat, None on API error."""
        data = await self._get_signed(
            _POSITIONS_PATH,
            query_params={"product_id": product_id},
            scope=f"pos_{product_id}",
        )
        if data is None:
            return None
        result = data.get("result")
        if result is None:
            return {}
        if isinstance(result, list):
            for item in result:
                if isinstance(item, dict) and Decimal(str(item.get("size", 0))) != 0:
                    return item
            return {}
        if isinstance(result, dict):
            return result if Decimal(str(result.get("size", 0))) != 0 else {}
        return {}

    async def get_fills(
        self,
        product_id: int,
        start_time_us: int | None = None,
    ) -> list[dict[str, Any]] | None:
        """Fetch user execution fills via GET /v2/fills; returns None on API error."""
        params: dict[str, str | int] = {"product_id": product_id}
        if start_time_us is not None:
            params["start_time"] = start_time_us
        data = await self._get_signed(
            _FILLS_PATH,
            query_params=params,
            scope=f"fills_{product_id}",
        )
        if data is None:
            return None
        result = data.get("result")
        if not isinstance(result, list):
            return []
        return [item for item in result if isinstance(item, dict)]

    async def get_open_orders(self, product_id: int) -> list[dict[str, Any]] | None:
        """Fetch open & pending orders for product_id via GET /v2/orders; None on error."""
        data = await self._get_signed(
            _ORDERS_PATH,
            query_params={"product_id": product_id, "states": "open,pending"},
            scope=f"open_orders_{product_id}",
        )
        if data is None:
            return None
        result = data.get("result")
        if not isinstance(result, list):
            return []
        return [item for item in result if isinstance(item, dict)]

    async def get_margined_positions(
        self,
        product_id: int | None = None,
    ) -> list[dict[str, Any]] | None:
        """Fetch margined positions (with liquidation_price); returns None on API error."""
        params: dict[str, str | int] | None = (
            {"product_id": product_id} if product_id is not None else None
        )
        scope = f"margined_pos_{product_id}" if product_id is not None else "margined_pos_all"
        data = await self._get_signed(
            _MARGINED_POSITIONS_PATH,
            query_params=params,
            scope=scope,
        )
        if data is None:
            return None
        result = data.get("result")
        if isinstance(result, list):
            return [item for item in result if isinstance(item, dict)]
        if isinstance(result, dict):
            return [result]
        return []

    async def get_mark_price(self, symbol: str) -> Decimal | None:
        """Fetch latest mark_price via public GET /v2/tickers/{symbol}; None on error."""
        if self._rate_limiter is not None and not await self._rate_limiter.acquire(
            weight=1,
            scope=f"ticker_{symbol}",
        ):
            logger.warning("delta_ticker_rate_limited", symbol=symbol)
            return None

        url = f"{self._base_url}{_TICKERS_PATH_PREFIX}/{symbol}"
        try:
            response = await self._http.get(
                url,
                headers={"Accept": "application/json"},
                timeout=DELTA_REST_TIMEOUT_SEC,
            )
        except httpx.TimeoutException:
            logger.warning("delta_ticker_timeout", symbol=symbol)
            return None
        except httpx.HTTPError as exc:
            logger.warning(
                "delta_ticker_transport_error",
                symbol=symbol,
                error_type=type(exc).__name__,
            )
            return None

        if response.status_code >= 400:
            logger.warning(
                "delta_ticker_http_error", symbol=symbol, http_status=response.status_code
            )
            return None

        try:
            data = response.json()
        except ValueError:
            logger.warning("delta_ticker_invalid_json", symbol=symbol)
            return None

        result = data.get("result") if isinstance(data, dict) else None
        raw_mark = result.get("mark_price") if isinstance(result, dict) else None
        if raw_mark is None:
            return None
        try:
            mark = Decimal(str(raw_mark))
        except (InvalidOperation, ValueError):
            return None
        return mark if mark > 0 else None

    async def place_market_close_order(
        self,
        product_id: int,
        close_side: Literal["buy", "sell"],
        qty: int,
        client_order_id: str,
        *,
        symbol: str = "",
    ) -> OrderResult:
        """Place a single zero-retry reduce-only market order to emergency-close a position."""
        if product_id <= 0:
            raise BracketExecutionError(reason="invalid_product_id")
        if qty <= 0:
            raise BracketExecutionError(reason="invalid_qty")

        body: dict[str, Any] = {
            "product_id": product_id,
            "size": qty,
            "side": close_side,
            "order_type": "market_order",
            "reduce_only": True,
            "client_order_id": client_order_id,
        }
        data = await self._post_signed(
            _ORDERS_PATH,
            body,
            scope=symbol or f"emergency_{product_id}",
        )
        result = data.get("result")
        if not isinstance(result, dict) or result.get("id") is None:
            raise BracketExecutionError(
                reason="missing_order_id",
                delta_error=str(data)[:_ERROR_TEXT_MAX_LEN],
            )
        raw_state = result.get("state")
        res_symbol = str(result.get("product_symbol") or symbol or f"PRODUCT_{product_id}")
        position_side: Literal["LONG", "SHORT"] = "LONG" if close_side == "sell" else "SHORT"
        return OrderResult(
            client_order_id=client_order_id,
            broker_order_id=int(result["id"]),
            symbol=res_symbol,
            side=position_side,
            qty=qty,
            status="submitted",
            raw_state=str(raw_state) if raw_state is not None else "unknown",
            submitted_at=datetime.now(UTC),
            error_detail=None,
        )

    async def cancel_all_product_orders(self, product_id: int) -> bool:
        """Cancel all open/pending orders for product_id via DELETE /v2/orders/all."""
        if product_id <= 0:
            return False
        data = await self._delete_signed(
            _CANCEL_ALL_ORDERS_PATH,
            {"product_id": product_id},
            scope=f"cancel_all_{product_id}",
        )
        return data is not None
