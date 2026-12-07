# Database RLS Policies

Migration files (`db/migrations/0001_*.sql`, `0002_*.sql`) MUST be applied BEFORE policies.

## Mandatory Apply Order
1. `psql $SUPABASE_DB_URL -f db/policies/0000_helpers.sql`
2. `psql $SUPABASE_DB_URL -f db/policies/0001_rls_core_trading.sql`
3. `psql $SUPABASE_DB_URL -f db/policies/0002_rls_support.sql`
4. `psql $SUPABASE_DB_URL -f db/policies/0003_rls_peak_equity.sql`

## Access Model
- `service_role`: bypasses RLS (Supabase default); used by worker and FastAPI backend.
- `authenticated`: SELECT only via RLS (`memory_events` restricted to WARN/ERROR); mutations via FastAPI.
- `anon`: zero access (PostgreSQL default-deny).
- Re-applying policy files is idempotent (`CREATE OR REPLACE` / `DROP POLICY IF EXISTS`).
