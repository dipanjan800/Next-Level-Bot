# Shared Schemas

Pydantic v2 contracts and type aliases (`GateSnapshot`, `Regime`, `StructureState`).

## Imports
- Python: `from shared.schemas import GateSnapshot, Regime, StructureState`
- Aliases: `from shared.schemas.aliases import Mode, RegimeType, SignalSide`

## Conventions
- All `ts_utc` fields require timezone-aware UTC `datetime` (`offset == 0`).
- Money fields use `Decimal`; indicators and confidence use `float`.
- **Rule:** Snapshots are immutable point-in-time records — never mutate a snapshot row; write a new one.

## Loading Strategy Config
- `from shared.schemas import load_strategy_config`
- `cfg = load_strategy_config("scalping")` (reads `config/strategy_scalping.yaml`)
- Returns frozen `StrategyConfig`; hard-cap violations raise `pydantic.ValidationError` at load time.
