# VIBEKIT — Universal Project Rules

## 1. Documentation (mandatory, 6 files in docs/)
- PRD.md — what we build, who for, what is OUT of scope
- ARCHITECTURE.md — data flow, folder structure, tech stack with versions
- RULES.md — coding rules + the Security Rules in Section 3
- DESIGN.md — UI tokens, colors, typography, component states
- TASKS.md — phased task list; AI implements ONE task at a time
- MEMORY.md — decisions, known limits, next step; updated after every task

## 2. Working Style
- Implement ONE task at a time from TASKS.md — never the whole project
- After each task: update MEMORY.md, then wait for my approval
- Never add features not listed in PRD.md
- Reuse existing libraries; do not write custom code if a library exists
- Every new feature must have at least one unit test

## 3. Security Rules (every project, no exception)
- NO hardcoded secrets. Use .env or a secret manager. .env in .gitignore.
- Scan Git history for leaked secrets before every release.
- Auth on every route by default; public routes must be explicitly listed.
- Admin routes require stronger auth (e.g., 2FA).
- Parameterized SQL only; never concatenate user input into queries.
- Sanitize and escape all user input (XSS); CSRF tokens on state changes.
- Rate limiting on all public APIs; restrictive CORS.
- Security headers: CSP, X-Content-Type-Options, HSTS.
- Debug mode OFF in production; never expose stack traces.
- Passwords hashed with bcrypt/argon2; RLS where applicable.
- Remove unused files and dependencies before launch.

## 4. Trading Bot Rules (only if the project is a trading bot)
- Broker API key: trade-only permission; withdrawal disabled.
- Respect broker rate limits (Delta India: 20,000 weighted quota/5min, 500 matching-engine ops/sec per product).
- A global TRADING_HALTED flag must be checked before every order.
- Kill switch triggers: 3 consecutive API errors, WebSocket disconnect >30s, or 2 consecutive LLM timeouts.
- Position sizing: kelly_fraction <= 0.5, risk per trade <= 2%, total leverage <= 5x.
- No live trading without: backtest + walk-forward + Monte Carlo + 4 weeks dry-run.

## 5. Pre-Launch Checklist (blocking — no deploy until all pass)
- [ ] Secret scan on full Git history
- [ ] Auth tested on every route (including admin)
- [ ] SQLi and XSS tests on all forms/inputs
- [ ] Rate limiting active on all public APIs
- [ ] CORS and security headers verified
- [ ] Debug mode OFF
- [ ] (Trading) API key permissions + TRADING_HALTED flag verified
