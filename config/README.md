# Strategy Configurations

Versioned YAML parameters for v1 modes: `strategy_scalping.yaml` (`5m`), `strategy_intraday.yaml` (`15m`), and `strategy_swing.yaml` (`1h`).

## Sections
- `advisory`, `gate`, `regime`, `risk`, and `structure` under top-level `config_version`, `mode`, `timeframe`, and `cycle_seconds`.

## Safety & Governance Rules
- **Hard Caps Override:** Any YAML parameter exceeding `shared/constants/risk_limits.py` is rejected at load time.
- **LLM Quota Scope:** `advisory.llm_calls_per_day_max` is a per-mode ceiling (`<= 30`); Phase 9 enforces `LLM_CALLS_PER_DAY_MAX = 30` globally across all active modes combined.
- **Adding a Strategy:** Implement `Strategy` + `@register` (`docs/TASKS.md` Task 6.3), add `config/strategy_{mode}.yaml`, log an ADR + `config_version` in `docs/MEMORY.md`, and pass backtest + 4-week dry-run.
