"""Delta Exchange India order execution package."""

from worker.execution.api_errors import (
    API_ERROR_COUNTER_KEY,
    KILL_API_ERRORS_THRESHOLD,
    get_consecutive_errors,
    record_order_failure,
    record_order_success,
)
from worker.execution.auth import build_delta_auth_headers, generate_totp_code
from worker.execution.delta_orders import (
    DEFAULT_STOP_TRIGGER_METHOD,
    DeltaOrderClient,
    get_default_delta_client,
    set_default_delta_client,
    snap_leverage,
)
from worker.execution.fill_detector import (
    RECONCILE_INTERVAL_SECONDS,
    compute_realized_pnl,
    compute_total_fees,
    poll_closing_fills,
    poll_order_status,
    poll_position,
    reconcile_orders_and_positions,
)
from worker.execution.idempotency import (
    CLIENT_ORDER_ID_MAX_LEN,
    compute_client_order_id,
    is_client_order_id_used,
)
from worker.execution.models import BracketExecutionError, OrderResult

__all__ = [
    "API_ERROR_COUNTER_KEY",
    "CLIENT_ORDER_ID_MAX_LEN",
    "DEFAULT_STOP_TRIGGER_METHOD",
    "KILL_API_ERRORS_THRESHOLD",
    "RECONCILE_INTERVAL_SECONDS",
    "BracketExecutionError",
    "DeltaOrderClient",
    "OrderResult",
    "build_delta_auth_headers",
    "compute_client_order_id",
    "compute_realized_pnl",
    "compute_total_fees",
    "generate_totp_code",
    "get_consecutive_errors",
    "get_default_delta_client",
    "is_client_order_id_used",
    "poll_closing_fills",
    "poll_order_status",
    "poll_position",
    "reconcile_orders_and_positions",
    "record_order_failure",
    "record_order_success",
    "set_default_delta_client",
    "snap_leverage",
]
