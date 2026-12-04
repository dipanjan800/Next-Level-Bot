-- 0001_core_trading_tables.sql
-- Immutable initial migration for the 6 core trading audit tables.
-- All timestamps are stored as TIMESTAMPTZ (UTC). RLS policies live separately in /db/policies/.
--
-- Timestamp convention:
--   ts_utc     = event time (when worker computed this snapshot / when advisory was generated)
--   created_at = DB insert time (when this row was written)
-- Snapshots from the same cycle share ts_utc within milliseconds. Join across
-- gate/regime/structure/advisory tables via (symbol, mode, ts_utc::DATE) or compare
-- ts_utc against decisions.cycle_ts.
-- trades.opened_at is the equivalent event time for the trades table.

CREATE TABLE trades (
    id BIGSERIAL PRIMARY KEY,
    client_order_id TEXT NOT NULL UNIQUE,
    symbol TEXT NOT NULL CHECK (length(symbol) BETWEEN 1 AND 20),
    mode TEXT NOT NULL CHECK (mode IN ('scalping', 'intraday', 'swing')),
    side TEXT NOT NULL CHECK (side IN ('LONG', 'SHORT')),
    qty NUMERIC(20, 8) NOT NULL CHECK (qty > 0),
    entry_price NUMERIC(20, 6) NOT NULL CHECK (entry_price > 0),
    sl_price NUMERIC(20, 6) NOT NULL CHECK (sl_price > 0),
    tp_price NUMERIC(20, 6) NOT NULL CHECK (tp_price > 0),
    leverage NUMERIC(5, 2) NOT NULL CHECK (leverage > 0 AND leverage <= 5),
    status TEXT NOT NULL CHECK (status IN ('OPEN', 'FILLED', 'CLOSED', 'CANCELLED')),
    broker_order_id TEXT,
    realized_pnl NUMERIC(15, 2),
    fees NUMERIC(15, 4) NOT NULL DEFAULT 0 CHECK (fees >= 0),
    config_version TEXT NOT NULL CHECK (config_version ~ '^v[0-9]+$'),
    opened_at TIMESTAMPTZ NOT NULL,
    closed_at TIMESTAMPTZ CHECK (closed_at IS NULL OR closed_at >= opened_at),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT chk_trades_bracket_geometry CHECK (
        (side = 'LONG' AND sl_price < entry_price AND entry_price < tp_price)
        OR (side = 'SHORT' AND tp_price < entry_price AND entry_price < sl_price)
    )
);

COMMENT ON TABLE trades IS 'Executed and open futures bracket trades with SL/TP geometry and realized PnL.';

CREATE INDEX idx_trades_symbol_mode_opened_at ON trades (symbol, mode, opened_at DESC);
CREATE INDEX idx_trades_open_status ON trades (status) WHERE status = 'OPEN';

CREATE TABLE decisions (
    id BIGSERIAL PRIMARY KEY,
    cycle_ts TIMESTAMPTZ NOT NULL,
    symbol TEXT NOT NULL CHECK (length(symbol) BETWEEN 1 AND 20),
    mode TEXT NOT NULL CHECK (mode IN ('scalping', 'intraday', 'swing')),
    outcome TEXT NOT NULL CHECK (outcome IN ('ENTER', 'ABORT')),
    reason_code TEXT NOT NULL CHECK (length(reason_code) >= 1),
    config_version TEXT NOT NULL CHECK (config_version ~ '^v[0-9]+$'),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

COMMENT ON TABLE decisions IS 'Per-cycle ENTER/ABORT decision log with canonical reason code and config version.';

CREATE INDEX idx_decisions_symbol_mode_cycle_ts ON decisions (symbol, mode, cycle_ts DESC);

CREATE TABLE gate_snapshots (
    id BIGSERIAL PRIMARY KEY,
    symbol TEXT NOT NULL CHECK (length(symbol) BETWEEN 1 AND 20),
    mode TEXT NOT NULL CHECK (mode IN ('scalping', 'intraday', 'swing')),
    adx NUMERIC(6, 2) NOT NULL CHECK (adx >= 0 AND adx <= 100),
    choppiness NUMERIC(6, 2) NOT NULL CHECK (choppiness >= 0 AND choppiness <= 100),
    atr NUMERIC(15, 6) NOT NULL CHECK (atr >= 0),
    rvol NUMERIC(10, 4) NOT NULL CHECK (rvol >= 0),
    bb_width NUMERIC(10, 6) NOT NULL CHECK (bb_width >= 0),
    passed BOOLEAN NOT NULL,
    reason_code TEXT,
    config_version TEXT NOT NULL CHECK (config_version ~ '^v[0-9]+$'),
    ts_utc TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT chk_gate_snapshots_reason_required CHECK (passed OR reason_code IS NOT NULL)
);

COMMENT ON TABLE gate_snapshots IS 'Deterministic pre-trade gate indicator snapshots and pass/block outcomes.';

CREATE INDEX idx_gate_snapshots_symbol_mode_cfg_ts_utc
    ON gate_snapshots (symbol, mode, config_version, ts_utc DESC);

CREATE TABLE regime_snapshots (
    id BIGSERIAL PRIMARY KEY,
    symbol TEXT NOT NULL CHECK (length(symbol) BETWEEN 1 AND 20),
    mode TEXT NOT NULL CHECK (mode IN ('scalping', 'intraday', 'swing')),
    regime TEXT NOT NULL CHECK (
        regime IN ('TRENDING', 'RANGING', 'HIGH_VOLATILITY', 'NO_TRADE_ZONE')
    ),
    adx_value NUMERIC(6, 2) NOT NULL CHECK (adx_value >= 0 AND adx_value <= 100),
    hysteresis_state TEXT NOT NULL CHECK (length(hysteresis_state) BETWEEN 1 AND 40),
    upper_tf_regime TEXT CHECK (
        upper_tf_regime IS NULL
        OR upper_tf_regime IN ('TRENDING', 'RANGING', 'HIGH_VOLATILITY', 'NO_TRADE_ZONE')
    ),
    mtf_aligned BOOLEAN NOT NULL,
    config_version TEXT NOT NULL CHECK (config_version ~ '^v[0-9]+$'),
    ts_utc TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

COMMENT ON TABLE regime_snapshots IS 'Market regime classifications with ADX hysteresis state and upper-TF alignment.';

CREATE INDEX idx_regime_snapshots_symbol_mode_cfg_ts_utc
    ON regime_snapshots (symbol, mode, config_version, ts_utc DESC);

CREATE TABLE structure_signals (
    id BIGSERIAL PRIMARY KEY,
    symbol TEXT NOT NULL CHECK (length(symbol) BETWEEN 1 AND 20),
    mode TEXT NOT NULL CHECK (mode IN ('scalping', 'intraday', 'swing')),
    signal_type TEXT NOT NULL CHECK (signal_type IN ('LONG', 'SHORT', 'NONE')),
    sweep_type TEXT CHECK (sweep_type IS NULL OR sweep_type IN ('bullish', 'bearish')),
    sweep_level NUMERIC(20, 6) CHECK (sweep_level IS NULL OR sweep_level >= 0),
    ob_high NUMERIC(20, 6) CHECK (ob_high IS NULL OR ob_high >= 0),
    ob_low NUMERIC(20, 6) CHECK (ob_low IS NULL OR ob_low >= 0),
    confluence_score NUMERIC(4, 3) CHECK (
        confluence_score IS NULL OR (confluence_score >= 0 AND confluence_score <= 1)
    ),
    confluence_passed BOOLEAN NOT NULL,
    reason_code TEXT,
    ts_utc TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT chk_structure_signals_none_reason CHECK (
        signal_type <> 'NONE' OR reason_code IS NOT NULL
    ),
    CONSTRAINT chk_structure_signals_ob_bounds CHECK (
        ob_low IS NULL OR ob_high IS NULL OR ob_low < ob_high
    ),
    CONSTRAINT chk_structure_signals_directional_ob CHECK (
        signal_type NOT IN ('LONG', 'SHORT') OR (ob_low IS NOT NULL AND ob_high IS NOT NULL)
    )
);

COMMENT ON TABLE structure_signals IS 'pyvsmc liquidity-sweep and order-block confluence signals for chart overlays.';

CREATE INDEX idx_structure_signals_symbol_mode_ts_utc
    ON structure_signals (symbol, mode, ts_utc DESC);

CREATE TABLE advisories (
    id BIGSERIAL PRIMARY KEY,
    symbol TEXT NOT NULL CHECK (length(symbol) BETWEEN 1 AND 20),
    mode TEXT NOT NULL CHECK (mode IN ('scalping', 'intraday', 'swing')),
    decision TEXT NOT NULL CHECK (decision IN ('TRADE', 'NO_TRADE', 'VETO')),
    bull_view TEXT,
    bear_view TEXT,
    risk_note TEXT,
    summary TEXT NOT NULL CHECK (length(summary) BETWEEN 1 AND 4000),
    provider TEXT NOT NULL CHECK (
        provider IN ('openrouter', 'ollama', 'deterministic_template')
    ),
    prompt_version TEXT NOT NULL CHECK (prompt_version ~ '^p[0-9]+$'),
    fallback_used BOOLEAN NOT NULL,
    config_version TEXT NOT NULL CHECK (config_version ~ '^v[0-9]+$'),
    ts_utc TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT chk_advisories_fallback_provider CHECK (
        NOT fallback_used OR provider = 'deterministic_template'
    ),
    CONSTRAINT chk_advisories_veto_risk_note CHECK (
        decision <> 'VETO' OR (risk_note IS NOT NULL AND length(risk_note) > 0)
    )
);

COMMENT ON TABLE advisories IS 'Advisory-only LLM or deterministic template trade rationales with prompt versioning.';

CREATE INDEX idx_advisories_symbol_mode_ts_utc
    ON advisories (symbol, mode, ts_utc DESC);
