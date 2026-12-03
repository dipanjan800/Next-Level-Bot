# Tasks — Next Level Bot
Implement ONE task at a time per `docs/RULES.md` Section 7; update `docs/MEMORY.md` after every task.

## Phase 0 — Project Bootstrap (0.5–1d)
### Task 0.1 — Repo Skeleton & Env Templates (`Est: 0.5d | Risk: LOW | Deps: None | Codes: NONE`)
- **Goal & Files:** Create monorepo directories, `.gitignore`, `.env.example`, and `README.md` (`frontend/`, `backend/`, `worker/`, `shared/`, `config/`, `scripts/`, `db/`, `.gitignore`, `.env.example`, `README.md`).
- **Acceptance:** (1) All 7 `ARCHITECTURE.md` directories exist; (2) `.env` and secret files excluded in `.gitignore`; (3) `.env.example` holds dummy keys only.
### Task 0.2 — Pre-Commit Hooks & CI Skeleton (`Est: 0.5d | Risk: LOW | Deps: 0.1 | Codes: NONE`)
- **Goal & Files:** Wire `ruff`, `mypy --strict`, ESLint, Prettier, and CI merge gates (`pyproject.toml`, `.pre-commit-config.yaml`, `frontend/.eslintrc.json`, `.github/workflows/ci.yml`).
- **Acceptance:** (1) `ruff check` and `mypy --strict` pass on empty modules; (2) ESLint + Prettier + `tsc --noEmit` configured; (3) CI runs lint, mypy, and `pytest`.
### Task 0.3 — Link VIBEKIT & Docs in README (`Est: 0.5d | Risk: LOW | Deps: 0.1 | Codes: NONE`)
- **Goal & Files:** Document onboarding, VIBEKIT rules, and `docs/` governance links (`README.md`).
- **Acceptance:** (1) Links `VIBEKIT/VIBEKIT.md` and all 6 `docs/` files; (2) Documents local lint/test commands; (3) References Section 5 blocking pre-launch checklist.

## Phase 1 — Shared Contracts (1–2d)
### Task 1.1 — Canonical Reason Codes (`Est: 0.5d | Risk: LOW | Deps: 0.2 | Codes: All 34 codes`)
- **Goal & Files:** Define all 34 `UPPER_SNAKE_CASE` reason codes from `RULES.md` Section 2 (`shared/constants/reason_codes.py`, `shared/constants/reason_codes.ts`, `tests/shared/test_reason_codes.py`).
- **Acceptance:** (1) All 34 codes exist in Python `StrEnum` and TS `as const`; (2) Parity test asserts identical keys/values; (3) `pytest` and `mypy --strict` pass.
### Task 1.2 — Shared Pydantic Schemas (`Est: 0.5d | Risk: LOW | Deps: 1.1 | Codes: NONE`)
- **Goal & Files:** Build Pydantic models for gate, regime, structure, position, advisory, and `halt_state` (`shared/schemas/telemetry.py`, `shared/schemas/control.py`, `tests/shared/test_schemas.py`).
- **Acceptance:** (1) Models match `ARCHITECTURE.md` Section 3 REST/WS contracts; (2) Timestamps enforce UTC and enum reason codes; (3) Valid/invalid fixture tests pass.
### Task 1.3 — TypeScript Zod Mirror & Parity Test (`Est: 0.5d | Risk: LOW | Deps: 1.2 | Codes: NONE`)
- **Goal & Files:** Mirror all Pydantic schemas in Zod with automated schema-parity verification (`shared/schemas/telemetry.ts`, `shared/schemas/control.ts`, `scripts/check_schema_parity.py`, `tests/shared/test_ts_parity.py`).
- **Acceptance:** (1) Zod schemas validate every WS and REST payload; (2) Parity test confirms identical field sets vs. Python JSON Schema; (3) `tsc --noEmit` passes.
### Task 1.4 — Versioned Strategy YAML Skeletons (`Est: 0.5d | Risk: LOW | Deps: 1.2 | Codes: CONFIG_VERSION_MISMATCH`)
- **Goal & Files:** Create strategy parameter YAMLs with `config_version` and strict loader (`config/strategy_scalping.yaml`, `config/strategy_intraday.yaml`, `config/strategy_swing.yaml`, `shared/schemas/strategy_config.py`, `tests/shared/test_strategy_config.py`).
- **Acceptance:** (1) Zero magic numbers left for Python/TS; (2) Every YAML carries `config_version`; (3) Loader rejects missing keys or out-of-range bounds.

## Phase 2 — Database & Supabase (1d)
### Task 2.1 — PostgreSQL Audit & State Migrations (`Est: 0.5d | Risk: LOW | Deps: 0.1 | Codes: NONE`)
- **Goal & Files:** Author immutable SQL migration for all 12 tables in `ARCHITECTURE.md` Section 4 (`db/migrations/0001_initial_schema.sql`, `db/SCHEMA.md`).
- **Acceptance:** (1) All 12 tables and `(symbol, mode, created_at DESC)` indexes created; (2) All timestamps use `TIMESTAMPTZ` (UTC); (3) Migration applies cleanly on Postgres.
### Task 2.2 — `system_state` Seed & RLS Policies (`Est: 0.5d | Risk: HIGH | Deps: 2.1 | Codes: TRADING_HALTED`)
- **Goal & Files:** Seed singleton `system_state` row and apply Supabase RLS policies (`db/migrations/0002_seed_system_state.sql`, `db/policies/0001_rls_policies.sql`, `tests/db/test_rls_policies.py`).
- **Acceptance:** (1) Singleton constraint (`id = 1`) enforced; (2) Authenticated user role is SELECT-only; (3) Service-role writes pass while client writes fail.
### Task 2.3 — Worker Parameterized DB Access Layer (`Est: 0.5d | Risk: MEDIUM | Deps: 2.2, 1.2 | Codes: TRADING_HALTED, CONFIG_VERSION_MISMATCH`)
- **Goal & Files:** Build worker DB repository with parameterized queries and 5s timeout (`worker/db/client.py`, `worker/db/repositories.py`, `tests/worker/test_db_client.py`).
- **Acceptance:** (1) Zero string-concatenated SQL; (2) 5s query timeout enforced; (3) Tests verify `system_state` read/write and DB-failure abort behavior.

## Phase 3 — Worker Skeleton (1–2d)
### Task 3.1 — Worker Entry Point & IST APScheduler (`Est: 0.5d | Risk: LOW | Deps: 2.3 | Codes: NONE`)
- **Goal & Files:** Create worker runner scheduling scalping (60s), intraday (3m), and swing (10m) in IST (`worker/main.py`, `worker/scheduler.py`, `tests/worker/test_scheduler.py`).
- **Acceptance:** (1) APScheduler uses `timezone="Asia/Kolkata"`; (2) Three mode jobs registered with `max_instances=1`; (3) Clean shutdown test passes.
### Task 3.2 — Fail-Closed Startup & Config Guard (`Est: 0.5d | Risk: HIGH | Deps: 3.1, 1.4 | Codes: MISSING_ENV, TRADING_HALTED, CONFIG_VERSION_MISMATCH`)
- **Goal & Files:** Validate env vars, read `system_state.TRADING_HALTED`, and verify YAML `config_version` before cycles (`worker/startup.py`, `worker/config_loader.py`, `tests/worker/test_startup.py`).
- **Acceptance:** (1) Missing env key fails closed (`MISSING_ENV`); (2) `TRADING_HALTED=true` survives restart and blocks cycles; (3) YAML/DB version mismatch blocks live run.
### Task 3.3 — Structured Logging & `trace_id` (`Est: 0.5d | Risk: LOW | Deps: 3.1 | Codes: NONE`)
- **Goal & Files:** Configure JSON `structlog` with secret redaction and per-cycle `trace_id` propagation (`worker/logging.py`, `tests/worker/test_logging.py`).
- **Acceptance:** (1) Emits `cycle_ts`, `symbol`, `mode`, `outcome`, `reason_code`, `config_version`, `trace_id`; (2) API/TOTP/JWT secrets redacted; (3) Redaction unit test passes.
### Task 3.4 — Deterministic Cycle Scaffold (`Est: 0.5d | Risk: LOW | Deps: 3.2, 3.3 | Codes: TRADING_HALTED, GATE_BLOCKED, REGIME_NO_TRADE`)
- **Goal & Files:** Wire cycle orchestrator skeleton returning canonical abort reason codes at each stage (`worker/cycle.py`, `tests/worker/test_cycle_scaffold.py`).
- **Acceptance:** (1) Every cycle logs one JSON summary and persists to `decisions`; (2) Unhandled errors fail-closed with reason code; (3) Happy and abort tests pass.

## Phase 4 — Data Layer (2d)
### Task 4.1 — Delta WebSocket Client & Heartbeat (`Est: 0.5d | Risk: MEDIUM | Deps: 3.4 | Codes: KILL_WS_DISCONNECT`)
- **Goal & Files:** Implement Delta WebSocket candle/ticker stream with 30s disconnect detection (`worker/data/ws_client.py`, `tests/worker/test_ws_client.py`).
- **Acceptance:** (1) Subscribes to BTC/ETH/PAXG 5m/15m/1h feeds; (2) Disconnect > 30s triggers `KILL_WS_DISCONNECT`; (3) Reconnect backoff test passes against mock WS.
### Task 4.2 — REST Candle Backfill on Reconnect (`Est: 0.5d | Risk: MEDIUM | Deps: 4.1 | Codes: DATA_GAP_DETECTED, WS_BACKFILL_COMPLETED`)
- **Goal & Files:** Fetch missed candles via Delta REST on reconnect and validate gap size (`worker/data/backfill.py`, `tests/worker/test_backfill.py`).
- **Acceptance:** (1) Fetches `last_known_ts` to `now` under 30s timeout; (2) Gap > 2x timeframe flags `DATA_GAP_DETECTED` and skips next cycle; (3) Clean fill logs `WS_BACKFILL_COMPLETED`.
### Task 4.3 — Redis Rate-Limit Counters (`Est: 0.5d | Risk: MEDIUM | Deps: 3.2 | Codes: KILL_API_ERRORS`)
- **Goal & Files:** Enforce Delta quotas (20,000 weighted/5min, 500 ops/sec/product) in Redis (`worker/data/rate_limiter.py`, `tests/worker/test_rate_limiter.py`).
- **Acceptance:** (1) Sliding windows track 5min weight and 1s per-product ops; (2) Exceeding quota blocks outbound REST call; (3) 5s Redis timeout and counter tests pass.
### Task 4.4 — Redis Fail-Closed Guard (`Est: 0.5d | Risk: MEDIUM | Deps: 4.3 | Codes: REDIS_UNAVAILABLE`)
- **Goal & Files:** Block new entries if Redis unreachable > 10s and trip `HALTED_AUTO` after 60s (`worker/data/redis_health.py`, `tests/worker/test_redis_health.py`).
- **Acceptance:** (1) Outage > 10s blocks entries (`REDIS_UNAVAILABLE`); (2) Outage > 60s persists `HALTED_AUTO` in Postgres; (3) Recovery test restores eligibility cleanly.

## Phase 5 — Data Quality & Pre-Trade Gate (2d)
### Task 5.1 — Data Quality Gate (`Est: 0.5d | Risk: LOW | Deps: 4.2 | Codes: DATA_STALE, DATA_MALFORMED`)
- **Goal & Files:** Reject stale (> 2x timeframe), malformed OHLC, or zero-volume candles (`worker/gates/data_quality.py`, `tests/worker/test_data_quality.py`).
- **Acceptance:** (1) Stale candle returns `DATA_STALE`; (2) `high < low` or `volume == 0` returns `DATA_MALFORMED`; (3) Unit tests cover valid and corrupt fixtures.
### Task 5.2 — Macro Event Blackout Gate (`Est: 0.5d | Risk: LOW | Deps: 5.1 | Codes: MACRO_BLACKOUT`)
- **Goal & Files:** Block entries +/- 30 min around CPI, FOMC, and NFP via `forexfactory` (`worker/gates/macro_blackout.py`, `tests/worker/test_macro_blackout.py`).
- **Acceptance:** (1) Calendar cached cleanly with UTC->IST alignment; (2) +/- 30 min window returns `MACRO_BLACKOUT`; (3) Calendar fetch failure fails closed.
### Task 5.3 — Deterministic Pre-Trade Gate (`Est: 1d | Risk: LOW | Deps: 5.2, 4.4, 1.4 | Codes: GATE_BLOCKED, REDIS_UNAVAILABLE`)
- **Goal & Files:** Compute ADX, Choppiness, ATR, RVOL, and BB Width from YAML and cache in Redis (`worker/gates/pre_trade_gate.py`, `tests/worker/test_pre_trade_gate.py`).
- **Acceptance:** (1) Zero hardcoded thresholds; (2) Writes `gate_snapshots` and Redis cache; (3) Chop/illiquid/spike fixtures return `GATE_BLOCKED`.

## Phase 6 — Regime Classifier (1–2d)
### Task 6.1 — Three-Layer Regime Classifier with Hysteresis (`Est: 1d | Risk: LOW | Deps: 5.3 | Codes: REGIME_NO_TRADE`)
- **Goal & Files:** Classify `TRENDING`, `RANGING`, `HIGH_VOLATILITY`, or `NO_TRADE_ZONE` with ADX 25/20 hysteresis (`worker/strategy/regime.py`, `tests/worker/test_regime.py`).
- **Acceptance:** (1) Entry 25 / exit 20 thresholds loaded from YAML; (2) `NO_TRADE_ZONE` aborts with `REGIME_NO_TRADE`; (3) Whipsaw boundary tests confirm hysteresis.
### Task 6.2 — Multi-Timeframe Conflict Resolver (`Est: 0.5d | Risk: LOW | Deps: 6.1 | Codes: MTF_CONFLICT_CANCELLED`)
- **Goal & Files:** Enforce `1h` precedence over `5m` entries (`worker/strategy/mtf_resolver.py`, `tests/worker/test_mtf_resolver.py`).
- **Acceptance:** (1) Compares `1h` regime against `5m` signal direction; (2) Disagreement cancels entry (`MTF_CONFLICT_CANCELLED`); (3) Aligned/conflicting tests pass.
### Task 6.3 — Strategy Interface (ABC + Registry) (`Est: 0.5d | Risk: MEDIUM | Deps: 1.2, 6.1 | Codes: STRUCTURE_NO_CONFLUENCE, ADVISORY_NO_TRADE`)
- **Goal & Files:** Define abstract `Strategy(ABC)` (`mode()`, `evaluate()`, `config_schema()`) and `@register`/`STRATEGY_REGISTRY` (`worker/strategy/base.py`, `worker/strategy/registry.py`, `worker/strategy/__init__.py`, `worker/strategy/tests/test_base_contract.py`).
- **Acceptance:** (1) Missing any abstract method raises `TypeError`; (2) Registry maps all registered strategies by mode; (3) Pure-function test mocks broker/DB/Redis and asserts zero calls.

## Phase 7 — Structure Layer (2d)
### Task 7.1 — `pyvsmc` Sweep & Unmitigated OB Detection (`Est: 1d | Risk: LOW | Deps: 6.2 | Codes: STRUCTURE_NO_CONFLUENCE`)
- **Goal & Files:** Integrate `pyvsmc` for liquidity sweeps and unmitigated Order Blocks only (`worker/strategy/structure_pyvsmc.py`, `tests/worker/test_structure_pyvsmc.py`).
- **Acceptance:** (1) Mitigated OBs excluded deterministically; (2) Bar-by-bar replay shows zero look-ahead bias; (3) Emits typed sweep/OB models.
### Task 7.2 — Confluence Rules & Chart Overlay Coords (`Est: 0.5d | Risk: LOW | Deps: 7.1 | Codes: STRUCTURE_NO_CONFLUENCE`)
- **Goal & Files:** Evaluate sweep + OB + regime confluence and emit chart coordinates (`worker/strategy/confluence.py`, `tests/worker/test_confluence.py`).
- **Acceptance:** (1) Outputs OB high/low bounds and sweep markers; (2) Missing confluence returns `STRUCTURE_NO_CONFLUENCE`; (3) Persists `structure_signals`.
### Task 7.3 — Recorded Candle Fixture Tests (`Est: 0.5d | Risk: LOW | Deps: 7.2 | Codes: STRUCTURE_NO_CONFLUENCE`)
- **Goal & Files:** Verify `pyvsmc` detection against offline recorded ETH/PAXG candle fixtures (`tests/fixtures/candles_eth_paxg.json`, `tests/worker/test_structure_fixtures.py`).
- **Acceptance:** (1) Fixtures cover trend, chop, and sweep reversals; (2) Zero live network calls; (3) All fixture assertions pass in `pytest`.

## Phase 8 — Risk Engine (2–3d, HIGH)
### Task 8.1 — Instrument Eligibility & Startup PAXG Check (`Est: 0.5d | Risk: HIGH | Deps: 3.2, 4.3 | Codes: LOT_TOO_LARGE, PAXG_DISABLED_AT_STARTUP`)
- **Goal & Files:** Enforce `min_lot_notional * SL% <= risk_budget` (no round-up), BTC default disable, and PAXG `/products` check (`worker/risk/eligibility.py`, `tests/worker/test_eligibility.py`).
- **Acceptance:** (1) BTC disabled on ₹10k unless check passes; (2) Startup PAXG fail logs `PAXG_DISABLED_AT_STARTUP`; (3) >= 90% branch coverage.
### Task 8.2 — Rolling 30-Day Correlation Guard (`Est: 0.5d | Risk: HIGH | Deps: 8.1 | Codes: CORRELATION_CAP_EXCEEDED`)
- **Goal & Files:** Aggregate simultaneous exposures with combined risk <= 3% when 30d correlation > 0.7 (`worker/risk/correlation_guard.py`, `tests/worker/test_correlation_guard.py`).
- **Acceptance:** (1) Persists `correlation_snapshots`; (2) `corr > 0.7` and risk > 3% aborts (`CORRELATION_CAP_EXCEEDED`); (3) Boundary unit tests pass.
### Task 8.3 — 8h Funding Rate Guard (`Est: 0.5d | Risk: HIGH | Deps: 8.1 | Codes: FUNDING_TP_ADJUSTED, FUNDING_COST_REJECTED`)
- **Goal & Files:** Evaluate 8h funding; raise TP or skip when `abs(funding) > 0.05%` and hold > 4h (`worker/risk/funding_guard.py`, `tests/worker/test_funding_guard.py`).
- **Acceptance:** (1) Logs `funding_costs` per trade; (2) Sets `FUNDING_TP_ADJUSTED` when TP raised and `FUNDING_COST_REJECTED` when skipped; (3) Edge tests pass.
### Task 8.4 — Single-Strategy-Per-Symbol Guard (`Est: 0.5d | Risk: HIGH | Deps: 8.1 | Codes: MODE_CONFLICT_BLOCKED`)
- **Goal & Files:** Block opening a second strategy mode on a symbol with an open position (`worker/risk/mode_conflict.py`, `tests/worker/test_mode_conflict.py`).
- **Acceptance:** (1) Queries open `trades` by symbol; (2) Cross-mode entry blocked (`MODE_CONFLICT_BLOCKED`); (3) Sequential handoff after close passes.
### Task 8.5 — Kelly Sizer & IST Drawdown Caps (`Est: 0.5d | Risk: HIGH | Deps: 8.2, 8.3, 8.4 | Codes: RISK_LIMIT_EXCEEDED, DAILY_LOSS_2PCT, WEEKLY_LOSS_5PCT, DRAWDOWN_LIMIT_15PCT`)
- **Goal & Files:** Enforce Kelly <= 0.5, trade risk <= 2%, leverage <= 5x, daily <= 2%, weekly <= 5%, DD <= 15% (`worker/risk/sizer.py`, `worker/risk/drawdown.py`, `tests/worker/test_sizer_drawdown.py`).
- **Acceptance:** (1) Daily 00:00 IST and Mon 00:00 IST resets verified; (2) Every breach fails closed; (3) >= 90% branch coverage.
### Task 8.6 — Kill-Switch State Machine (`Est: 0.5d | Risk: HIGH | Deps: 8.5, 4.4 | Codes: TRADING_HALTED, KILL_API_ERRORS, KILL_WS_DISCONNECT, KILL_LLM_TIMEOUT, REDIS_UNAVAILABLE, MANUAL_HALT`)
- **Goal & Files:** Implement `NORMAL`/`HALTED_AUTO`/`HALTED_MANUAL`/`RECOVERING` with DB-first writes and `halt` vs `close_all` separation (`worker/risk/kill_switch.py`, `tests/worker/test_kill_switch.py`).
- **Acceptance:** (1) `system_state` commits before emit; (2) Halt never auto-closes open positions; (3) >= 90% branch coverage.
### Task 8.7 — Position Reconciliation Engine (`Est: 0.5d | Risk: HIGH | Deps: 8.6 | Codes: POSITION_MISMATCH`)
- **Goal & Files:** Reconcile local state vs Delta `/positions` every cycle and halt on mismatch (`worker/risk/reconciler.py`, `tests/worker/test_reconciler.py`).
- **Acceptance:** (1) Checks qty, side, and SL/TP presence; (2) Mismatch trips `HALTED_AUTO` (`POSITION_MISMATCH`) + alert; (3) Clean and drift fixtures pass.

## Phase 9 — Advisory Layer (2d)
### Task 9.1 — LangGraph Bull/Bear/Risk Graph (`Est: 0.5d | Risk: MEDIUM | Deps: 7.2 | Codes: ADVISORY_NO_TRADE`)
- **Goal & Files:** Build 3-node LangGraph advisory workflow with zero execution tools (`worker/advisory/graph.py`, `worker/advisory/prompts.py`, `tests/worker/test_advisory_graph.py`).
- **Acceptance:** (1) Zero broker/order tool bindings; (2) Produces `TRADE`/`NO_TRADE` structured summary; (3) Prompts embed `prompt_version`.
### Task 9.2 — Fail-Closed Provider Fallback Chain (`Est: 0.5d | Risk: MEDIUM | Deps: 9.1 | Codes: LLM_UNAVAILABLE, KILL_LLM_TIMEOUT`)
- **Goal & Files:** Wire OpenRouter -> Ollama -> deterministic template blocking entry on dual failure (`worker/advisory/providers.py`, `worker/advisory/fallback.py`, `tests/worker/test_advisory_fallback.py`).
- **Acceptance:** (1) Dual failure blocks trade (never fail-open); (2) Logs `LLM_UNAVAILABLE` in `MEMORY_events`; (3) Two consecutive failures trip `KILL_LLM_TIMEOUT`.
### Task 9.3 — Per-Mode Synchronous Cycle Budget (`Est: 0.5d | Risk: LOW | Deps: 9.2 | Codes: LLM_CYCLE_OVERRUN`)
- **Goal & Files:** Enforce synchronous LLM budgets (45s scalping, 150s intraday, 500s swing) (`worker/advisory/budget.py`, `tests/worker/test_advisory_budget.py`).
- **Acceptance:** (1) Overrun aborts LLM call, returns template, logs `LLM_CYCLE_OVERRUN`; (2) Redis retry queue never handles normal calls; (3) Timeout tests pass.
### Task 9.4 — Daily & Weekly LLM Quota Tracker (`Est: 0.5d | Risk: LOW | Deps: 9.3 | Codes: LLM_QUOTA_EXCEEDED`)
- **Goal & Files:** Enforce 20–30 daily and 180 weekly LLM call limits (`worker/advisory/quota.py`, `tests/worker/test_advisory_quota.py`).
- **Acceptance:** (1) Exceeding daily or weekly cap skips LLM (`LLM_QUOTA_EXCEEDED`); (2) Resets daily counter at 00:00 IST; (3) Quota tests pass.

## Phase 10 — Execution Adapter (2d, HIGH)
### Task 10.1 — Atomic Delta Bracket Orders (`Est: 0.5d | Risk: HIGH | Deps: 8.7, 9.4 | Codes: BRACKET_ORDER_FAILED, TRADING_HALTED, KILL_API_ERRORS`)
- **Goal & Files:** Submit entry + SL + TP in one `freqtrade-delta-exchange` call (`worker/execution/bracket.py`, `tests/worker/test_bracket.py`).
- **Acceptance:** (1) Checks `system_state.TRADING_HALTED` right before submit; (2) Failed bracket aborts (`BRACKET_ORDER_FAILED`, zero retries); (3) 3 errors trip `KILL_API_ERRORS`.
### Task 10.2 — `client_order_id` Idempotency & TOTP (`Est: 0.5d | Risk: HIGH | Deps: 10.1 | Codes: MISSING_ENV`)
- **Goal & Files:** Compute deterministic `client_order_id` and attach `.env` TOTP headers (`worker/execution/idempotency.py`, `worker/execution/totp_signer.py`, `tests/worker/test_idempotency_totp.py`).
- **Acceptance:** (1) `hash(symbol + cycle_ts + side)` deterministic; (2) TOTP secret/codes never logged or persisted; (3) RFC 6238 test vector passes.
### Task 10.3 — Broker SL/TP Verification (`Est: 0.5d | Risk: HIGH | Deps: 10.1 | Codes: POSITION_MISMATCH`)
- **Goal & Files:** Verify active SL and TP at Delta `/positions` every cycle (`worker/execution/sl_tp_verifier.py`, `tests/worker/test_sl_tp_verifier.py`).
- **Acceptance:** (1) Missing SL or TP triggers `POSITION_MISMATCH` halt + alert; (2) Updates `sl_tp_verified` telemetry; (3) Mock `/positions` tests pass.
### Task 10.4 — Liquidation Proximity Monitor (`Est: 0.5d | Risk: HIGH | Deps: 10.3 | Codes: LIQUIDATION_PROXIMITY_WARN`)
- **Goal & Files:** Warn and reduce position if mark price nears within 5% of liquidation (`worker/execution/liquidation_guard.py`, `tests/worker/test_liquidation_guard.py`).
- **Acceptance:** (1) Distance < 5% emits `LIQUIDATION_PROXIMITY_WARN` and reduces size; (2) Distance >= 5% passes; (3) Boundary tests pass.

## Phase 11 — Backend API (2d)
### Task 11.1 — FastAPI Auth, CORS & Security Headers (`Est: 0.5d | Risk: MEDIUM | Deps: 2.2, 1.2 | Codes: MISSING_ENV`)
- **Goal & Files:** Set up FastAPI with Supabase JWT auth, restrictive CORS, rate limits, and CSP/HSTS (`backend/main.py`, `backend/auth/jwt.py`, `backend/middleware/security.py`, `tests/backend/test_security.py`).
- **Acceptance:** (1) `/api/v1/*` rejects missing/invalid JWT (401); (2) Security headers and CORS enforced; (3) Debug mode OFF and zero stack traces.
### Task 11.2 — REST Endpoints & Alert Cascade (`Est: 1d | Risk: MEDIUM | Deps: 11.1, 1.3 | Codes: MANUAL_HALT, TRADING_HALTED`)
- **Goal & Files:** Build `ARCHITECTURE.md` Section 3 REST routes and Telegram -> 30s Email -> DB banner cascade (`backend/api/routes.py`, `backend/services/alerts.py`, `tests/backend/test_routes_alerts.py`).
- **Acceptance:** (1) `halt` and `close-all` strictly separate; (2) Alert throttle caps 1/60s and 20/day; (3) Responses validate against Pydantic/Zod schemas.
### Task 11.3 — Authenticated WebSocket Stream (`Est: 0.5d | Risk: LOW | Deps: 11.1 | Codes: NONE`)
- **Goal & Files:** Broadcast all 8 WebSocket channels over authenticated `WS /ws/stream` (`backend/ws/manager.py`, `tests/backend/test_ws_stream.py`).
- **Acceptance:** (1) Handshake validates Supabase JWT; (2) All 8 channel payloads match schema; (3) Disconnect cleanup leaks zero sockets.
### Task 11.4 — Worker -> Backend IPC (`bot_events`) (`Est: 0.5d | Risk: MEDIUM | Deps: 11.3, 3.4 | Codes: REDIS_UNAVAILABLE`)
- **Goal & Files:** Publish `bot_events` to Redis after Postgres commit and stream to WS in < 1s (`worker/ipc/publisher.py`, `backend/ws/subscriber.py`, `tests/backend/test_ipc_pubsub.py`).
- **Acceptance:** (1) Failed DB write aborts publish; (2) Reconnect hydrates from Postgres; (3) Mock end-to-end latency < 1s.

## Phase 12 — Frontend Scaffold (1–2d)
### Task 12.1 — Next.js 15 App Router, Auth & PWA (`Est: 0.5d | Risk: LOW | Deps: 1.3 | Codes: NONE`)
- **Goal & Files:** Initialize Next.js 15 strict TS, Supabase Auth, and PWA manifest/SW (`frontend/package.json`, `frontend/app/layout.tsx`, `frontend/app/manifest.ts`, `frontend/public/sw.js`).
- **Acceptance:** (1) `tsc --noEmit` and ESLint pass; (2) Unauthenticated traffic redirects to login; (3) Manifest uses `"Next Level Bot"` and offline shell.
### Task 12.2 — Design Tokens, Fonts & Theme Adapter (`Est: 0.5d | Risk: LOW | Deps: 12.1 | Codes: NONE`)
- **Goal & Files:** Wire dark/light CSS variables, Geist + JetBrains Mono, and `nlb-theme` adapter (`frontend/app/globals.css`, `frontend/lib/theme-storage.ts`, `frontend/tests/theme.test.ts`).
- **Acceptance:** (1) Dark `#0A0A0B` default loads with zero light flash; (2) Single `#00E676`/`#008744` accent parity verified; (3) No raw browser globals in state.
### Task 12.3 — Responsive Single-Page Shell (`Est: 0.5d | Risk: LOW | Deps: 12.2 | Codes: NONE`)
- **Goal & Files:** Build 56px header, `375px` mobile stack, and `1440x900` 60/40 grid (`frontend/components/dashboard-shell.tsx`, `frontend/components/header-bar.tsx`, `frontend/tests/layout.test.tsx`).
- **Acceptance:** (1) Zero horizontal scroll at `375px` and `1440px`; (2) Skeleton shimmers replace bare spinners; (3) `prefers-reduced-motion` honored.

## Phase 13 — Frontend Dashboard (3d)
### Task 13.1 — Gate Status Card (`Est: 0.25d | Risk: LOW | Deps: 12.3 | Codes: GATE_BLOCKED`)
- **Goal & Files:** Render `PASS`/`BLOCKED`, `config_version`, and 5 mono indicators (`frontend/components/gate-status-card.tsx`, `frontend/tests/gate-card.test.tsx`).
- **Acceptance:** (1) `PASS` uses `3px` accent border; `BLOCKED` uses neutral grey (no red); (2) 5-cell skeleton shimmer on load; (3) Dark + light tested.
### Task 13.2 — Regime Badge & Structure Signal Chip (`Est: 0.25d | Risk: LOW | Deps: 12.3 | Codes: REGIME_NO_TRADE, STRUCTURE_NO_CONFLUENCE`)
- **Goal & Files:** Display regime pill and structure signal chip (`frontend/components/regime-structure-row.tsx`, `frontend/tests/regime-structure.test.tsx`).
- **Acceptance:** (1) `NO_TRADE_ZONE` and `NONE` use neutral grey (never red); (2) `aria-live="polite"` announces changes; (3) Touch targets >= 44px.
### Task 13.3 — Price Chart with OB & Sweep Overlays (`Est: 0.5d | Risk: LOW | Deps: 12.3 | Codes: NONE`)
- **Goal & Files:** Integrate TradingView Lightweight Charts with IST axis, 15% OB zones, and sweep markers (`frontend/components/price-chart.tsx`, `frontend/tests/price-chart.test.tsx`).
- **Acceptance:** (1) 420px desktop / 300px mobile height; (2) OB text labels hidden `< 640px`; (3) Empty chart shows *"Awaiting first cycle."*
### Task 13.4 — Position Card & PnL Summary Strip (`Est: 0.5d | Risk: LOW | Deps: 12.3 | Codes: LIQUIDATION_PROXIMITY_WARN`)
- **Goal & Files:** Build Position Card (`< 5%` liq warning) and 4-cell INR PnL Strip (`frontend/components/position-card.tsx`, `frontend/components/pnl-strip.tsx`, `frontend/tests/position-pnl.test.tsx`).
- **Acceptance:** (1) Red on negative PnL/`SHORT` only; (2) Empty shows *"No open position. The bot is watching."*; (3) Unit `aria-label`s present.
### Task 13.5 — Advisory Card & Recent Advisories (`Est: 0.5d | Risk: LOW | Deps: 12.3 | Codes: ADVISORY_NO_TRADE, LLM_UNAVAILABLE, LLM_CYCLE_OVERRUN`)
- **Goal & Files:** Render `TRADE`, calm grey `NO_TRADE`, `LLM_UNAVAILABLE`, and expandable history (`frontend/components/advisory-card.tsx`, `frontend/components/recent-advisories.tsx`, `frontend/tests/advisory-card.test.tsx`).
- **Acceptance:** (1) `NO_TRADE` uses neutral grey + mono reason + circle icon (never red); (2) Fallback caption shown on `LLM_UNAVAILABLE`; (3) Accordion shows `prompt_version`.
### Task 13.6 — Kill-Switch Controls (`HALT` + `CLOSE-ALL`) (`Est: 0.5d | Risk: MEDIUM | Deps: 12.3, 11.2 | Codes: MANUAL_HALT, TRADING_HALTED`)
- **Goal & Files:** Build separated `HALT`/`Resume` and `CLOSE-ALL` (typed confirm) modals plus state pill (`frontend/components/kill-switch-controls.tsx`, `frontend/tests/kill-switch.test.tsx`).
- **Acceptance:** (1) `HALT` and `CLOSE-ALL` use separate flows; (2) `"CLOSE-ALL"` exact match required; (3) `ESC` and focus-return tested.
### Task 13.7 — Alert Toasts, Empty States & Banners (`Est: 0.25d | Risk: LOW | Deps: 12.3 | Codes: TRADING_HALTED, REDIS_UNAVAILABLE`)
- **Goal & Files:** Implement toast stack, non-blocking *"Reconnecting..."*, and halted top banners (`frontend/components/alert-toast-stack.tsx`, `frontend/components/status-banner.tsx`, `frontend/tests/alerts-banners.test.tsx`).
- **Acceptance:** (1) WS loss shows amber banner (no modal); (2) Normal toasts dismiss in 6s, halts persist; (3) Halted banner exposes `Resume`.
### Task 13.8 — WebSocket Client & DB Hydration (`Est: 0.5d | Risk: LOW | Deps: 11.3, 13.1–13.7 | Codes: NONE`)
- **Goal & Files:** Connect `WS /ws/stream` with auto-reconnect and REST hydration (`frontend/lib/ws-client.ts`, `frontend/lib/api-client.ts`, `frontend/tests/ws-client.test.ts`).
- **Acceptance:** (1) Zod validates all incoming REST/WS payloads; (2) Reconnect re-hydrates from Postgres; (3) Zero business logic in React components.

## Phase 14 — Backtest & Validation (2–3d)
### Task 14.1 — Walk-Forward Validation Harness (`Est: 1d | Risk: LOW | Deps: 7.3, 8.5 | Codes: CONFIG_VERSION_MISMATCH`)
- **Goal & Files:** Build walk-forward runner using identical `config_version`, next-bar fills, fees, and slippage (`scripts/walk_forward.py`, `tests/scripts/test_walk_forward.py`).
- **Acceptance:** (1) Taker 0.05%/maker 0.02%, slippage 0.02–0.05%, 70% limit fill; (2) Zero look-ahead bias; (3) Deterministic unit test passes.
### Task 14.2 — Monte Carlo Bootstrap Simulator (`Est: 0.5d | Risk: LOW | Deps: 14.1 | Codes: NONE`)
- **Goal & Files:** Run 5,000 resampled equity paths for 95th-percentile DD and ruin risk (`scripts/mc_bootstrap.py`, `tests/scripts/test_mc_bootstrap.py`).
- **Acceptance:** (1) Executes 5,000 bootstrap paths; (2) Reports 95th-percentile DD and ruin probability; (3) Seeded unit test deterministic.
### Task 14.3 — Parameter Sensitivity Analysis (`Est: 0.5d | Risk: LOW | Deps: 14.1 | Codes: NONE`)
- **Goal & Files:** Evaluate +/- 20% parameter shifts to verify robust plateaus over sharp peaks (`scripts/sensitivity_report.py`, `tests/scripts/test_sensitivity.py`).
- **Acceptance:** (1) Reports plateau metrics cleanly; (2) Never mutates `config/strategy_*.yaml`; (3) Smoke test passes.
### Task 14.4 — Ablation Comparison Report (`Est: 0.5d | Risk: LOW | Deps: 14.2, 14.3 | Codes: NONE`)
- **Goal & Files:** Compare baseline vs. sweep-only vs. sweep+OB net of fees (`scripts/ablation_report.py`, `docs/VALIDATION_REPORT.md`).
- **Acceptance:** (1) Reports Sharpe, DD, and win rate across all 3 variants; (2) Confirms Sharpe >= 1.0 and WR >= 50%; (3) Records `config_version`.

## Phase 15 — Dry-Run (4 weeks, calendar)
### Task 15.1 — Delta Demo Dry-Run Activation (`Est: 0.5d | Risk: MEDIUM | Deps: 10.4, 11.4, 13.8, 14.4 | Codes: PAXG_DISABLED_AT_STARTUP`)
- **Goal & Files:** Run `worker`, `backend`, and `frontend` in `TRADING_MODE=dry_run` on Delta demo (`config/env.dry_run.example`, `docs/MEMORY.md`).
- **Acceptance:** (1) All services live with telemetry streaming; (2) PAXG startup check logged in DB; (3) Telegram -> Email -> Banner cascade verified.
### Task 15.2 — Weekly Dry-Run Review & Audit (`Est: 28d calendar | Risk: LOW | Deps: 15.1 | Codes: POSITION_MISMATCH`)
- **Goal & Files:** Execute weekly reconciliation, halt-log, and LLM quota audits for 4 calendar weeks (`scripts/weekly_audit.py`, `docs/MEMORY.md`).
- **Acceptance:** (1) 4 weekly entries logged in `MEMORY.md`; (2) Zero bot-bug kill switches; (3) LLM calls <= 30/day.
### Task 15.3 — Dry-Run Promotion Criteria Tracker (`Est: 0.5d | Risk: LOW | Deps: 15.2 | Codes: NONE`)
- **Goal & Files:** Render live pass/fail status for all 6 PRD dry-run promotion criteria (`frontend/components/promotion-tracker.tsx`, `frontend/tests/promotion-tracker.test.tsx`).
- **Acceptance:** (1) Shows >=4w, DD<=10%, WR>=45%, 0 bug halts, 100% recon, sign-off; (2) Blocks live sign-off if any fails; (3) Reset-to-week-1 tested.

## Phase 16 — Pre-Launch Security Audit (1d, BLOCKING)
### Task 16.1 — VIBEKIT Security Audit Gate (`Est: 0.5d | Risk: LOW | Deps: 15.3 | Codes: NONE`)
- **Goal & Files:** Verify every checkbox in `VIBEKIT/checklists/security-audit.md` (`VIBEKIT/checklists/security-audit.md`, `docs/MEMORY.md`).
- **Acceptance:** (1) Auth, SQLi, XSS, CSRF, CORS, and headers tested; (2) Supabase RLS verified; (3) Zero unresolved findings.
### Task 16.2 — VIBEKIT Trading Bot Audit Gate (`Est: 0.5d | Risk: HIGH | Deps: 16.1 | Codes: TRADING_HALTED`)
- **Goal & Files:** Verify every item in `VIBEKIT/checklists/trading-bot-audit.md` (`VIBEKIT/checklists/trading-bot-audit.md`, `docs/MEMORY.md`).
- **Acceptance:** (1) Trade-only API key (no withdrawals) verified; (2) `TRADING_HALTED` and kill-switch drills pass; (3) TOTP absent from logs/DB.
### Task 16.3 — Secret Scan, Hygiene & Debug Off (`Est: 0.5d | Risk: LOW | Deps: 16.2 | Codes: NONE`)
- **Goal & Files:** Run full Git history secret scan, prune unused dependencies, verify `DEBUG=false` (`.github/workflows/ci.yml`, `docs/MEMORY.md`).
- **Acceptance:** (1) Zero leaked secrets in Git history; (2) Dead files/deps removed; (3) Production debug mode OFF.

## Phase 17 — Live Deployment (0.5d)
### Task 17.1 — Controlled Live Rollout (`₹10,000`) (`Est: 0.5d | Risk: HIGH | Deps: 16.3 | Codes: TRADING_HALTED, PAXG_DISABLED_AT_STARTUP`)
- **Goal & Files:** Enable `TRADING_MODE=live` with ₹10,000 capital after dashboard sign-off (`docs/MEMORY.md`).
- **Acceptance:** (1) Sign-off recorded in `MEMORY_events`; (2) Startup recon and SL/TP verification pass live; (3) BTC disabled unless risk-budget passes.
### Task 17.2 — First-Week Daily Manual Review (`Est: 0.5d | Risk: LOW | Deps: 17.1 | Codes: POSITION_MISMATCH`)
- **Goal & Files:** Perform daily reconciliation, slippage vs. backtest, and halt checks for 7 days (`docs/MEMORY.md`).
- **Acceptance:** (1) 7 daily entries logged in `MEMORY.md`; (2) 100% position reconciliation match; (3) Live fees/slippage align with backtest.

## TASK-LEVEL RULES
- No task may be marked done without passing its acceptance criteria, lint, type checks, and tests.
- Any **HIGH**-risk task (`worker/risk/`, `worker/execution/`, `system_state`, or live switch) requires explicit `"go"` from the user before coding (`RULES.md` Section 7).
- `docs/MEMORY.md` must be updated after every task.
- If a task reveals a gap in `PRD.md` or `ARCHITECTURE.md`, **STOP** and flag it—do not improvise.

## Future Strategies
New strategies plug in via `worker/strategy/base.py` + registry. Adding a strategy = new subclass + `@register` + new `config/strategy_{mode}.yaml` + `MEMORY.md` ADR + backtest + 4-week dry-run. No changes to gate, risk, or execution.
