-- Row-Level Security policy for peak_equity singleton table (Task 8.3a).
-- Requires 0000_helpers.sql applied first.
-- Default-deny: SELECT only for authenticated; anon and direct writes blocked; service_role bypasses RLS.

ALTER TABLE peak_equity ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS peak_equity_select_authenticated ON peak_equity;
CREATE POLICY peak_equity_select_authenticated ON peak_equity
    FOR SELECT
    TO authenticated
    USING (public.is_authenticated());
