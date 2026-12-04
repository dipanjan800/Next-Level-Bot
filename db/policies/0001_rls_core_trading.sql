-- Row-Level Security policies for core trading tables (Task 2.2a).
-- Requires 0000_helpers.sql applied first.
-- Default-deny: SELECT only for authenticated; anon and direct writes blocked; service_role bypasses RLS.

ALTER TABLE trades ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS trades_select_authenticated ON trades;
CREATE POLICY trades_select_authenticated ON trades
    FOR SELECT
    TO authenticated
    USING (public.is_authenticated());

ALTER TABLE decisions ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS decisions_select_authenticated ON decisions;
CREATE POLICY decisions_select_authenticated ON decisions
    FOR SELECT
    TO authenticated
    USING (public.is_authenticated());

ALTER TABLE gate_snapshots ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS gate_snapshots_select_authenticated ON gate_snapshots;
CREATE POLICY gate_snapshots_select_authenticated ON gate_snapshots
    FOR SELECT
    TO authenticated
    USING (public.is_authenticated());

ALTER TABLE regime_snapshots ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS regime_snapshots_select_authenticated ON regime_snapshots;
CREATE POLICY regime_snapshots_select_authenticated ON regime_snapshots
    FOR SELECT
    TO authenticated
    USING (public.is_authenticated());

ALTER TABLE structure_signals ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS structure_signals_select_authenticated ON structure_signals;
CREATE POLICY structure_signals_select_authenticated ON structure_signals
    FOR SELECT
    TO authenticated
    USING (public.is_authenticated());

ALTER TABLE advisories ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS advisories_select_authenticated ON advisories;
CREATE POLICY advisories_select_authenticated ON advisories
    FOR SELECT
    TO authenticated
    USING (public.is_authenticated());
