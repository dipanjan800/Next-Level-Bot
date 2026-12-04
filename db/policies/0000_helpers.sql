-- RLS helper functions for Next Level Bot (Task 2.2a).
-- MUST be applied before 0001 and 0002. Idempotent (CREATE OR REPLACE).

CREATE OR REPLACE FUNCTION public.is_authenticated()
    RETURNS boolean
    LANGUAGE sql
    STABLE
    SECURITY INVOKER
    SET search_path = ''
AS $$ SELECT (SELECT auth.uid()) IS NOT NULL $$;

COMMENT ON FUNCTION public.is_authenticated() IS 'Returns true when a valid Supabase JWT is present. Used by all RLS SELECT policies.';
