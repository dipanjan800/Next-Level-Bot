# Project Rules — Delta India Algorithmic Trading Bot

All work in this repository must comply with **`VIBEKIT/VIBEKIT.md` Sections 3 (Security), 4 (Trading Bot), and 5 (Pre-Launch Checklist)** and **`VIBEKIT/checklists/`** (referenced here, never duplicated).

---

## 1. CODE STYLE & LINTING

- **Python (`backend`, `worker`, `scripts`, `shared`):**
  - Formatter and linter: **`ruff`** (`ruff check` + `ruff format`), max line length **100** characters.
  - Static typing: **`mypy --strict`**; every function, method, and fixture helper requires explicit parameter and return type annotations.
  - Pre-commit hooks enforce `ruff check`, `ruff format --check`, and `mypy --strict` before every commit.
  - Banned constructs: bare `except:` clauses, mutable default arguments (`[]`, `{}`), wildcard imports, and `print()` statements in `backend/` or `worker/` (use structured logger only).
- **TypeScript (`frontend`, `shared`):**
  - Compiler: TypeScript **`strict: true`** (`noImplicitAny`, `strictNullChecks`, `noUncheckedIndexedAccess`); ESLint with `next/core-web-vitals` and `@typescript-eslint/strict`; formatted with **Prettier**.
  - Explicit return types on all exported functions, custom hooks, and API/WebSocket client helpers.
  - `any` is strictly banned everywhere except external API boundaries, where payloads must be parsed immediately through **Zod** schemas before entering app state.
- **Library Reuse:** Use established project libraries (`Freqtrade`, `pyvsmc`, `LangGraph`, `APScheduler`, `shadcn/ui`, `Radix`, `TradingView Lightweight Charts`) instead of custom reimplementations.
- **Documentation Integrity:** Preserve existing docstrings and comments; add concise docstrings to every new public class, function, and Pydantic schema.

---

## 2. NAMING & FILE CONVENTIONS

- **Python:** Modules and files use `snake_case.py`; classes use `PascalCase`; constants use `UPPER_SNAKE_CASE`. Maintain one primary public entry point per file.
- **TypeScript:** React components use `PascalCase`; hooks use `useXxx`; files and folders use `kebab-case` (`.ts` / `.tsx`).
- **Reason Codes:** All reason/halt codes use `UPPER_SNAKE_CASE` and are defined **ONLY** in `/shared/constants` (never inline string literals across modules).

### Canonical Reason Code Reference

| Code | Category | Meaning / Trigger |
| --- | --- | --- |
| `MISSING_ENV` | Startup | Required environment variable missing at worker/backend boot |
| `CONFIG_VERSION_MISMATCH` | Config | Active YAML `config_version` mismatches DB `config_versions` |
| `PAXG_DISABLED_AT_STARTUP` | Eligibility | PAXG failed startup `/products` lot/risk-budget validation |
| `TRADING_HALTED` | Kill Switch | Global `system_state.TRADING_HALTED` is true at cycle or order |
| `KILL_API_ERRORS` | Kill Switch | 3 consecutive Delta API errors triggered `HALTED_AUTO` |
| `KILL_WS_DISCONNECT` | Kill Switch | Delta WebSocket disconnected > 30s triggered `HALTED_AUTO` |
| `KILL_LLM_TIMEOUT` | Kill Switch | 2 consecutive LLM timeouts across OpenRouter & Ollama |
| `REDIS_UNAVAILABLE` | Kill Switch | Redis down > 10s (fail-closed) or > 60s (`HALTED_AUTO`) |
| `POSITION_MISMATCH` | Reconciliation | Local vs Delta `/positions` or broker SL/TP mismatch |
| `MANUAL_HALT` | Kill Switch | Operator triggered manual halt via dashboard |
| `DRAWDOWN_LIMIT_15PCT` | Risk | Cumulative drawdown exceeded 15% of starting equity |
| `DAILY_LOSS_2PCT` | Risk | IST daily loss exceeded 2% of equity (resets 00:00 IST) |
| `WEEKLY_LOSS_5PCT` | Risk | IST weekly loss exceeded 5% of equity (resets Mon 00:00 IST) |
| `RISK_LIMIT_EXCEEDED` | Risk | Kelly > 0.5, trade risk > 2%, or leverage > 5x violated |
| `LIQUIDATION_PROXIMITY_WARN` | Risk | Mark price within 5% of liquidation; position reduction triggered |
| `WS_BACKFILL_COMPLETED` | Data | WebSocket reconnect REST backfill succeeded with valid candles |
| `DATA_GAP_DETECTED` | Data | Reconnect candle gap > 2x timeframe; next cycle skipped |
| `DATA_STALE` | Data | Latest candle age exceeds 2x timeframe; cycle skipped |
| `DATA_MALFORMED` | Data | Malformed OHLC or zero-volume candle detected; cycle skipped |
| `MACRO_BLACKOUT` | Event | Within +/- 30 min of CPI, FOMC, or NFP (`forexfactory`) |
| `GATE_BLOCKED` | Gate | Pre-trade gate blocked cycle (ADX, Choppiness, ATR, RVOL, BBW) |
| `REGIME_NO_TRADE` | Regime | Classifier output `NO_TRADE_ZONE` (with ADX 25/20 hysteresis) |
| `MTF_CONFLICT_CANCELLED` | Regime | Upper timeframe (`1h`) disagrees with `5m` entry; lower TF cancelled |
| `STRUCTURE_NO_CONFLUENCE` | Structure | `pyvsmc` found no valid liquidity sweep + OB confluence |
| `MODE_CONFLICT_BLOCKED` | Eligibility | Symbol already holds an active position in another mode |
| `LOT_TOO_LARGE` | Eligibility | `min_lot_notional * SL%` exceeds trade risk budget |
| `FUNDING_TP_ADJUSTED` | Eligibility | 8h funding > 0.05% and hold > 4h; TP adjusted upward |
| `FUNDING_COST_REJECTED` | Eligibility | 8h funding > 0.05% and hold > 4h; trade skipped |
| `CORRELATION_CAP_EXCEEDED` | Eligibility | Rolling 30d corr > 0.7 with combined exposure risk > 3% |
| `LLM_QUOTA_EXCEEDED` | Advisory | Daily (20–30) or weekly (180) LLM call cap reached |
| `LLM_CYCLE_OVERRUN` | Advisory | Call exceeded per-mode LLM budget (45s/150s/500s); fallback used |
| `LLM_UNAVAILABLE` | Advisory | OpenRouter & Ollama both failed; template fallback, entry blocked |
| `ADVISORY_NO_TRADE` | Advisory | LangGraph advisory returned `NO_TRADE` rationale |
| `BRACKET_ORDER_FAILED` | Execution | Atomic Delta bracket order (entry + SL + TP) failed; aborted |

---

## 3. CONFIG & PARAMETERS

- Zero magic numbers in Python or TypeScript. Every indicator threshold, lookback, ATR/Kelly multiplier, and risk limit lives exclusively in `config/strategy_{scalping|intraday|swing}.yaml` or `/shared/constants`.
- **Forbidden:** Hardcoding `ADX=25`, `ATR=2.0`, `SL=2%`, or similar numeric rules inside any strategy, gate, or risk file. Any PR containing magic strategy numbers must be rejected.
- Backtests, walk-forward validation, Monte Carlo scripts, and the live/dry-run worker must reference the exact same `config_version`.

---

## 4. ERROR HANDLING & FAIL-CLOSED

- Every external call must enforce an explicit timeout: **PostgreSQL / Redis = 5s**, **Delta REST API = 30s**, **LangGraph LLM = per-mode budget** (`45s` scalping, `150s` intraday, `500s` swing).
- Every error or abort branch must return and log a canonical `reason_code` from `/shared/constants`; silent `pass` or swallowed exceptions are forbidden.
- **Fail-Closed Rule:** On any uncertainty (unknown `system_state`, unreachable Redis > 10s, missing or mismatched `config_version`, failed position reconciliation, or failed LLM fallback), immediately block new entries and emit the corresponding reason code. Never fail-open.
- **Zero Order Retries:** Never retry an order submission automatically. Order deduplication relies strictly on deterministic `client_order_id = hash(symbol + cycle_ts + side)`; retry storms are banned.
- **DB-First Persistence:** Worker state transitions must commit to PostgreSQL before publishing to Redis `'bot_events'`; if the DB write fails, abort the cycle immediately.

---

## 5. LOGGING & OBSERVABILITY

- Emit structured JSON logs only: **`structlog`** in Python (`backend`, `worker`, `scripts`) and **`pino`** in TypeScript (`frontend` server routes).
- Every scheduled bot cycle emits one summary log line containing: `cycle_ts`, `symbol`, `mode`, `outcome`, `reason_code`, `config_version`, and `trace_id`.
- Every LLM advisory log entry must record `prompt_version`, `provider`, `fallback_used`, and duration in milliseconds.
- **Redaction Rule:** Never log Delta API keys, `DELTA_TOTP_SECRET`, generated OTPs, Supabase JWTs, service-role keys, or raw request bodies containing credentials.
- **Log Levels:**
  - `DEBUG`: local development diagnostics and indicator trace values.
  - `INFO`: cycle summaries, order fills, WebSocket backfills, and position reconciliations.
  - `WARN`: read-only API retries, Redis latency spikes, fallback template activations, and `LIQUIDATION_PROXIMITY_WARN`.
  - `ERROR`: kill-switch triggers, DB write failures, Redis halts, and unrecoverable exceptions.
- Propagate a shared `trace_id` per cycle from `worker` -> Redis `'bot_events'` -> `backend` WebSocket/API logs for end-to-end correlation.

---

## 6. TESTING REQUIREMENTS

- Every new Python module requires at least one **`pytest`** unit test covering the happy path and at least one covering the fail-closed path.
- Core safety modules (**risk engine**, **kill-switch state machine**, **config-version guard**) require **>= 90% branch coverage** (`pytest --cov --cov-branch`).
- Unit tests must never make live broker, Redis, Supabase, or LLM network calls (use deterministic fixtures/mocks).
- Integration tests may target **Delta India demo/testnet** only and must never submit orders against production endpoints.
- If any strategy parameter in `config/strategy_*.yaml` changes, `scripts/walk_forward.py` and `scripts/mc_bootstrap.py` must pass (net of fees/slippage) before marking the task done.
- **CI Merge Gate:** `ruff check`, `ruff format --check`, `mypy --strict`, ESLint + `tsc --noEmit`, and `pytest` unit suite must all pass before merge.

---

## 7. AI COLLABORATION RULES

- Implement **ONE task at a time** from `docs/TASKS.md`—never batch, skip, or jump ahead.
- **Before Writing Any Code:**
  - (a) Read `docs/PRD.md`, `docs/ARCHITECTURE.md`, `docs/RULES.md`, and the target task.
  - (b) Restate the task in one sentence.
  - (c) List exact files to be created or edited.
  - (d) **Wait for explicit `"go"`** whenever the task touches `worker/risk/`, `worker/execution/`, or `system_state`.
- **After Writing Code:**
  - Run lint, type checks, and unit tests.
  - Show a concise diff summary (files added/edited, tests added, reason codes used).
  - **STOP** and wait for approval before starting the next task.
- Update `docs/MEMORY.md` immediately after every completed task.
- If a task requires changing `config/strategy_*.yaml` or `docs/PRD.md`, **STOP** and ask the user first—never silently alter parameters or scope.

---

## 8. DATABASE & MIGRATION RULES

- Every schema change is an immutable, sequentially numbered SQL migration in `/db/migrations/` (e.g., `0001_initial_schema.sql`). Never edit an already-applied migration.
- Supabase Row-Level Security (RLS) policies live separately in `/db/policies/` and must be applied alongside schema migrations.
- Use parameterized SQL queries only—zero string interpolation or concatenation of variables.
- Store all timestamps strictly in **UTC**; perform IST (`Asia/Kolkata`) daily/weekly window math in Python and convert to UTC at the DB boundary.
- `system_state` is a strict singleton row: only `worker` and `backend` (via Supabase service-role key) may write; `frontend` has read-only RLS access and routes mutations through FastAPI.

---

## 9. SECRETS & ENVIRONMENT

- Follow **`VIBEKIT/VIBEKIT.md` Section 3**: zero secrets in source code, Git history, frontend bundles, or logs.
- Follow **`VIBEKIT/VIBEKIT.md` Sections 4 & 5**: Delta API keys must be trade-only (withdrawals disabled), `DELTA_TOTP_SECRET` stays in `.env` only, and all pre-launch checklist gates block release.
- Maintain separate `.env` files per environment (`local`, `dry_run`, `live`) excluded via `.gitignore`; commit `.env.example` with dummy placeholder values only.
- At startup, `worker` and `backend` must validate all required environment variables before scheduling or serving requests; any missing key fails closed immediately with reason `MISSING_ENV`.

---

## 10. FRONTEND SPECIFIC RULES

- Zero trading, risk, or gate business logic inside React components; all decisions arrive from `backend`/`worker` via typed REST/WebSocket contracts.
- Keep core frontend state and API clients free of browser-only globals (`window.localStorage`, `document`) behind adapters so v2 Android APK wrapping needs no rewrite.
- Use **TradingView Lightweight Charts** (or Recharts) only—never introduce a second charting library.
- Format all monetary amounts in **INR (`₹`)** using `tabular-nums` and **`JetBrains Mono`**.
- The `NO_TRADE` advisory card must remain calm and non-alarming (**soft grey surface, monospaced reason text, NEVER red**). Red is strictly reserved for realized/unrealized losses and kill-switch states.
- Every data fetch or subscription must implement explicit error and loading states using **skeleton shimmers** (never bare spinners alone).
- Enforce mobile-first layout at **375px**, WCAG AA contrast, full keyboard navigation, and `prefers-reduced-motion` compliance.

---

## 11. GIT & COMMIT CONVENTIONS

- Use **Conventional Commits** (`feat:`, `fix:`, `chore:`, `docs:`, `refactor:`, `test:`) with one logical change per commit.
- Branch naming: `feat/<task-id>`, `fix/<issue>`, `docs/<topic>`.
- Before merging any branch: `ruff`, `mypy --strict`, TypeScript/ESLint checks, and `pytest` must pass; `docs/MEMORY.md` must be updated; PR description must cite the exact `TASKS.md` task ID.
- Run secret-history scan (`VIBEKIT/VIBEKIT.md` Section 5) before every release tag or deployment promotion.

---

## 12. FORBIDDEN PATTERNS (Reject Immediately in PR Review)

- Hardcoded thresholds, multipliers, or limits in any strategy, gate, or risk file.
- Bare `except`/`catch` blocks or error paths returning without a canonical `reason_code`.
- Automatic retries on order submission endpoints.
- Direct Delta broker calls bypassing `worker/execution/` adapter and rate-limit guard.
- Passing execution tools, order functions, or broker credentials to any LangGraph/LLM node.
- Frontend querying or mutating `system_state` or audit tables directly outside FastAPI.
- Updating `config_version` without recording the change and rationale in `docs/MEMORY.md`.
- Editing any existing migration file under `db/migrations/` after it has been applied.
- Introducing any feature, asset, or workflow outside `docs/PRD.md` P0 scope.
