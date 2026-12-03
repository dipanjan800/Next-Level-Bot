# Shared Schemas

Pydantic v2 contracts and type aliases (`GateSnapshot`, `Regime`, `StructureState`).

## Imports
- Python: `from shared.schemas import GateSnapshot, Regime, StructureState`
- Aliases: `from shared.schemas.aliases import Mode, RegimeType, SignalSide`

## Conventions
- All `ts_utc` fields require timezone-aware UTC `datetime` (`offset == 0`).
- Money fields use `Decimal` (deferred to Task 1.2b; indicators here use `float`).
- **Rule:** Snapshots are immutable point-in-time records — never mutate a snapshot row; write a new one.
