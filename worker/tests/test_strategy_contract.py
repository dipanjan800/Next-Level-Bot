"""Unit tests for Task 6.3 Strategy ABC, decorator registry, and regime guards."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock, patch

import pytest

from shared.constants.reason_codes import ReasonCode
from shared.schemas.aliases import Mode, RegimeType
from shared.schemas.candle import Candle
from shared.schemas.config_loader import load_strategy_config
from shared.schemas.strategy_signal import StrategySignal
from shared.schemas.structure import StructureState
from worker.strategy import (
    STRATEGY_REGISTRY,
    RegimeClassification,
    Strategy,
    evaluate_with_guards,
    get_strategy,
    list_registered_modes,
    register,
)


@pytest.fixture
def clean_registry() -> Iterator[None]:
    """Isolate STRATEGY_REGISTRY around each registration test."""
    snapshot = dict(STRATEGY_REGISTRY)
    STRATEGY_REGISTRY.clear()
    try:
        yield
    finally:
        STRATEGY_REGISTRY.clear()
        STRATEGY_REGISTRY.update(snapshot)


def _make_regime(regime: RegimeType) -> RegimeClassification:
    """Build a minimal RegimeClassification for contract/guard tests."""
    return RegimeClassification(
        symbol="ETHUSD",
        mode="scalping",
        regime=regime,
        direction="UP" if regime == "TRENDING" else "FLAT",
        adx_value=30.0 if regime == "TRENDING" else 15.0,
        atr_ratio=1.8 if regime == "HIGH_VOLATILITY" else 1.0,
        ema200_slope=0.01 if regime == "TRENDING" else 0.0,
        hysteresis_state="TREND_ACTIVE" if regime == "TRENDING" else "TREND_INACTIVE",
        upper_tf_regime="TRENDING",
        mtf_aligned=True,
    )


def _make_candles(count: int = 5) -> list[Candle]:
    """Build small ordered candle sequence for pure strategy evaluation tests."""
    start = datetime(2026, 12, 1, 0, 0, tzinfo=UTC)
    return [
        Candle(
            symbol="ETHUSD",
            timeframe="5m",
            ts_utc=start + timedelta(minutes=5 * idx),
            open=3000.0 + idx,
            high=3010.0 + idx,
            low=2990.0 + idx,
            close=3005.0 + idx,
            volume=100.0,
        )
        for idx in range(count)
    ]


class _TestScalpingStrategy(Strategy):
    """Concrete inline test strategy implementing scalping mode."""

    @classmethod
    def mode(cls) -> Mode:
        return "scalping"

    async def evaluate(
        self,
        candles: Sequence[Candle],
        regime: RegimeClassification,
        structure: StructureState | None = None,
    ) -> StrategySignal:
        _ = (candles, structure)
        return StrategySignal(
            signal="LONG" if regime.direction == "UP" else "NONE",
            confidence=0.9 if regime.direction == "UP" else 0.0,
            reason_code=None if regime.direction == "UP" else ReasonCode.REGIME_NO_TRADE,
            strategy_mode=self.mode(),
            config_version=self.config.config_version,
            ts_utc=datetime.now(UTC),
        )


def test_abc_cannot_be_instantiated() -> None:
    """Instantiating Strategy base ABC raises TypeError."""
    cfg = load_strategy_config("scalping")
    with pytest.raises(TypeError):
        Strategy(cfg)  # type: ignore[abstract]


def test_subclass_without_evaluate_raises() -> None:
    """Subclass implementing mode() without evaluate() raises TypeError on instantiation."""

    class _MissingEvaluate(Strategy):
        @classmethod
        def mode(cls) -> Mode:
            return "scalping"

    cfg = load_strategy_config("scalping")
    with pytest.raises(TypeError):
        _MissingEvaluate(cfg)  # type: ignore[abstract]


def test_subclass_without_mode_raises() -> None:
    """Subclass implementing evaluate() without mode() raises TypeError on instantiation."""

    class _MissingMode(Strategy):
        async def evaluate(
            self,
            candles: Sequence[Candle],
            regime: RegimeClassification,
            structure: StructureState | None = None,
        ) -> StrategySignal:
            _ = (candles, regime, structure)
            return StrategySignal(
                signal="NONE",
                confidence=0.0,
                reason_code=ReasonCode.REGIME_NO_TRADE,
                strategy_mode="scalping",
                config_version=self.config.config_version,
                ts_utc=datetime.now(UTC),
            )

    cfg = load_strategy_config("scalping")
    with pytest.raises(TypeError):
        _MissingMode(cfg)  # type: ignore[abstract]


def test_config_mode_mismatch_raises() -> None:
    """Strategy.__init__ raises ValueError when config.mode disagrees with class mode()."""
    swing_cfg = load_strategy_config("swing")
    with pytest.raises(ValueError, match="!= strategy mode"):
        _TestScalpingStrategy(swing_cfg)


def test_valid_strategy_can_be_registered(clean_registry: None) -> None:
    """@register stores concrete Strategy subclass in STRATEGY_REGISTRY under mode()."""
    _ = clean_registry

    @register
    class _RegScalp(_TestScalpingStrategy):
        pass

    assert STRATEGY_REGISTRY["scalping"] is _RegScalp


def test_duplicate_registration_raises(clean_registry: None) -> None:
    """Registering a second class for the same mode raises ValueError."""
    _ = clean_registry
    register(_TestScalpingStrategy)

    class _DuplicateScalp(_TestScalpingStrategy):
        pass

    with pytest.raises(ValueError, match="already registered"):
        register(_DuplicateScalp)


def test_registering_base_strategy_raises(clean_registry: None) -> None:
    """register(Strategy) and non-Strategy classes raise TypeError."""
    _ = clean_registry
    with pytest.raises(TypeError):
        register(Strategy)  # type: ignore[type-abstract]

    class _PlainClass:
        pass

    with pytest.raises(TypeError):
        register(_PlainClass)  # type: ignore[arg-type]


def test_registering_abstract_subclass_raises(clean_registry: None) -> None:
    """Registering an abstract Strategy subclass without evaluate() raises TypeError."""
    _ = clean_registry

    class _AbstractSub(Strategy):
        @classmethod
        def mode(cls) -> Mode:
            return "intraday"

    with pytest.raises(TypeError, match="abstract"):
        register(_AbstractSub)  # type: ignore[type-abstract]


def test_registering_invalid_mode_raises(clean_registry: None) -> None:
    """Registering a strategy returning an unknown mode string raises ValueError."""
    _ = clean_registry

    class _BadModeStrategy(Strategy):
        @classmethod
        def mode(cls) -> Mode:
            return "invalid"  # type: ignore[return-value]

        async def evaluate(
            self,
            candles: Sequence[Candle],
            regime: RegimeClassification,
            structure: StructureState | None = None,
        ) -> StrategySignal:
            _ = (candles, regime, structure)
            return StrategySignal(
                signal="NONE",
                confidence=0.0,
                reason_code=ReasonCode.REGIME_NO_TRADE,
                strategy_mode="invalid",
                config_version=self.config.config_version,
                ts_utc=datetime.now(UTC),
            )

    with pytest.raises(ValueError, match="Invalid mode"):
        register(_BadModeStrategy)


def test_get_strategy_returns_registered_class(clean_registry: None) -> None:
    """get_strategy returns the registered class for a registered mode."""
    _ = clean_registry
    register(_TestScalpingStrategy)
    assert get_strategy("scalping") is _TestScalpingStrategy


def test_get_unregistered_raises_keyerror(clean_registry: None) -> None:
    """get_strategy raises KeyError for an unregistered mode."""
    _ = clean_registry
    with pytest.raises(KeyError):
        get_strategy("intraday")


def test_list_registered_modes(clean_registry: None) -> None:
    """list_registered_modes returns sorted registered mode keys."""
    _ = clean_registry

    @register
    class _SwingStrat(_TestScalpingStrategy):
        @classmethod
        def mode(cls) -> Mode:
            return "swing"

    @register
    class _IntradayStrat(_TestScalpingStrategy):
        @classmethod
        def mode(cls) -> Mode:
            return "intraday"

    assert list_registered_modes() == ["intraday", "swing"]


async def test_evaluate_with_guards_blocks_high_volatility() -> None:
    """HIGH_VOLATILITY returns NONE/REGIME_NO_TRADE without invoking strategy.evaluate()."""
    cfg = load_strategy_config("scalping")
    strategy = _TestScalpingStrategy(cfg)
    mock_eval = MagicMock()
    with patch.object(strategy, "evaluate", new=mock_eval):
        signal = await evaluate_with_guards(
            strategy,
            _make_candles(),
            _make_regime("HIGH_VOLATILITY"),
        )

    mock_eval.assert_not_called()
    assert signal.signal == "NONE"
    assert signal.confidence == 0.0
    assert signal.reason_code == ReasonCode.REGIME_NO_TRADE
    assert signal.strategy_mode == "scalping"
    assert signal.config_version == cfg.config_version


async def test_evaluate_with_guards_blocks_no_trade_zone() -> None:
    """NO_TRADE_ZONE returns NONE/REGIME_NO_TRADE without invoking strategy.evaluate()."""
    cfg = load_strategy_config("scalping")
    strategy = _TestScalpingStrategy(cfg)
    mock_eval = MagicMock()
    with patch.object(strategy, "evaluate", new=mock_eval):
        signal = await evaluate_with_guards(
            strategy,
            _make_candles(),
            _make_regime("NO_TRADE_ZONE"),
        )

    mock_eval.assert_not_called()
    assert signal.signal == "NONE"
    assert signal.reason_code == ReasonCode.REGIME_NO_TRADE


async def test_evaluate_with_guards_calls_strategy_when_trending() -> None:
    """TRENDING passes through evaluate_with_guards to strategy.evaluate()."""
    cfg = load_strategy_config("scalping")
    strategy = _TestScalpingStrategy(cfg)
    signal = await evaluate_with_guards(
        strategy,
        _make_candles(),
        _make_regime("TRENDING"),
    )

    assert signal.signal == "LONG"
    assert signal.confidence == 0.9
    assert signal.reason_code is None


async def test_evaluate_with_guards_passes_through_when_ranging() -> None:
    """RANGING passes through evaluate_with_guards to strategy.evaluate()."""
    cfg = load_strategy_config("scalping")

    class _SpyRangingStrategy(_TestScalpingStrategy):
        async def evaluate(
            self,
            candles: Sequence[Candle],
            regime: RegimeClassification,
            structure: StructureState | None = None,
        ) -> StrategySignal:
            _ = (candles, regime, structure)
            return StrategySignal(
                signal="SHORT",
                confidence=0.65,
                reason_code=None,
                strategy_mode=self.mode(),
                config_version=self.config.config_version,
                ts_utc=datetime.now(UTC),
            )

    signal = await evaluate_with_guards(
        _SpyRangingStrategy(cfg),
        _make_candles(),
        _make_regime("RANGING"),
    )
    assert signal.signal == "SHORT"
    assert signal.confidence == 0.65


async def test_signal_has_config_version_and_strategy_mode() -> None:
    """Returned StrategySignal carries config_version and strategy_mode from Strategy."""
    cfg = load_strategy_config("scalping")
    strategy = _TestScalpingStrategy(cfg)
    guarded = await evaluate_with_guards(strategy, _make_candles(), _make_regime("HIGH_VOLATILITY"))
    evaluated = await evaluate_with_guards(strategy, _make_candles(), _make_regime("TRENDING"))

    assert guarded.config_version == "v1"
    assert guarded.strategy_mode == "scalping"
    assert evaluated.config_version == "v1"
    assert evaluated.strategy_mode == "scalping"


async def test_evaluate_is_pure_no_io() -> None:
    """Pure Strategy.evaluate() performs zero Redis, DB, or HTTP I/O."""
    cfg = load_strategy_config("scalping")
    strategy = _TestScalpingStrategy(cfg)

    with (
        patch("worker.db.get_pool", side_effect=AssertionError("DB touched")),
        patch("shared.redis_client.get_redis", side_effect=AssertionError("Redis touched")),
        patch("httpx.AsyncClient", side_effect=AssertionError("HTTP touched")),
    ):
        signal = await evaluate_with_guards(
            strategy,
            _make_candles(),
            _make_regime("TRENDING"),
        )

    assert signal.signal == "LONG"
