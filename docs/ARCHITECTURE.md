# Architecture — Delta India Algorithmic Trading Bot

**Stack Summary:** Frontend on **Next.js 15 (App Router)**, **React 19**, **TypeScript (strict)**, **Tailwind CSS v4**, **shadcn/ui**, **Radix UI**, **Framer Motion**, and **TradingView Lightweight Charts** (PWA-enabled for v2 APK). Backend & worker on **Python 3.11+**, **FastAPI**, **Freqtrade + `freqtrade-delta-exchange`**, **`pyvsmc`**, **LangGraph**, and **APScheduler**. Data & infra on **Supabase (PostgreSQL + Auth)**, **Redis**, **Vercel**, and **Railway/Render**, with **OpenRouter** (primary) and **Ollama** (fallback) for advisory-only LLMs.

---

## 1. FOLDER STRUCTURE

- `/frontend` — Next.js 15 App Router PWA dashboard, responsive 375px-first UI, and Supabase Auth client.
  - `/frontend/app` — App Router entry page, login route, and PWA manifest/service worker registration.
  - `/frontend/components` — Single-page dashboard cards (gate, regime, chart, position, PnL, advisory, halt controls).
  - `/frontend/lib` — Typed REST/WebSocket client hooks, tabular formatting helpers, and API-agnostic state stores.
- `/backend` — FastAPI REST + WebSocket API gateway serving authenticated dashboard queries and live telemetry.
  - `/backend/api` — Versioned REST routers (auth verification, snapshots, kill-switch, config, reconciliation).
  - `/backend/ws` — WebSocket connection manager broadcasting Redis pub/sub streams to connected clients.
  - `/backend/services` — Read/command services, Supabase JWT validation, rate-limit middleware, and alert dispatcher.
- `/worker` — Standalone scheduled bot engine running independently of the web API and frontend.
  - `/worker/gates` — Data quality gate, macro blackout check (`forexfactory`), and deterministic pre-trade gate.
  - `/worker/strategy` — Regime classifier (with hysteresis), `pyvsmc` sweep/OB confluence, and MTF conflict resolver.
  - `/worker/risk` — Instrument eligibility, correlation guard, Kelly/leverage sizer, kill-switch state machine, reconciliation.
  - `/worker/advisory` — LangGraph bull/bear/risk advisory workflow, call budget tracker, and rule-based fallback template.
  - `/worker/execution` — `freqtrade-delta-exchange` bracket order adapter, idempotency hashing, and TOTP signer.
- `/shared` — Cross-service JSON schemas, Pydantic/TypeScript contract definitions, and canonical halt/abort reason codes.
  - `/shared/schemas` — Shared API request/response, WebSocket event, and telemetry payload definitions.
  - `/shared/constants` — Canonical uppercase snake halt/abort reason codes and risk limit constants.
- `/config` — Versioned YAML strategy parameters (`strategy_scalping.yaml`, `strategy_intraday.yaml`, `strategy_swing.yaml`).
  - `/config/strategy_scalping.yaml` — Versioned 5m candle (60s cycle) indicator, gate, and risk multipliers.
  - `/config/strategy_intraday.yaml` — Versioned 15m candle (3min cycle) indicator, gate, and risk multipliers.
  - `/config/strategy_swing.yaml` — Versioned 1h candle (10min cycle) indicator, gate, and risk multipliers.
- `/scripts` — Offline validation and ops scripts (`mc_bootstrap.py`, `walk_forward.py`, `reconcile.py`).
  - `/scripts/mc_bootstrap.py` — Monte Carlo drawdown and tail-risk stress-test runner.
  - `/scripts/walk_forward.py` — Out-of-sample walk-forward validation using identical backtest cost/fill rules.
  - `/scripts/reconcile.py` — Manual/cron CLI position and broker SL/TP audit against Delta `/positions`.
- `/db` — Versioned PostgreSQL SQL migrations, RLS policies, and schema reference documentation.
  - `/db/migrations` — Ordered SQL schema migrations including `system_state` and audit tables.
  - `/db/policies` — Supabase Row-Level Security (RLS) policy definitions for single-user read isolation.

---

## 2. DATA FLOW (text-based)

**Primary Pipeline Chain:**
`Delta WebSocket -> Data & Event Quality Gate -> Deterministic Pre-Trade Gate (ADX, Choppiness, ATR, RVOL, BB Width) -> Regime Classifier -> pyvsmc Structure Confluence -> Instrument Eligibility & Correlation Guard -> Deterministic Risk Engine (Kelly, Drawdown, Leverage) -> LangGraph Advisory (Advisory Only) -> Freqtrade Bracket Order via freqtrade-delta-exchange -> PostgreSQL Audit Tables`

1. **Startup & Pre-Cycle Checks (Worker):**
   - Load `system_state.TRADING_HALTED` from PostgreSQL before any cycle -> if true -> abort (`TRADING_HALTED`).
   - Load `config/strategy_{mode}.yaml` and verify `config_version` matches active DB record -> if mismatch -> block live cycle (`CONFIG_VERSION_MISMATCH`).
   - Fetch PAXG contract size from Delta `/products` and run `LOT_TOO_LARGE` eligibility -> if fails -> disable PAXG (`PAXG_DISABLED_AT_STARTUP`).
2. **Market Ingestion & Reconciliation:**
   - Delta WebSocket streams live candles/ticks -> if disconnected > 30s -> trip kill switch (`KILL_WS_DISCONNECT`).
   - Worker reconciles local open positions & SL/TP with Delta `/positions` -> if mismatch or missing broker SL/TP -> trip kill switch (`POSITION_MISMATCH`) + alert.
   - Monitor mark price vs liquidation price -> if within 5% -> emit warning (`LIQUIDATION_PROXIMITY_WARN`) and reduce position.
   - **WebSocket Reconnection Backfill:** (a) fetch missed candles via Delta REST from `last_known_ts` to now, (b) validate gap — if gap > 2x timeframe, treat as `DATA_GAP_DETECTED` and skip the next cycle, (c) log `WS_BACKFILL_COMPLETED` with gap duration, (d) only resume normal cycles after gap is filled and validated.
3. **Data & Event Quality Gate (`P0-11`):**
   - Delta candles -> stale check (age > 2x timeframe) -> abort (`DATA_STALE`).
   - OHLC integrity & zero-volume check -> malformed or zero-volume candle -> abort (`DATA_MALFORMED`).
   - `forexfactory` macro calendar check (CPI, FOMC, NFP +/- 30 min) -> inside blackout window -> abort (`MACRO_BLACKOUT`).
4. **Deterministic Pre-Trade Gate (`P0-1`):**
   - Compute ADX, Choppiness Index, ATR, RVOL, and BB Width (cached in Redis) -> untradeable chop, low volume, or extreme volatility -> abort (`GATE_BLOCKED`).
5. **Regime Classifier (`P0-2` & Hysteresis):**
   - Classify `TRENDING`, `RANGING`, `HIGH_VOLATILITY`, or `NO_TRADE_ZONE` using ADX > 25 entry / ADX < 20 exit hysteresis -> if `NO_TRADE_ZONE` -> abort (`REGIME_NO_TRADE`).
   - Multi-timeframe check (1h vs 5m) -> if upper TF disagrees -> cancel lower-TF setup (`MTF_CONFLICT_CANCELLED`).
6. **Structure Confluence (`pyvsmc`):**
   - Detect liquidity sweep + valid order block alignment -> if no confluence -> abort (`STRUCTURE_NO_CONFLUENCE`).
7. **Instrument Eligibility & Correlation Guard (`P0-10`):**
   - Check open positions across modes for same symbol -> if conflict -> abort (`MODE_CONFLICT_BLOCKED`).
   - Check `min_lot_notional * SL% > risk_budget` -> if exceeds -> skip (`LOT_TOO_LARGE`).
   - Check 8h funding (`abs(funding) > 0.05%` and hold > 4h) -> if TP is adjusted upward to cover funding cost -> record `FUNDING_TP_ADJUSTED` and proceed; if trade is skipped -> abort and record `FUNDING_COST_REJECTED`.
   - Check 30-day rolling correlation (`corr > 0.7`) -> aggregate exposure; if combined risk > 3% -> abort (`CORRELATION_CAP_EXCEEDED`).
8. **Deterministic Risk Engine (`P0-4`):**
   - Verify `TRADING_HALTED` = false, Kelly <= 0.5, risk <= 2%, leverage <= 5x -> violation -> abort (`RISK_LIMIT_EXCEEDED`).
   - Verify IST calendar windows: cumulative DD <= 15% (`DRAWDOWN_LIMIT_15PCT`), daily loss <= 2% (`DAILY_LOSS_2PCT`), weekly loss <= 5% (`WEEKLY_LOSS_5PCT`).
9. **Advisory LLM Layer (LangGraph — Advisory Only):**
   - Check daily (20–30) and weekly (180) quotas -> exceeded -> abort (`LLM_QUOTA_EXCEEDED`).
   - Invoke LangGraph (bull/bear/risk nodes) -> if 2 consecutive timeouts/failures across OpenRouter & Ollama -> fall back to deterministic template, log `LLM_UNAVAILABLE`, trip `KILL_LLM_TIMEOUT`, and abort entry (fail-closed).
   - If advisory outputs `NO_TRADE` -> log rationale and abort (`ADVISORY_NO_TRADE`).
10. **Execution, Audit & Alert Cascade:**
    - Compute deterministic `client_order_id = hash(symbol + cycle_ts + side)`.
    - Re-check `system_state.TRADING_HALTED` -> submit single Delta bracket order (entry + SL + TP) via `freqtrade-delta-exchange` -> if bracket fails -> abort (`BRACKET_ORDER_FAILED`); if 3 consecutive API errors -> trip `KILL_API_ERRORS`.
    - Persist all cycle snapshots, funding costs, advisories, and trade records to PostgreSQL; publish telemetry over Redis to FastAPI WebSocket.
    - Dispatch alerts (throttled: max 1/trade event/60s, 20/day): Telegram -> 30s fallback to Email -> fallback to PostgreSQL dashboard banner (`alert_log`).

---

## 3. FRONTEND <-> BACKEND API CONTRACT

All REST endpoints require a valid Supabase Auth JWT in the `Authorization` header (only `GET /health` is public). State-changing `POST` endpoints additionally require CSRF protection, strict Pydantic validation, and Redis-backed rate limiting; privileged actions (`resume`, `close-all`) enforce step-up verification.

- **Auth & Session:**
  - `GET /api/v1/auth/session` — Request: none — Response: user id, email, role, session expiry (UTC).
- **Telemetry & Snapshots:**
  - `GET /api/v1/gate/latest?symbol={sym}&mode={mode}` — Request: symbol + mode query params — Response: pass/fail boolean, `reason_code`, ADX, Choppiness, ATR, RVOL, BB Width, timestamp (UTC).
  - `GET /api/v1/regime/latest?symbol={sym}&mode={mode}` — Request: symbol + mode query params — Response: regime enum, hysteresis state, `mtf_aligned` boolean, upper-TF regime, timestamp.
  - `GET /api/v1/structure/latest?symbol={sym}&mode={mode}` — Request: symbol + mode query params — Response: signal side, sweep coordinates, OB zone bounds (`high`, `low`), confluence score.
  - `GET /api/v1/positions/current` — Request: none — Response: active positions array (`symbol`, `mode`, `side`, `qty`, `entry_price`, `sl_price`, `tp_price`, `liquidation_dist_pct`, `unrealized_pnl_inr`).
  - `GET /api/v1/pnl/summary` — Request: none — Response: equity (INR), daily/weekly/cumulative PnL & drawdown %, Sharpe ratio, win rate, IST reset countdowns.
  - `GET /api/v1/advisories/history?limit=20` — Request: pagination query (`limit`, `cursor`) — Response: advisories list (`decision`, rationale summary, `prompt_version`, `provider`, `config_version`, `fallback_used`, `ts_utc`).
  - `GET /api/v1/reconcile/status` — Request: none — Response: last check timestamp, local-vs-broker match boolean, mismatch details, `broker_sl_tp_verified` boolean.
- **Control & Configuration:**
  - `GET /api/v1/config/active` — Request: none — Response: active `config_version` per mode, symbol eligibility flags (BTC/ETH/PAXG), dry-run promotion progress (`weeks_completed`, criteria booleans).
  - `POST /api/v1/kill-switch/halt` — Request: `{ reason, confirm: true }` — Response: updated `system_state` record (`HALTED_MANUAL`, `TRADING_HALTED: true`, `halt_triggered_at`).
  - `POST /api/v1/kill-switch/resume` — Request: `{ acknowledgement, totp_verified }` — Response: updated `system_state` record (`RECOVERING` -> `NORMAL`, `halt_cleared_at`, `halt_cleared_by`).
  - `POST /api/v1/positions/close-all` — Request: `{ confirm_phrase, reason }` — Response: submitted close order IDs, resulting position state (strictly decoupled from halt).

**WebSocket Contract (`WS /ws/stream`, authenticated via Supabase JWT on handshake):**
- `price`: `{ channel: "price", symbol, timeframe, ohlcv, mark_price, liquidation_dist_pct, ts_utc }`
- `gate`: `{ channel: "gate", symbol, mode, passed, reason_code, indicators, ts_utc }`
- `regime`: `{ channel: "regime", symbol, mode, regime, adx_hysteresis_state, mtf_aligned, ts_utc }`
- `structure`: `{ channel: "structure", symbol, mode, sweep_markers, ob_zones, signal, ts_utc }`
- `advisory`: `{ channel: "advisory", symbol, mode, decision, summary, prompt_version, provider, fallback_used, ts_utc }`
- `position`: `{ channel: "position", positions, unrealized_pnl_inr, realized_pnl_inr, sl_tp_verified, ts_utc }`
- `alerts`: `{ channel: "alerts", alert_id, severity, code, message, delivery_status, ts_utc }`
- `halt_state`: `{ channel: "halt_state", state, trading_halted, halt_reason, triggered_at_utc, ts_utc }`

---

## 4. DATABASE SCHEMA OVERVIEW

All tables live in Supabase PostgreSQL with Row-Level Security (RLS) enabled, parameterized queries only, and UTC timestamps. Primary audit indexes target `(symbol, mode, created_at DESC)`:

- `trades`: `id`, `client_order_id` (unique), `symbol`, `mode`, `side`, `qty`, `entry_price`, `sl_price`, `tp_price`, `leverage`, `status`, `broker_order_id`, `realized_pnl`, `fees`, `config_version`, `opened_at`, `closed_at`.
- `decisions`: `id`, `cycle_ts`, `symbol`, `mode`, `outcome` (`ENTER`/`ABORT`), `reason_code`, `config_version`, `created_at`.
- `gate_snapshots`: `id`, `symbol`, `mode`, `adx`, `choppiness`, `atr`, `rvol`, `bb_width`, `passed`, `reason_code`, `created_at`.
- `regime_snapshots`: `id`, `symbol`, `mode`, `regime`, `adx_value`, `hysteresis_state`, `upper_tf_regime`, `created_at`.
- `structure_signals`: `id`, `symbol`, `mode`, `signal_type`, `sweep_level`, `ob_high`, `ob_low`, `confluence_passed`, `created_at`.
- `advisories`: `id`, `symbol`, `mode`, `decision`, `bull_view`, `bear_view`, `risk_note`, `summary`, `provider`, `prompt_version`, `fallback_used`, `created_at`.
- `funding_costs`: `id`, `trade_id` (FK -> `trades.id`), `symbol`, `funding_rate_8h`, `expected_hold_hours`, `estimated_cost_inr`, `tp_adjusted`, `created_at`.
- `correlation_snapshots`: `id`, `window_days`, `btc_eth_corr`, `btc_paxg_corr`, `eth_paxg_corr`, `combined_risk_pct`, `created_at`.
- `system_state`: `id` (singleton row), `state` (`NORMAL`/`HALTED_AUTO`/`HALTED_MANUAL`/`RECOVERING`), `TRADING_HALTED` (boolean), `halt_reason` (unique uppercase code), `halt_triggered_at`, `halt_cleared_at`, `halt_cleared_by`, `updated_at`.
- `config_versions`: `id`, `mode`, `config_version`, `yaml_sha256`, `is_active`, `notes`, `activated_at`.
- `MEMORY_events`: `id`, `event_type`, `severity`, `code`, `payload_json`, `config_version`, `created_at`.
- `alert_log`: `id`, `event_code`, `channel_attempted` (`TELEGRAM`/`EMAIL`/`DASHBOARD`), `delivery_status`, `error_detail`, `created_at`.

**Persistence Rule:** Only `worker` and `backend` (via Supabase service-role key) write to audit and `system_state` tables; the frontend holds read-only RLS-scoped user access and invokes mutations strictly through FastAPI.

---

## 5. KILL-SWITCH STATE MACHINE

- **States:** `NORMAL`, `HALTED_AUTO`, `HALTED_MANUAL`, `RECOVERING`.
- **Automatic Halt Transitions (`NORMAL` -> `HALTED_AUTO`):**
  - 3 consecutive Delta API errors (`KILL_API_ERRORS`).
  - Delta WebSocket disconnect > 30s (`KILL_WS_DISCONNECT`).
  - 2 consecutive LLM provider timeouts/failures (`KILL_LLM_TIMEOUT`).
  - Cumulative drawdown > 15% of starting equity (`DRAWDOWN_LIMIT_15PCT`).
  - Daily loss > 2% of equity (`DAILY_LOSS_2PCT`, resets 00:00 IST only if no higher-severity halt is active).
  - Weekly loss > 5% of equity (`WEEKLY_LOSS_5PCT`, resets Monday 00:00 IST).
  - Local vs Delta `/positions` mismatch or missing broker SL/TP (`POSITION_MISMATCH`).
  - Redis unavailable > 60s (`REDIS_UNAVAILABLE`).
- **Manual Halt & Recovery Transitions:**
  - `NORMAL` -> `HALTED_MANUAL`: user clicks Halt (`MANUAL_HALT`).
  - `HALTED_AUTO` / `HALTED_MANUAL` -> `RECOVERING`: user triggers Resume after confirming health checks + reconciliation pass.
  - `RECOVERING` -> `NORMAL`: worker completes one clean position reconciliation + startup config check without errors.
  - Any state -> same state on process crash/restart: startup reads `system_state.TRADING_HALTED` from PostgreSQL before scheduling any cycle, guaranteeing zero halt-loss across restarts.
- **Persistence Guarantee:** Every state transition writes `TRADING_HALTED`, `halt_reason`, `halt_triggered_at`, `halt_cleared_at`, and `halt_cleared_by` to `system_state` inside a DB transaction **before** emitting WebSocket events or external alerts.
- **CRITICAL — Halt vs. Close All Separation:** `"halt"` and `"close_all"` are strictly separate actions. Halting stops all new order entries immediately while leaving existing positions open with their broker-side SL/TP bracket intact. `"Close all"` is an explicit, independent user action (dedicated dashboard button + confirmation modal) and is never triggered automatically on halt. Never auto-close on halt; broker-side bracket orders remain the primary safety net.

---

## 6. LLM CALL BUDGET & FALLBACK CHAIN

- **LangGraph Nodes:** Deterministic pipeline feeds a 3-node advisory graph (`bull` analyst -> `bear` analyst -> `risk` reviewer) producing structured rationale text (`TRADE` or `NO_TRADE`). The graph holds zero order-execution tools or broker credentials.
- **Per-Cycle Guard:** Maximum 1 LangGraph advisory invocation per qualified setup. Advisory is SYNCHRONOUS within the cycle (no queue). Per-mode cycle budget for LLM: scalping 45s, intraday 150s, swing 500s. If the LLM call exceeds the per-mode budget, abort the call, use the deterministic fallback template, log `LLM_CYCLE_OVERRUN`, and continue the cycle. The Redis `'advisory queue'` is ONLY for retry of failed advisories, never for normal execution.
- **Quotas (Tracked in Redis + `advisories`):** Daily cap of **20–30 calls/day** and weekly cap of **180 calls/week** (budget < ₹500/month). Exceeding quota skips LLM and aborts entry (`LLM_QUOTA_EXCEEDED`).
- **Fallback Chain (Fail-Closed):** OpenRouter free tier (primary) -> local Ollama (fallback) -> deterministic rule-based advisory template -> log `LLM_UNAVAILABLE` in `MEMORY_events` and block trade entry. Never fail-open.
- **Versioning:** Every prompt carries an immutable `prompt_version` tag stored on each `advisories` row; any prompt edit requires incrementing `prompt_version`.
- **Halt on LLM Failure:** After 2 consecutive timeouts across both providers, `KILL_LLM_TIMEOUT` sets `TRADING_HALTED = true` until manual/health recovery clears it.

---

## 7. TOTP HANDLING FLOW

- At worker startup, `DELTA_TOTP_SECRET` is read solely from `.env` / host environment variables into the in-memory `freqtrade-delta-exchange` adapter to generate time-based OTP headers when Delta India 2FA is active.
- The TOTP secret and generated OTP codes are **never logged**, **never persisted in PostgreSQL or Redis**, and **never transmitted to FastAPI responses or the Next.js client bundle**.
- **Rotation Procedure:** Generate a new 2FA seed in Delta Exchange India account security settings, update `DELTA_TOTP_SECRET` in Railway/Render environment variables, restart the worker process cleanly during a `HALTED_MANUAL` window, verify one read-only `/positions` call succeeds, then resume to `NORMAL`.

---

## 8. CONFIG & PARAMETER MANAGEMENT

- `config/strategy_scalping.yaml`, `config/strategy_intraday.yaml`, and `config/strategy_swing.yaml` are the **single source of truth** for all indicator thresholds, ATR/Kelly multipliers, lookbacks, and regime boundaries (never hardcoded in Python, `.env`, or DB).
- Each YAML carries a `config_version` identifier and SHA-256 digest synced to `config_versions` in PostgreSQL at startup and displayed prominently on the dashboard.
- Parameter changes require bumping `config_version`, committing the YAML update, and logging the change in `docs/MEMORY.md` before restarting the worker.
- Backtest runs (`scripts/walk_forward.py`, `scripts/mc_bootstrap.py`) and the live/dry-run worker MUST reference the exact same `config_version`; any mismatch blocks the live cycle and logs `CONFIG_VERSION_MISMATCH`.

---

## 9. TIMEZONE & SCHEDULING

- **Storage Boundary:** Every database timestamp (`created_at`, `cycle_ts`, `halt_triggered_at`) is stored strictly in **UTC**.
- **IST Windowing:** Daily (`00:00 IST`) and weekly (`Monday 00:00 IST`) loss resets, dry-run calendar weeks, and dashboard session boundaries are computed in **`Asia/Kolkata` (IST)** and converted to UTC at the DB query/storage boundary.
- **Scheduler:** Worker cycles run via **APScheduler** configured with `timezone="Asia/Kolkata"` (60s scalping / 5m candles, 3min intraday / 15m candles, 10min swing / 1h candles).
- **Rate-Limit Guard:** Redis token/quota counters enforce Delta India limits (**20,000 weighted quota / 5 min**; **500 matching-engine ops/sec per product**) before every outbound REST call.

---

## 10. DEPLOYMENT TOPOLOGY

- **Vercel:** Hosts the Next.js 15 PWA frontend (`APP_URL`) with public Supabase URL/anon key only; connects to FastAPI over HTTPS/WSS.
- **Railway / Render (Two Separate Processes):**
  - `backend` service: FastAPI REST + WebSocket server handling client auth, queries, kill-switch commands, and alert triggers.
  - `worker` service: APScheduler + Freqtrade + `pyvsmc` + LangGraph engine running the autonomous trading loop.
- **Supabase:** Managed PostgreSQL (audit tables + `system_state`) and Supabase Auth (single-user JWT provider).
- **Redis (Upstash or Railway Redis):** Rate-limit counters, pre-trade gate cache, alert throttle counters (1/event/60s, 20/day), and pub/sub bus for WebSocket fan-out.
- **Redis Criticality:** If Redis is unreachable for >10s, the worker MUST fail-closed — no new entries, log `REDIS_UNAVAILABLE`, and auto-halt (`HALTED_AUTO`) after 60s if not recovered. Existing positions remain protected by broker-side bracket orders (Layer 1). Never trade without gate or rate-limit state.
- **Disaster Recovery:** `worker` executes independently of `backend` and Vercel. If Vercel or FastAPI goes offline, `worker` keeps scheduled cycles, risk checks, `/positions` reconciliation, and DB writes running uninterrupted; upon reconnect, the dashboard hydrates directly from PostgreSQL.
- **Worker <-> Backend IPC:** Worker writes all state changes to PostgreSQL FIRST (source of truth), then publishes a compact event to Redis pub/sub channel `'bot_events'`. Backend subscribes to `'bot_events'` and broadcasts to dashboard WebSockets. Latency budget: <1s from worker event to dashboard. DB write MUST succeed before pub/sub publish; if DB write fails, cycle aborts.
- **Dry-Run vs. Live Isolation:** Environment variable `TRADING_MODE` isolates Delta India demo (`dry_run`) from production (`live`); switching to `live` is blocked unless all 6 dry-run promotion criteria pass and manual dashboard sign-off is logged.
- **Secrets Flow:** Broker API keys (trade-only, withdrawals disabled), `DELTA_TOTP_SECRET`, LLM keys, Telegram/SMTP credentials, and Supabase service-role key live strictly in Railway/Render `.env` secrets—never in Git or client bundles.
- **Network & Edge Security:** FastAPI enforces restrictive CORS (`APP_URL` only), security headers (CSP, `X-Content-Type-Options`, HSTS), debug mode OFF in production, and zero stack-trace exposure.
- **Offline Validation Parity:** `/scripts/walk_forward.py` and `/scripts/mc_bootstrap.py` enforce next-bar fills, taker `0.05%` / maker `0.02%` fees, `0.02–0.05%` slippage, and `70%` limit fill probability using the identical `config_version`.

---

## 11. RISK / SAFETY DIAGRAM (text-based)

**Defense-in-Depth Control Hierarchy (Top-Down Override, Bottom-Up Survival):**

- **Layer 3 — Dashboard-Side Manual Halt & Close-All (Human Override):**
  - Authenticated operator triggers `POST /api/v1/kill-switch/halt` (halts new entries only, preserving SL/TP) OR explicitly confirms `POST /api/v1/positions/close-all` (flattens open exposure).
- **Layer 2 — Worker-Side Kill Switch & Persistent State (Autonomous Guard):**
  - Reads `system_state.TRADING_HALTED` before every cycle and order -> enforces Kelly/drawdown/correlation caps -> reconciles `/positions` every cycle -> persists `HALTED_AUTO` to PostgreSQL before sending Telegram/Email/Dashboard alerts.
- **Layer 1 — Broker-Side Bracket Orders (LAST RESORT — SURVIVES EVERYTHING):**
  - Every entry submits Entry + Stop-Loss + Take-Profit atomically in one Delta API call. Even if frontend, FastAPI, worker, Redis, and PostgreSQL all crash simultaneously, Delta Exchange India's matching engine enforces hard SL/TP protection on open positions.
- **Safety Guarantee:** Layer 1 never depends on Layer 2 or Layer 3 to protect open capital; Layer 2 never depends on Layer 3 to halt new trades.
