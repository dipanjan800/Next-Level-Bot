"""Unit tests for Task 10.1 client_order_id idempotency, HMAC signing, and TOTP."""

from __future__ import annotations

import hashlib
import hmac
import io
import json
from unittest.mock import patch

import pyotp
import pytest

from shared.logging_config import configure_logging, get_logger
from worker.execution.auth import build_delta_auth_headers, generate_totp_code
from worker.execution.idempotency import CLIENT_ORDER_ID_MAX_LEN, compute_client_order_id

pytestmark = pytest.mark.unit


def test_client_order_id_deterministic_32_chars() -> None:
    """compute_client_order_id returns deterministic 32-char lowercase hex prefix."""
    coid1 = compute_client_order_id("ETHUSD", "2026-12-08T10:00:00+00:00", "LONG")
    coid2 = compute_client_order_id("ETHUSD", "2026-12-08T10:00:00+00:00", "LONG")
    assert coid1 == coid2
    assert len(coid1) == CLIENT_ORDER_ID_MAX_LEN == 32
    assert all(ch in "0123456789abcdef" for ch in coid1)


def test_client_order_id_differs_by_symbol() -> None:
    """Different symbols yield distinct client_order_id values."""
    ts = "2026-12-08T10:00:00+00:00"
    assert compute_client_order_id("ETHUSD", ts, "LONG") != compute_client_order_id(
        "PAXGUSD", ts, "LONG"
    )


def test_client_order_id_differs_by_cycle_ts() -> None:
    """Different cycle timestamps yield distinct client_order_id values."""
    c1 = compute_client_order_id("ETHUSD", "2026-12-08T10:00:00+00:00", "LONG")
    c2 = compute_client_order_id("ETHUSD", "2026-12-08T10:03:00+00:00", "LONG")
    assert c1 != c2


def test_client_order_id_differs_by_side() -> None:
    """LONG vs SHORT yields distinct client_order_id values."""
    ts = "2026-12-08T10:00:00+00:00"
    assert compute_client_order_id("ETHUSD", ts, "LONG") != compute_client_order_id(
        "ETHUSD", ts, "SHORT"
    )


def test_hmac_signature_canonical_format() -> None:
    """HMAC signature matches METHOD + timestamp + path + query_string + body."""
    key_val = "delta_key_id"
    signing_val = "delta_signing_val"
    payload = '{"product_id":1699,"size":1}'
    headers = build_delta_auth_headers(
        key_val,
        signing_val,
        "post",
        "/v2/orders",
        query_string="?states=open",
        body=payload,
        timestamp="1700000000",
    )
    expected_msg = f"POST1700000000/v2/orders?states=open{payload}"
    expected_sig = hmac.new(
        signing_val.encode("utf-8"),
        expected_msg.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()

    assert headers["api-key"] == key_val
    assert headers["timestamp"] == "1700000000"
    assert headers["signature"] == expected_sig
    assert headers["Content-Type"] == "application/json"
    assert "User-Agent" in headers


def test_hmac_signature_matches_reference() -> None:
    """Fixed timestamp/path reference vector matches precomputed SHA-256 hex digest."""
    body = '{"product_id":27,"size":1,"side":"buy","order_type":"market_order"}'
    headers = build_delta_auth_headers(
        "ref_key",
        "ref_hmac_material",
        "POST",
        "/v2/orders",
        query_string="",
        body=body,
        timestamp="1733650000",
    )
    expected = hmac.new(
        b"ref_hmac_material",
        f"POST1733650000/v2/orders{body}".encode(),
        hashlib.sha256,
    ).hexdigest()
    assert headers["signature"] == expected
    assert len(headers["signature"]) == 64


def test_totp_conditional_when_secret_set() -> None:
    """X-TOTP header matches pyotp RFC 6238 output when a valid base32 seed is supplied."""
    # RFC 6238 160-bit base32 test key ("12345678901234567890")
    seed = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
    with patch("pyotp.TOTP.now", return_value="123456") as mock_now:
        headers = build_delta_auth_headers(
            "k",
            "s",
            "POST",
            "/v2/orders",
            totp_secret=seed,
            timestamp="1700000000",
        )
    mock_now.assert_called_once()
    assert headers["X-TOTP"] == "123456"

    # RFC 6238 sanity check on generate_totp_code format & official t=59 test vector
    code = generate_totp_code(seed)
    assert len(code) == 6
    assert code.isdigit()
    assert pyotp.TOTP(seed).at(59) == "287082"


def test_totp_omitted_when_secret_unset() -> None:
    """X-TOTP header is omitted when totp_secret is None, empty, or REPLACE_ME."""
    for unset in (None, "", "   ", "REPLACE_ME"):
        headers = build_delta_auth_headers(
            "k",
            "s",
            "POST",
            "/v2/orders",
            totp_secret=unset,
            timestamp="1700000000",
        )
        assert "X-TOTP" not in headers


def test_totp_not_logged() -> None:
    """Structlog redaction strips totp/signature/api_secret fields if passed to logger."""
    buf = io.StringIO()
    configure_logging(json_format=True, stream=buf)
    log = get_logger("test.totp")
    seed = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
    otp_val = generate_totp_code(seed)
    pub_id = "pub_1"

    log.info("auth_debug", api_key=pub_id, totp_code=otp_val, api_secret=seed)
    raw = buf.getvalue()
    parsed = json.loads(raw.strip())
    assert seed not in raw
    assert otp_val not in raw
    assert parsed["api_key"] == "[REDACTED]"
    assert parsed["totp_code"] == "[REDACTED]"
    assert parsed["api_secret"] == "[REDACTED]"
