"""Unit tests for canonical reason codes and category mappings."""

import json
import re

from shared.constants import REASON_CATEGORIES, ReasonCode


def test_count_is_34() -> None:
    """Verify all 34 canonical reason codes from RULES.md Section 2 are defined."""
    assert len(list(ReasonCode)) == 34


def test_all_unique() -> None:
    """Verify no duplicate string values exist across ReasonCode members."""
    values = [code.value for code in ReasonCode]
    assert len(values) == len(set(values))


def test_all_uppercase_snake() -> None:
    """Verify every reason code string matches UPPER_SNAKE_CASE."""
    pattern = re.compile(r"^[A-Z][A-Z0-9_]*$")
    for code in ReasonCode:
        assert pattern.match(code.value), f"Invalid reason code format: {code.value}"


def test_every_code_has_category() -> None:
    """Verify every ReasonCode member is mapped in REASON_CATEGORIES."""
    assert set(REASON_CATEGORIES.keys()) == set(ReasonCode)


def test_str_enum_behavior() -> None:
    """Verify str-enum equality and .value access."""
    assert ReasonCode.MISSING_ENV == "MISSING_ENV"
    assert ReasonCode.DATA_STALE.value == "DATA_STALE"


def test_json_serializable() -> None:
    """Verify ReasonCode serializes cleanly to JSON string values."""
    assert json.dumps({"code": ReasonCode.DATA_STALE.value}) == '{"code": "DATA_STALE"}'
    assert json.dumps(ReasonCode.DATA_STALE) == '"DATA_STALE"'
