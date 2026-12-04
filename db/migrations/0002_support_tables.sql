-- 0002_support_tables.sql
-- Immutable migration for the 6 operational/control support tables.
-- All timestamps are stored as TIMESTAMPTZ (UTC). RLS policies live separately in /db/policies/.
--
-- HALT STATE MACHINE CONTRACT (Phase 8 responsibility):
-- On every state transition, the worker MUST write the FULL state in ONE UPDATE statement:
--   NORMAL -> HALTED_*: set state, trading_halted=true, halt_reason, halt_triggered_at, ts_utc;
--     set halt_cleared_at=NULL, halt_cleared_by=NULL.
--   HALTED_* -> NORMAL: set state, trading_halted=false, halt_cleared_at, halt_cleared_by, ts_utc;
--     set halt_reason=NULL.
--   HALTED_* -> RECOVERING: keep halt fields, keep halt_cleared_*=NULL, update state/ts_utc.
--   RECOVERING -> NORMAL: same as HALTED_* -> NORMAL.
-- Intermediate states that violate the CHECK constraints will be REJECTED by PostgreSQL (fail loud, not silent).

CREATE TABLE system_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    state TEXT NOT NULL CHECK (
        state IN ('NORMAL', 'HALTED_AUTO', 'HALTED_MANUAL', 'RECOVERING')
    ),
    trading_halted BOOLEAN NOT NULL,
    halt_reason TEXT,
    halt_triggered_at TIMESTAMPTZ,
    halt_cleared_at TIMESTAMPTZ,
    halt_cleared_by TEXT CHECK (
        halt_cleared_by IS NULL OR length(halt_cleared_by) BETWEEN 1 AND 100
    ),
    ts_utc TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT chk_system_state_halt_invariants CHECK (
        (
            state = 'NORMAL'
            AND trading_halted = false
            AND halt_reason IS NULL
        )
        OR (
            state IN ('HALTED_AUTO', 'HALTED_MANUAL')
            AND trading_halted = true
            AND halt_reason IS NOT NULL
            AND halt_triggered_at IS NOT NULL
            AND halt_cleared_at IS NULL
            AND halt_cleared_by IS NULL
        )
        OR (
            state = 'RECOVERING'
            AND trading_halted = true
            AND halt_reason IS NOT NULL
            AND halt_triggered_at IS NOT NULL
            AND halt_cleared_at IS NULL
            AND halt_cleared_by IS NULL
        )
    ),
    CONSTRAINT chk_system_state_clear_pair CHECK (
        (halt_cleared_at IS NULL) = (halt_cleared_by IS NULL)
    ),
    CONSTRAINT chk_system_state_clear_order CHECK (
        state <> 'NORMAL'
        OR halt_cleared_at IS NULL
        OR halt_triggered_at IS NULL
        OR halt_cleared_at >= halt_triggered_at
    )
);

COMMENT ON TABLE system_state IS 'Singleton kill-switch state persisted before event broadcast and read on worker startup.';

INSERT INTO system_state (id, state, trading_halted, ts_utc)
VALUES (1, 'NORMAL', false, NOW())
ON CONFLICT (id) DO NOTHING;

CREATE TABLE config_versions (
    id BIGSERIAL PRIMARY KEY,
    mode TEXT NOT NULL CHECK (mode IN ('scalping', 'intraday', 'swing')),
    config_version TEXT NOT NULL CHECK (config_version ~ '^v[0-9]+$'),
    yaml_sha256 TEXT NOT NULL CHECK (yaml_sha256 ~ '^[a-f0-9]{64}$'),
    is_active BOOLEAN NOT NULL,
    notes TEXT,
    activated_at TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_config_versions_mode_version UNIQUE (mode, config_version)
);

COMMENT ON TABLE config_versions IS 'Deployed YAML strategy config versions and SHA-256 checksums per mode.';

CREATE UNIQUE INDEX uq_config_versions_active_mode
    ON config_versions (mode) WHERE is_active = true;

CREATE TABLE funding_costs (
    id BIGSERIAL PRIMARY KEY,
    trade_id BIGINT NOT NULL REFERENCES trades (id) ON DELETE RESTRICT,
    symbol TEXT NOT NULL CHECK (length(symbol) BETWEEN 1 AND 20),
    funding_rate_8h NUMERIC(10, 6) NOT NULL,
    expected_hold_hours NUMERIC(6, 2) NOT NULL CHECK (expected_hold_hours >= 0),
    estimated_cost_inr NUMERIC(15, 2) NOT NULL,
    tp_adjusted BOOLEAN NOT NULL,
    ts_utc TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

COMMENT ON TABLE funding_costs IS 'Per-trade 8h perpetual funding cost estimates and TP adjustments.';

CREATE INDEX idx_funding_costs_trade_id ON funding_costs (trade_id);
CREATE INDEX idx_funding_costs_symbol_ts_utc ON funding_costs (symbol, ts_utc DESC);

CREATE TABLE correlation_snapshots (
    id BIGSERIAL PRIMARY KEY,
    window_days INTEGER NOT NULL CHECK (window_days BETWEEN 1 AND 365),
    btc_eth_corr NUMERIC(5, 4) CHECK (
        btc_eth_corr IS NULL OR (btc_eth_corr >= -1 AND btc_eth_corr <= 1)
    ),
    btc_paxg_corr NUMERIC(5, 4) CHECK (
        btc_paxg_corr IS NULL OR (btc_paxg_corr >= -1 AND btc_paxg_corr <= 1)
    ),
    eth_paxg_corr NUMERIC(5, 4) CHECK (
        eth_paxg_corr IS NULL OR (eth_paxg_corr >= -1 AND eth_paxg_corr <= 1)
    ),
    combined_risk_pct NUMERIC(5, 4) NOT NULL CHECK (
        combined_risk_pct >= 0 AND combined_risk_pct <= 1
    ),
    ts_utc TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

COMMENT ON TABLE correlation_snapshots IS 'Rolling pairwise return correlations and aggregated portfolio risk caps.';

CREATE INDEX idx_correlation_snapshots_window_ts_utc
    ON correlation_snapshots (window_days, ts_utc DESC);

CREATE TABLE memory_events (
    id BIGSERIAL PRIMARY KEY,
    event_type TEXT NOT NULL CHECK (length(event_type) BETWEEN 1 AND 60),
    severity TEXT NOT NULL CHECK (severity IN ('INFO', 'WARN', 'ERROR')),
    code TEXT,
    payload_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    config_version TEXT CHECK (
        config_version IS NULL OR config_version ~ '^v[0-9]+$'
    ),
    ts_utc TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

COMMENT ON TABLE memory_events IS 'Structured operational audit log for halts, LLM fallbacks, and startup events.';

CREATE INDEX idx_memory_events_severity_ts_utc ON memory_events (severity, ts_utc DESC);
CREATE INDEX idx_memory_events_code_ts_utc ON memory_events (code, ts_utc DESC);
CREATE INDEX idx_memory_events_payload_gin ON memory_events USING GIN (payload_json);

CREATE TABLE alert_log (
    id BIGSERIAL PRIMARY KEY,
    event_code TEXT NOT NULL CHECK (length(event_code) >= 1),
    channel_attempted TEXT NOT NULL CHECK (
        channel_attempted IN ('TELEGRAM', 'EMAIL', 'DASHBOARD')
    ),
    delivery_status TEXT NOT NULL CHECK (
        delivery_status IN ('SENT', 'FAILED', 'PENDING')
    ),
    error_detail TEXT,
    ts_utc TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

COMMENT ON TABLE alert_log IS 'Alert cascade delivery audit across Telegram, email, and persisted dashboard banners.';

CREATE INDEX idx_alert_log_event_code_ts_utc ON alert_log (event_code, ts_utc DESC);
CREATE INDEX idx_alert_log_failed_status
    ON alert_log (delivery_status) WHERE delivery_status = 'FAILED';
