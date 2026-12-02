# Security Audit Checklist

<!-- Derived from VIBEKIT.md Section 3 & Section 5. Every item must pass before release. -->

## Secrets & Repository Hygiene
- [ ] No hardcoded API keys, tokens, passwords, or private keys in source code or config files
- [ ] `.env` and local secret files are listed in `.gitignore` and excluded from commits
- [ ] Secrets are loaded from `.env` or a dedicated secret manager
- [ ] Full Git history scanned for leaked secrets (e.g., `gitleaks` / `trufflehog`) with zero unresolved findings
- [ ] Unused files, dead code, sample credentials, and unused dependencies removed

## Authentication & Authorization
- [ ] Authentication enforced on every route/endpoint by default
- [ ] All intentionally public routes are explicitly documented and reviewed
- [ ] Admin and privileged routes require stronger auth (e.g., 2FA/MFA)
- [ ] Row-Level Security (RLS) or equivalent tenant/object ownership checks enforced where applicable
- [ ] Passwords hashed with `bcrypt` or `argon2` (never plaintext or weak hashes)

## Input Validation & Injection Defense
- [ ] All SQL queries are parameterized; zero string concatenation with user input
- [ ] All user-supplied input is validated, sanitized, and properly escaped against XSS
- [ ] CSRF protection/tokens enforced on all state-changing requests

## Network, Headers & Runtime Hardening
- [ ] Rate limiting enabled and verified on all public APIs and auth endpoints
- [ ] Restrictive CORS policy configured (no wildcard origins with credentials)
- [ ] Security headers set and verified: `Content-Security-Policy` (CSP), `X-Content-Type-Options`, `Strict-Transport-Security` (HSTS)
- [ ] Debug mode is OFF in production configurations
- [ ] Error handlers never expose stack traces, internal paths, or raw DB errors to clients

## Verification Tests
- [ ] Automated auth tests run across public, user, and admin routes
- [ ] Automated SQLi and XSS tests pass on all forms and API inputs
