-- Row-Level Security policies for support/control tables (Task 2.2a).
-- Requires 0000_helpers.sql applied first.
-- memory_events INFO rows intentionally hidden from direct frontend SELECT.
-- Default-deny: SELECT only for authenticated; anon and direct writes blocked; service_role bypasses RLS.

ALTER TABLE system_state ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS system_state_select_authenticated ON system_state;
CREATE POLICY system_state_select_authenticated ON system_state
    FOR SELECT
    TO authenticated
    USING (public.is_authenticated());

ALTER TABLE config_versions ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS config_versions_select_authenticated ON config_versions;
CREATE POLICY config_versions_select_authenticated ON config_versions
    FOR SELECT
    TO authenticated
    USING (public.is_authenticated());

ALTER TABLE funding_costs ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS funding_costs_select_authenticated ON funding_costs;
CREATE POLICY funding_costs_select_authenticated ON funding_costs
    FOR SELECT
    TO authenticated
    USING (public.is_authenticated());

ALTER TABLE correlation_snapshots ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS correlation_snapshots_select_authenticated ON correlation_snapshots;
CREATE POLICY correlation_snapshots_select_authenticated ON correlation_snapshots
    FOR SELECT
    TO authenticated
    USING (public.is_authenticated());

ALTER TABLE alert_log ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS alert_log_select_authenticated ON alert_log;
CREATE POLICY alert_log_select_authenticated ON alert_log
    FOR SELECT
    TO authenticated
    USING (public.is_authenticated());

ALTER TABLE memory_events ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS memory_events_select_authenticated ON memory_events;
CREATE POLICY memory_events_select_authenticated ON memory_events
    FOR SELECT
    TO authenticated
    USING (public.is_authenticated() AND severity IN ('WARN', 'ERROR'));
