CREATE TABLE peak_equity (
    id INTEGER PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    peak_equity_inr NUMERIC(15, 2) NOT NULL CHECK (peak_equity_inr > 0),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

COMMENT ON TABLE peak_equity IS 'Singleton all-time-high equity tracker for peak-based drawdown calculation.';

INSERT INTO peak_equity (id, peak_equity_inr)
VALUES (1, 10000)
ON CONFLICT (id) DO NOTHING;
