"""Delta Exchange India order execution package."""

from worker.execution.api_errors import (
    API_ERROR_COUNTER_KEY,
    KILL_API_ERRORS_THRESHOLD,
    KILL_SL_TP_VERIFY_THRESHOLD,
    SL_TP_VERIFY_KEY,
    get_consecutive_errors,
    record_order_failure,
    record_order_success,
    record_sl_tp_verify_api_error,
    record_sl_tp_verify_success,
    reset_sl_tp_verify_counter,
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
    close_filled_trade_from_fills,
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
    compute_emergency_close_id,
    is_client_order_id_used,
)
from worker.execution.liquidation_monitor import (
    LIQUIDATION_MONITOR_INTERVAL_SECONDS,
    check_liquidation_proximity,
    compute_liquidation_distance,
    emergency_close_position,
    monitor_liquidations,
)
from worker.execution.models import BracketExecutionError, OrderResult
from worker.execution.position_verifier import (
    MIN_SL_TP_VERIFY_AGE_SECONDS,
    reconcile_positions,
    verify_sl_tp_present,
)

__all__ = [
    "API_ERROR_COUNTER_KEY",
    "CLIENT_ORDER_ID_MAX_LEN",
    "DEFAULT_STOP_TRIGGER_METHOD",
    "KILL_API_ERRORS_THRESHOLD",
    "KILL_SL_TP_VERIFY_THRESHOLD",
    "LIQUIDATION_MONITOR_INTERVAL_SECONDS",
    "MIN_SL_TP_VERIFY_AGE_SECONDS",
    "RECONCILE_INTERVAL_SECONDS",
    "SL_TP_VERIFY_KEY",
    "BracketExecutionError",
    "DeltaOrderClient",
    "OrderResult",
    "build_delta_auth_headers",
    "check_liquidation_proximity",
    "close_filled_trade_from_fills",
    "compute_client_order_id",
    "compute_emergency_close_id",
    "compute_liquidation_distance",
    "compute_realized_pnl",
    "compute_total_fees",
    "emergency_close_position",
    "generate_totp_code",
    "get_consecutive_errors",
    "get_default_delta_client",
    "is_client_order_id_used",
    "monitor_liquidations",
    "poll_closing_fills",
    "poll_order_status",
    "poll_position",
    "reconcile_orders_and_positions",
    "reconcile_positions",
    "record_order_failure",
    "record_order_success",
    "record_sl_tp_verify_api_error",
    "record_sl_tp_verify_success",
    "reset_sl_tp_verify_counter",
    "set_default_delta_client",
    "snap_leverage",
    "verify_sl_tp_present",
]
