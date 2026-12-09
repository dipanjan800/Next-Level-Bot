# Project Memory — Delta India Algorithmic Trading Bot

## 1. Current State
- Current Phase: Phase 11 (1/3) — Task 11.1a Done
- Active Task: Pending Phase 11 Task 11.1b (REST endpoints)
- Last Completed Task: Task 11.1a (FastAPI scaffold + /health + Supabase JWT auth + security middleware)
- Last Updated (UTC): 2026-12-09T05:22Z

## 2. Dry-Run Promotion Progress (Phase 15)
- Weeks completed: 0 / 4
- Criteria (a) 4 weeks: [ ]
- Criteria (b) dry-run max DD <= 10%: [ ]
- Criteria (c) dry-run win rate >= 45%: [ ]
- Criteria (d) zero bot-bug halts: [ ]
- Criteria (e) 100% position reconciliation: [ ]
- Criteria (f) manual sign-off: [ ]
- Promotion blocked until all six pass.

## 3. Decision Log (ADR — append newest at top)
### 2026-12-09 — Task 11.1a FastAPI Scaffold, Supabase JWT Auth & Security Middleware
- **Separate backend process & pool (`backend/db.py`, `backend/main.py`):** Added standalone FastAPI entrypoint (`debug=False`, generic 500 JSON handler, global `/health`) with its own `asyncpg` pool (`init_backend_pool`/`close_backend_pool`) invoked inside `lifespan` per `docs/ARCHITECTURE.md`.
- **Fail-closed settings (`backend/config.py`):** `Settings(BaseSettings)` validates `SUPABASE_URL`, `SUPABASE_DB_URL`, and `APP_URL` scheme at startup and derives `{SUPABASE_URL}/auth/v1/.well-known/jwks.json` + issuer `{SUPABASE_URL}/auth/v1` without requiring `SUPABASE_JWT_SECRET`; `@lru_cache(maxsize=1)` with `reset_settings()` enables clean offline test isolation (`ASGITransport` tests run without lifespan/DB).
- **Strict ES256 JWKS validation (`backend/auth/jwt.py`):** Updated from HS256 secret verification to Supabase JWT Signing Keys (`ES256` / ECC P-256) using cached JWKS (`httpx` + `jwt.PyJWKSet`, 300s TTL) with automatic single forced refresh on `kid` rotation, explicit header check rejecting non-`ES256` (`alg=none`, `HS256`), strict `verify_exp=True`, `verify_aud=True` (`"authenticated"`), `verify_iss=True`, `leeway=30`, and `role == "authenticated"` enforcement. Dependency `get_current_user` uses `Header(default=None)` to return strict `401` (`WWW-Authenticate: Bearer`) instead of FastAPI's `422`, logging `auth_failure` at `WARNING` without token contents.
- **Route-aware CSP & dynamic `APP_URL` CORS (`backend/middleware/security.py`):** Enforces `API_CSP` (`default-src 'none'; frame-ancestors 'none'`) on `/api/*` & `/health`, `DOCS_CSP` on `/docs`/`/redoc`/`/openapi.json`, conditional HSTS (`APP_URL` HTTPS or `ENV=production`), and `DynamicCORSMiddleware` resolving exact `APP_URL` per request without failing pytest collection before fixtures set env vars.
- **Real protected route (`backend/api/auth.py`):** Implemented `GET /api/v1/auth/session` returning `SessionResponse(user_id, email, role, expires_at)`. Added `17` offline backend tests (`621` total tests: `535` Python + `86` TypeScript).

### 2026-12-09 — Task 10.4 Liquidation Proximity Monitoring & Phase 10 Complete
- **Dedicated 10s job & endpoints:** Registered `monitor_liquidations` (`10s`, `LIQUIDATION_MONITOR_INTERVAL_SECONDS`) in `worker/main.py`. Skips all REST calls when DB has 0 `FILLED` trades; otherwise queries `GET /v2/positions/margined` (`liquidation_price` + signed `size`) and `GET /v2/tickers/{symbol}` (`mark_price`).
- **Thresholds (`shared/constants/risk_limits.py`):** `LIQUIDATION_WARN_DISTANCE_PCT = 0.05` (`5%` -> `WARN` log + `memory_events` row, no close) and `LIQUIDATION_DANGER_DISTANCE_PCT = 0.02` (`< 2%` or `<= 0` -> emergency full market close using authoritative `abs(broker_size)` and `compute_emergency_close_id()`).
- **Safe close-before-cancel ordering & audit:** `emergency_close_position()` executes zero-retry `POST /v2/orders` (`order_type="market_order"`, `reduce_only=True`) FIRST, then calls `DELETE /v2/orders/all` cleanup AFTER, records fail-soft `memory_events` rows (`liquidation_warn`, `liquidation_emergency_close`, `liquidation_emergency_close_failed`), and halts via crash-safe `_handle_position_mismatch` reusing `ReasonCode.LIQUIDATION_PROXIMITY_WARN` (on close success) and `ReasonCode.POSITION_MISMATCH` (on close failure).

### 2026-12-09 — Task 10.3 Broker SL/TP Verification & DB Position Reconciliation
- **Child SL/TP inspection via `GET /v2/orders?product_id={id}&states=open,pending`:** Added `DeltaOrderClient.get_open_orders(product_id)` and `verify_sl_tp_present(...)` inspecting `stop_order_type == "stop_loss_order"` / `"take_profit_order"` (with inline `bracket_*` fallback) and matching close side.
- **Tri-state return (`bool | None`):** `True` resets `SL_TP_VERIFY_KEY` (`sl_tp_verify:consecutive_api_errors`); `False` (confirmed naked position) halts immediately with `ReasonCode.POSITION_MISMATCH`; `None` (API/network error) increments the consecutive verify-error counter in Redis and halts after `3` consecutive unknowns (`90s` across 30s polls).
- **60s recent-fill grace & multi-row qty aggregation:** `reconcile_positions()` aggregates `db_filled_qty_by_symbol`, skips SL/TP verify while `age < 60s` (`sl_tp_verify_skipped_recent_fill` DEBUG log), flags ghost positions (`broker_size > 0`, `db_filled == 0`, `db_open == 0`) and size mismatches with `POSITION_MISMATCH`, and closes orphan DB `FILLED` rows cleanly via `close_filled_trade_from_fills()`.
- **Crash-safe mismatch handler & no auto-recreate:** `_handle_position_mismatch()` catches all DB/transition errors cleanly and calls synchronous `log_reconciliation_failed()` during `RECOVERING` (stays `RECOVERING`). Missing SL/TP halts for manual intervention in v1 rather than auto-recreating legs.

### 2026-12-08 — Task 10.2 Fill Detection & Position Reconciliation
- **Option A (30s REST polling via APScheduler):** Added `register_interval_job` in `worker/scheduler.py` and registered global `reconcile_orders` (`30s`) in `worker/main.py` calling `reconcile_orders_and_positions()`. Uses `/v2/orders/{id}` + `/v2/positions?product_id=...` + `/v2/fills` via fail-soft `_get_signed()` helpers on `DeltaOrderClient`.
- **Delta IOC partial fill semantics:** Delta returns `state="cancelled"` with `0 < unfilled_size < size` on partial IOC fills; `fill_detector.py` treats any order with `filled_qty = size - unfilled_size > 0` as `FILLED` (updating actual `qty`) rather than discarding live open positions as `CANCELLED`.
- **Fast IOC fill+close in single poll:** If an `OPEN` order is filled AND `/v2/positions` already reports `{}` (flat) at the first 30s poll, reconciles directly `OPEN -> CLOSED` with weighted closing fill PnL/fees and logs both `trade_filled_fast` and `trade_closed_fast` (`SL` vs `TP`, `duration_sec`).
- **PNL / Fee accounting contract (`portfolio_risk.py` parity):** `compute_realized_pnl()` computes **GROSS INR** (`(exit - entry) * qty * contract_value * direction * USDT_INR_RATE`, quantized `0.01`, never deducting fees); `compute_total_fees()` stores entry + closing fees separately in INR quantized `0.0001`.
- **Closing fills & `start_time` units:** Sorts `/v2/fills` oldest-first, identifies closing fills via shrinking `|meta_data.new_position.size|` (handles both `LONG` `N->0` and `SHORT` `-N->0` and stops at `0`), and verifies `GET /v2/fills` `start_time` unit per Delta docs as **microseconds** (`int(ts * 1_000_000)` with automatic ms and unfiltered Python-filter fallbacks).

### 2026-12-08 — Task 10.1b Leverage Snap Guard & Phase 15 Manual Verification Prerequisites
- **`set_leverage()` slider ownership (`worker/execution/delta_orders.py`):** Moved `snap_leverage` inside `DeltaOrderClient.set_leverage(..., *, slider_values=None, symbol=None)` so any direct caller or `place_bracket_order()` gets floored leverage (`<= intent.leverage`). Logs `INFO "leverage_snapped"` (`original`, `snapped`) only when snapping changes the value; logs `WARNING "set_leverage_called_without_sliders"` (non-raising guard) if `slider_values` is omitted.
- **Fallback telemetry (`worker/risk/startup_products.py`):** Added `"leverage_slider_values"` to `fallback_fields` when `ui_config.leverage_slider_values` is absent in raw `/v2/products` payloads so `using_fallback_product_meta` reports all substituted fields.
- **Phase 15 dry-run safety prerequisites:** Documented manual live-credential demo verification gates for bracket atomicity (`ui_config.show_bracket_orders: false`) and `min_trade_size = 1`, plus a 6-step `LIVE_PRODUCT_FALLBACKS` update procedure in Section 4.

### 2026-12-08 — Task 10.1 Delta Bracket Order Submission & Product Fallback Fix
- **Option B (custom async `httpx` + `pyotp`):** Direct REST client (`worker/execution/delta_orders.py`) over `freqtrade-delta-exchange` avoids pulling in Freqtrade/CCXT runner dependencies and preserves `mypy --strict`, `DeltaRateLimiter`, and strict zero-retry order submission.
- **Atomic bracket & IOC:** Single `POST /v2/orders` sends `limit_order` at `intent.entry_price_usd` (`time_in_force="ioc"`), `bracket_stop_loss_price`, `bracket_take_profit_price`, and `bracket_stop_trigger_method="mark_price"`. Syntactic `ioc` support confirmed in Delta docs; live demo order test deferred until demo API keys replace `PLACEHOLDER`.
- **Fail-closed pre-order leverage sync:** `snap_leverage` floors `intent.leverage` down onto `product.leverage_slider_values` (prevents over-leverage / invalid step errors like `2.5x` on `[1, 10, ...]`), then calls `POST /v2/products/{product_id}/orders/leverage` BEFORE `POST /v2/orders`; aborts on error.
- **Idempotency & DB status:** `client_order_id = sha256(f"{symbol}:{cycle_ts_iso}:{side}")[:32]` (fits Delta's 32-char limit) + Postgres `is_client_order_id_used()` guard; `trades` inserted only on success with `status='OPEN'` (`'PENDING'` violates `0001_core_trading_tables.sql` CHECK constraint).
- **Zero retries & kill switch:** Zero retries on `POST /v2/orders` per `docs/RULES.md` Section 4; `worker/execution/api_errors.py` tracks consecutive failures in Redis and calls `transition_to_halted_auto(ReasonCode.KILL_API_ERRORS)` at `3` (`try/finally` reset).
- **TOTP conditional & HMAC:** `build_delta_auth_headers` attaches `X-TOTP = pyotp.TOTP(secret).now()` only when `DELTA_TOTP_SECRET` is set and `!= "REPLACE_ME"`, and signs `HMAC-SHA256(secret, METHOD + ts + path + qs + raw_body)` over exact wire JSON bytes. Secret/signature/TOTP never logged.
- **Advisory non-blocking (PRD deviation):** `_stage_execution` logs `advisory.decision` (`pre_execution_advisory`) but does NOT block entry — deterministic template fallback always emits `TRADE`, so gating on advisory would paradoxically make the bot more permissive during LLM outages.
- **`/v2/products` fallback fix:** Verified live `https://api.india.delta.exchange/v2/products` (`BTCUSD` `27`, `ETHUSD` `3136`, `PAXGUSD` `123006`) and demo both return `null` for `min_trade_size`/`max_leverage`. Added required `product_id: int > 0` to `ProductInfo` and `LIVE_PRODUCT_FALLBACKS` in `worker/risk/startup_products.py` (preserving API-supplied `id` when present so demo uses `84`/`1699`/`169532` and live uses `27`/`3136`/`123006`).

### 2026-12-08 — Task 9.1c-ii-b `_stage_advisory` Chain Wiring & Phase 9 Complete
- Wired `ChainedLLMClient` (`OpenRouterClient` + budget/config-guarded `OllamaClient`) into `worker/cycle.py:_stage_advisory` with atomic Redis quota reservation (`check_and_increment_quota(calls=N)`), `on_llm_success()`, and `on_llm_failure()`.
- **Per-mode routing (Decision 1: A):** `scalping` uses deterministic template only (`use_llm=False`, zero quota calls); `intraday` runs 1-node `build_risk_only_graph` (`calls=1`, Ollama `num_predict=200`, `bull_view`/`bear_view` set to `"Skipped (intraday risk-only mode)."`); `swing` runs full 3-node `build_graph` (`calls=3`, Ollama `num_predict=600`).
- **Failure counting & quota isolation (Decisions 2 & 3: A):** `asyncio.TimeoutError`, `advisory is None`, and unexpected exceptions trigger `on_llm_failure()` (halting at `KILL_LLM_TIMEOUT = 2` consecutive failures); quota denials (`LLM_QUOTA_EXCEEDED`) and Redis errors at quota check (`REDIS_UNAVAILABLE_quota`) fall back to template **without** incrementing the failure counter.
- **Ollama guard (Decision 4):** `should_add_ollama(per_intent_timeout)` checks `per_intent_timeout >= 45` first, then non-empty `OLLAMA_HOST` (`!= "REPLACE_ME"`); skips log at `DEBUG` (`ollama_skipped_budget`, `ollama_not_configured`).
- **Dynamic provider attribution (Decision 5):** `generate_llm_advisory(..., llm_client, mode)` passes `llm_client.provider_name` (populated via `ChainedLLMClient.last_provider_used`) through to `Advisory.provider`.
- `worker/advisory/ollama.py`: Added `num_predict: int | None = None` override (defaulting to `OLLAMA_NUM_PREDICT` env or `600`).

### 2026-12-08 — Task 9.1c-ii-a Redis LLM Quota, Failure Counter & Health Coordinator
- Task 9.1c-ii-a: Redis quota (`worker/advisory/quota.py`, atomic Lua `INCRBY`, ISO week-year via `isocalendar()[0]`, TTLs `90_000s` / `700_000s`) + consecutive failure counter (`worker/advisory/failure_counter.py`, no TTL so state survives restarts) + health coordinator (`worker/advisory/health.py`, `KILL_LLM_TIMEOUT_THRESHOLD = 2`, `try/finally` reset). Supports `calls=N` for atomic graph reservation (`3` calls per graph run in `9.1c-ii-b`). Zero `cycle.py` edits in `9.1c-ii-a`.

### 2026-12-08 — Task 9.1c-i Ollama Fallback Client & ChainedLLMClient Abstraction
- Task 9.1c-i: `LLMClient` ABC with `provider_name` property. `OllamaClient` (`POST /api/chat`, `stream=false`, `num_predict=600`, default `llama3.2:3b`, 30s timeout). `ChainedLLMClient` sequential fallback with `last_provider_used` tracking and fault-isolated `aclose()`. `OpenRouterClient` subclasses `LLMClient`. Zero `_stage_advisory` / `cycle.py` changes (`9.1c-ii` wires).

### 2026-12-08 — Task 9.1b-ii OpenRouter HTTP Client & _stage_advisory Routing
- Task 9.1b-ii: `OpenRouterClient` with `httpx` (30s per-call timeout, `openrouter_key_missing` logged at DEBUG). `assemble_advisory_from_state` folds confidence into `summary` safely (float/range/VETO guards). `_stage_advisory` routes: `scalping` -> template always; `intraday`/`swing` -> LangGraph+OpenRouter with `per_intent_timeout = llm_budget_seconds / max(1, len(intents))`. `LLM_CYCLE_OVERRUN` on `TimeoutError`; template fallback on any failure; `llm_client.aclose()` in `finally`. Every LLM call logged (`llm_call` event) for 9.1c quota tracking.

### 2026-12-08 — Task 9.1b-i LangGraph Advisory DAG Skeleton & Prompt Guards
- Task 9.1b-i: LangGraph `StateGraph` (`langgraph 1.2.25`, verified `py.typed`) with SEQUENTIAL flow (`START -> input -> bull -> bear -> risk -> finalize -> END`). `<TRADE_DATA>` prompt delimiters defend against prompt injection; all system prompts deny tools/function calling/broker credentials. Prompt version `"p1"`. Injectable async `LlmFn` keeps graph pure and offline-testable (OpenRouter HTTP in 9.1b-ii). Bear receives `bull_response` for adversarial critique; Risk parses structured JSON with markdown-fence + `raw_decode` fallback (`error="parse_failed"` on malformed output). Sequential chosen for deterministic debugging; parallelize in v2.

### 2026-12-07 — Task 9.1a Deterministic Template Advisory
- Task 9.1a: Deterministic template advisory (`worker/advisory/template.py`, `worker/advisory/state.py`). Zero-refetch context passing (Option e) — `run_cycle` passes in-memory `aligned`/`passed_structures`/`eligible` to `_stage_advisory` via optional kwargs. `bear_view` always uses deterministic mode disclaimer (`BEAR_VIEW_TEMPLATE_DISCLAIMER`). Confidence 3-tier (`>0.8` high, `>=0.6` medium, `<0.6` low). Funding from authoritative `PositionIntent`/`EligibleSignal`. `save_advisory` fail-soft. No LLM yet (Phase 9.1b adds LangGraph).

### 2026-12-07 — Task 8.3c Wire _stage_risk & Cycle Auto-Resume — PHASE 8 COMPLETE
- Task 8.3c: `_stage_risk` returns `list[PositionIntent]`, `auto_resume_check` runs BOTH in `run_cycle` (before `halt_check` — CRITICAL: allows auto-resume to actually execute) AND in `_stage_risk` (defensive + standalone-testable). DD breach calls `transition_to_halted_auto` and drops intents (`InvalidTransitionError`/DB error still drops). Empty intents logs `risk_skipped_no_intents` + `cycle_stage` (`stage="risk"`). `_stage_advisory`/`_stage_execution` accept `intents`. PHASE 8 (4/4) COMPLETE — full risk engine.

### 2026-12-07 — Task 8.3b Kill-Switch State Machine (system_state)
- Task 8.3b: Implemented `KillSwitchState(StrEnum)` (`NORMAL`, `HALTED_AUTO`, `HALTED_MANUAL`, `RECOVERING`) and exact 6-edge `ALLOWED_TRANSITIONS` in `worker/risk/kill_switch.py` honoring `0002_support_tables.sql` CHECK invariants (`RECOVERING` keeps `halt_cleared_* = NULL`; `-> NORMAL` sets `halt_cleared_at/by` preserving `halt_triggered_at`). Consolidated `SYSTEM_STATE_SINGLETON_ID = 1` in `shared/constants/db.py`. Daily 2% / Weekly 5% auto-resume uses 1-step atomic `HALTED_AUTO -> NORMAL` gated on both IST rollover and `1h` cooldown (`can_auto_resume`). Read errors fail-closed to synthetic `HALTED_AUTO` (`TRADING_HALTED`); `UPDATE 0` concurrency loss returns `False` cleanly.

### 2026-12-07 — Task 8.3a Portfolio Drawdown Tracker & Peak Equity Persistence
- Task 8.3a: Portfolio DD tracker. Hybrid DD (peak-based cumulative via `min(0, ...)`, PnL-based daily/weekly). Inclusive boundaries (`<= -limit`). `Decimal` throughout (`PORTFOLIO_DD_MAX_DECIMAL`, `DAILY_LOSS_PCT_MAX_DECIMAL`, `WEEKLY_LOSS_PCT_MAX_DECIMAL`). Migration `0003_peak_equity.sql` + `0003_rls_peak_equity.sql`. Precedence: `DRAWDOWN_LIMIT_15PCT` > `WEEKLY_LOSS_5PCT` > `DAILY_LOSS_2PCT`. `should_halt=False` for DD (halt only in 8.3b). DB read fail-closed, peak write fail-soft. Fees subtracted (`SUM(COALESCE(realized_pnl, 0) - fees)`).

### 2026-12-07 — Task 8.2 Kelly + ATR Contract-Risk Position Sizer
- Task 8.2: Contract-risk sizing (`qty = risk_amount / per_contract_risk` after tick rounding). SL rounds AWAY from entry (conservative). Kelly half with `p=0.45` default. 2% cap + YAML 1.5% both bind. Post-rounding `actual_risk` assertion. Funding TP recomputed on real ATR `tp_pct` (authoritative — `8.1b-ii`'s `adjusted_tp_pct` is placeholder). PHASE 8 (2/3) DONE.

### 2026-12-07 — Task 8.1b-ii Correlation Guard & _stage_eligibility Wiring
- Task 8.1b-ii: Daily log returns (31 candles → 30 returns), Pearson corr from `numpy`, Redis 1h cache (`corr:30d:{sorted_a}:{sorted_b}`). Combined risk uses `Decimal` (avoids `0.01+0.02` float drift). Strict `>` boundaries (`corr > 0.7`, `combined > 0.03`). `current_positions` dormant until Phase 10. `_stage_strategy` now returns `(symbol, signal)` pairs. PHASE 8 (2/3) — eligibility layer complete.

### 2026-12-07 — Task 8.1b-i 8h Funding Rate Guard & Percent-to-Fraction Normalization
- Task 8.1b-i: Funding check adjusts TP by `abs(funding_rate) * periods`. CRITICAL: Delta returns `funding_rate` as PERCENTAGE POINTS (`0.05` = `0.05%`); we divide by `100` to get decimal fraction (`0.0005`). Sanity validator rejects `|rate| > 1%`. `_PCT` constants documented as fractions. Direction-agnostic `abs()` — favorable funding not reduced in v1.

### 2026-12-07 — Task 8.1a Startup /v2/products, Lot Size & Mode-Conflict Eligibility
- Task 8.1a: Startup `/products` fetch, PAXG-only validation (BTC/ETH checked per-cycle), `ProductInfo` with Delta's `contract_value` + `min_trade_size` fields. `LOT_TOO_LARGE` via `lot_notional_inr = min_trade_size * contract_value * entry_price_usd * USDT_INR_RATE`. `MODE_CONFLICT_BLOCKED` blocks same-symbol different-mode. `EligibleSignal` Pydantic model (internal, no Zod).

### 2026-12-07 — Task 7.2 SwingStrategy & structure_signals DB Persistence — PHASE 7 COMPLETE
- Task 7.2: First actual strategy (`SwingStrategy`). Confidence = `confluence_score`. `NONE` reason = `REGIME_NO_TRADE` (mismatch) or `STRUCTURE_NO_CONFLUENCE` (structure missing). Unregistered modes return `[]` gracefully. `save_structure_snapshot` fail-soft. PHASE 7 COMPLETE.

### 2026-12-07 — Task 7.1 pyvsmc Liquidity Sweep & Unmitigated OB Detection
- Task 7.1: `pyvsmc` structure detection. Sweep recency = last 5 bars (`SWEEP_RECENCY_BARS = 5`) with close re-invalidation guard. Doji guard (`ob_low < ob_high`) enforced before OB selection. Confluence scoring `0.40`/`0.40`/`0.20`. Benchmark: `2.27–2.99 ms` for 300 bars. No Redis cache needed (fast enough). `structure_signals` DB write deferred to Task 7.2.

### 2026-12-07 — Task 6.3 Strategy Interface (ABC + Registry) — PHASE 6 COMPLETE
- Task 6.3: Strategy ABC with `@classmethod` `mode()`, config validation in `__init__`, `evaluate_with_guards` wrapper applies `HIGH_VOLATILITY`/`NO_TRADE_ZONE` filter (returns `REGIME_NO_TRADE`). `register()` rejects non-subclass/abstract/duplicate/invalid-mode. PHASE 6 COMPLETE (regime + MTF + strategy contract).

### 2026-12-07 — Task 6.2 Multi-Timeframe Conflict Resolver
- Task 6.2: Conservative MTF resolver in `worker/strategy/mtf_resolver.py` enforcing 1h precedence for scalping (`5m`) and intraday (`15m`), with `swing` (`1h`) skipped (`upper_tf_regime=None`, `mtf_aligned=True`). Upper-TF 1h classification is read-only (`min_required=211`, no `save_state` for 1h). Dedicated `_stage_mtf` runs `save_snapshot` with resolved `$6=upper_tf_regime` and `mtf_aligned`, aborting with `MTF_CONFLICT_CANCELLED` only if no aligned tradable symbols remain.

### 2026-12-07 — Task 6.1 Three-Layer Regime Classifier & Hysteresis
- Task 6.1: 3-layer regime classifier. Layer 1 ATR (YAML thresholds 1.5/0.8), Layer 2 EMA200 slope (0.005), Layer 3 ADX hysteresis (entry>25, exit<20). RegimeType stays 4 states + direction field. Redis primary + PG fallback with 24h staleness guard. Writes regime_snapshots on each classification (audit + fallback). No 18/22 magic numbers.

### 2026-12-07 — Task 5.3b Pre-Trade Gate, Cache, Warmup & 5m Feed
- Task 5.3b: Pre-trade gate wired. 5m feed added. Warmup REST hydration. Redis cache fail-open on read, fail-closed on write. Known limitation: _stage_data still on synthetic (unify in Phase 6 follow-up).

### 2026-12-05 — Task 5.3a Candle Buffer & Deterministic Pre-Trade Indicators
- Decision: Task 5.3a: CandleBuffer (deque 300, same-ts upsert), indicators via ta + manual CI/RVOL. bb_width is FRACTIONAL (0.005 not 0.5). MIN_CANDLES = 100. All indicators fail-closed on NaN. ta is unmaintained (0.11.0, 2021) — flagged as risk; manual fallback noted.
- Why: Provide O(1) bounded historical bar retention with live-tick upsert and verified non-NaN indicator calculation before adding Redis gate caching and cycle wiring in Task 5.3b.
- Alternatives rejected: Appending duplicate same-timestamp WS ticks, using `bollinger_wband()` percentage output directly, or letting NaN comparisons pass gate checks.
- Files affected: `pyproject.toml`, `.pre-commit-config.yaml`, `worker/data/candle_buffer.py`, `worker/gates/indicators.py`, `worker/tests/test_indicators.py`, `docs/MEMORY.md`
- config_version before/after: `"v1"` (unchanged)

### 2026-12-05 — Task 5.2 Macro-Event Blackout Gate
- Decision: Task 5.2: Static JSON macro calendar (config/macro_calendar.json) manually updated monthly. Regex keyword matching for CPI/FOMC/NFP. mtime_ns cache. Fails closed on missing/invalid config. Blackout window +/- 30 min.
- Why: Keep macro event protection deterministic and immune to third-party web scraper / anti-bot failures while preserving clean mtime-based monthly hot reloads and fail-closed startup/cycle guarantees.
- Alternatives rejected: Live web scraping via `forexfactory` package or unauthenticated calendar APIs in v1.
- Files affected: `config/macro_calendar.json`, `worker/gates/macro_blackout.py`, `worker/cycle.py`, `worker/tests/test_macro_blackout.py`, `docs/MEMORY.md`
- config_version before/after: `"v1"` (unchanged)

### 2026-12-05 — Task 5.1 Pre-Indicator Data Quality Gate
- Decision: Task 5.1: Data Quality Gate (DATA_STALE, DATA_MALFORMED). Moved timeframe_to_seconds to shared/utils.py. Synthetic candles used temporarily until real data wiring in Task 5.3.
- Why: Reject stale (>2x timeframe), empty, zero-volume, non-finite, or inconsistent OHLC bars before running any indicator math while keeping cycle scaffold tests green until live candle buffering lands.
- Alternatives rejected: Duplicating `timeframe_to_seconds` in `worker/gates/` or failing existing cycle tests against an unpopulated buffer.
- Files affected: `shared/utils.py`, `worker/data/rest_client.py`, `worker/gates/{__init__.py,data_quality.py}`, `worker/cycle.py`, `worker/tests/test_data_quality.py`, `docs/MEMORY.md`
- config_version before/after: `"v1"` (unchanged)

### 2026-12-05 — Task 4.4 Redis Health Monitor & Auto-Halt (Phase 4 Complete)
- Decision: Task 4.4: RedisHealthMonitor with 10s block and 60s HALTED_AUTO (DB update with trading_halted=false guard). Phase 4 complete (Data Ingestion).
- Why: Guarantee Redis outages >10s block outbound entries immediately and prolonged >60s outages persist HALTED_AUTO to PostgreSQL without overwriting manual halts or crashing on DB errors.
- Alternatives rejected: Polling Redis synchronously in cycles without background monitoring or un-halting system_state automatically on ping recovery.
- Files affected: `worker/data/redis_health.py`, `worker/main.py`, `worker/tests/test_redis_health.py`, `docs/MEMORY.md`
- config_version before/after: `"v1"` (unchanged)

### 2026-12-05 — Task 4.3 Redis Sliding-Window Rate Limiter
- Decision: Task 4.3: redis.asyncio with Lua script for weighted sliding window (500/1s and 20k/5m). Fail-closed on Redis errors. RateLimitExceeded raised in REST client, caught in WS backfill.
- Why: Enforce Delta API rate limits atomically across concurrent async tasks with 5s Redis timeouts and fail-closed REDIS_UNAVAILABLE protection without risking partial window consumption or IP bans.
- Alternatives rejected: Non-atomic Python ZCARD+ZADD pipelines, summing ZSET timestamps instead of weight suffixes, or returning empty lists silently on rate-limit blocks.
- Files affected: `.env.example`, `pyproject.toml`, `.pre-commit-config.yaml`, `shared/redis_client.py`, `worker/data/{rest_client.py,delta_ws.py}`, `worker/main.py`, `worker/tests/test_redis_client.py`, `docs/MEMORY.md`
- config_version before/after: `"v1"` (unchanged)

### 2026-12-05 — Task 4.2 Delta REST Candle Backfill & Gap Guard
- Decision: Task 4.2: DeltaRestClient with httpx (30s timeout, 429 retry). WebSocket backfill keyed by (symbol, timeframe), sorted ascending, gap > 2x timeframe blocked with DATA_GAP_DETECTED. 6 unit tests.
- Why: Recover short WebSocket disconnect gaps cleanly in chronological order without false triggers at initial startup or unsafe automatic trading after large data outages.
- Alternatives rejected: Keying `last_ts` only by `symbol`, skipping reverse-chronological sorting, or backfilling on initial boot before any candle arrives.
- Files affected: `pyproject.toml`, `.pre-commit-config.yaml`, `worker/data/{rest_client.py,delta_ws.py}`, `worker/tests/test_rest_client.py`, `docs/MEMORY.md`
- config_version before/after: `"v1"` (unchanged)

### 2026-12-05 — Task 4.1 Delta WebSocket Client & Candle Contract
- Decision: Task 4.1: DeltaWebSocketClient with websockets>=12.0, supports compact/verbose keys + microseconds, background task in main.py, reconnect with 1-60s backoff, KILL_WS_DISCONNECT log after 30s. 6 unit tests.
- Why: Stream real-time 1m/15m/1h BTCUSD/ETHUSD/PAXGUSD candlesticks over Delta India WebSocket with deterministic backoff and 30s disconnect visibility without blocking APScheduler startup or shutdown.
- Alternatives rejected: HTTP polling for live candles or `supabase-py` / sync `websocket-client` inside the async worker loop.
- Files affected: `pyproject.toml`, `.pre-commit-config.yaml`, `shared/schemas/candle.py`, `worker/data/{__init__.py,delta_ws.py}`, `worker/main.py`, `worker/tests/test_delta_ws.py`, `docs/MEMORY.md`
- config_version before/after: `"v1"` (unchanged)

### 2026-12-05 — Task 3.4 Deterministic Cycle Scaffold & Live Halt Check (Phase 3 Complete)
- Decision: Task 3.4: run_cycle scaffold with live DB halt check (fail-closed), 7 placeholder stages (data, gate, regime, structure, risk, advisory, execution), top-level exception handling to protect scheduler. Phase 3 complete.
- Why: Ensure every scheduled cycle queries live DB kill-switch state before downstream stages, fails closed on missing state or errors, and isolates exceptions from crashing APScheduler.
- Alternatives rejected: Caching `trading_halted` only at startup (misses runtime dashboard halts) or letting stage exceptions propagate into APScheduler loop.
- Files affected: `worker/cycle.py`, `worker/main.py`, `worker/tests/{test_cycle.py,test_scheduler.py,test_logging.py}`, `docs/MEMORY.md`
- config_version before/after: `"v1"` (unchanged)

### 2026-12-05 — Task 3.3 Structured Logging (structlog) & Contextvars Trace ID
- Decision: Task 3.3: structlog with ProcessorFormatter for stdlib bridging, LOG_FORMAT env var (json/console), redact_sensitive_fields processor, contextvars-based trace_id per cycle. 4 unit tests.
- Why: Correlate worker cycle logs end-to-end across downstream async calls and third-party libraries while guaranteeing API keys, TOTP, JWTs, and DB DSNs are redacted before output.
- Alternatives rejected: Passing bound loggers manually into every function signature or leaving unredacted standard logging formatters.
- Files affected: `pyproject.toml`, `.pre-commit-config.yaml`, `shared/logging_config.py`, `worker/main.py`, `worker/tests/test_scheduler.py`, `worker/tests/test_logging.py`, `docs/MEMORY.md`
- config_version before/after: `"v1"` (unchanged)

### 2026-12-05 — Task 3.2 Fail-Closed Startup Checks & Config Version Seeder
- Decision: Task 3.2: Fail-closed startup checks (env validation, init_pool, system_state halt warning, config_version match). Added scripts/seed_config_versions.py to populate DB on first run.
- Why: Guarantee worker never schedules trading cycles with missing credentials, unseeded state, or stale/mismatched strategy YAML versions, while ensuring DB pool cleanup on any startup error.
- Alternatives rejected: Crashing when `system_state.trading_halted` is true (prevents dashboard-visible heartbeat/status), or seeding `config_versions` without transactional deactivation of prior active rows.
- Files affected: `worker/startup.py`, `worker/main.py`, `worker/tests/test_startup.py`, `scripts/seed_config_versions.py`, `docs/MEMORY.md`
- config_version before/after: `"v1"` (unchanged)

### 2026-12-05 — Task 3.1 Worker Entrypoint & Asia/Kolkata APScheduler Heartbeat
- Decision: Task 3.1: AsyncIOScheduler heartbeat, Asia/Kolkata, 60/180/600s intervals from YAML, coalesce + max_instances=1 + misfire 30s, cross-platform SIGINT/SIGTERM handler (Windows fallback via call_soon_threadsafe), standard logging (structlog in 3.3). 6 unit tests, 63 total.
- Why: Establish the deterministic worker scheduling heartbeat and clean shutdown flow before adding fail-closed startup DB/config checks in Task 3.2.
- Alternatives rejected: Sync `BlockingScheduler` (incompatible with async `asyncpg` pool) or POSIX-only `loop.add_signal_handler` (raises `NotImplementedError` on Windows).
- Files affected: `pyproject.toml`, `.pre-commit-config.yaml`, `worker/scheduler.py`, `worker/main.py`, `worker/tests/test_scheduler.py`, `docs/MEMORY.md`
- config_version before/after: `"v1"` (unchanged)

### 2026-12-05 — Task 2.3 Worker Async DB Pool & Parameterized Query Helpers
- Decision: Added `worker/db.py` (`init_pool`, `get_pool`, `close_pool`, `fetch_val`, `fetch_one`, `fetch_all`, `execute`) backed by `asyncpg.create_pool` with `ssl="require"`, `statement_cache_size=0`, `min_size=1`, `max_size=5`, and 5s connect/command timeouts; added 8 mocked unit tests in `worker/tests/test_db.py`; added `asyncpg>=0.29.0`, `asyncpg-stubs>=0.29.0`, and `pytest-asyncio>=0.24.0` to `pyproject.toml` and `.pre-commit-config.yaml`. Total suite: 143 tests (`57` Python + `86` TypeScript).
- Why: Provide a native async PostgreSQL connection pool enforcing `$1, $2` parameterized queries, fail-closed `MISSING_ENV` checks, secret redaction on pool errors, and `RULES.md` Section 4 5-second DB timeouts.
- Alternatives rejected: `supabase-py` HTTP client (no raw parameterized SQL pool) or loading `.env` implicitly inside `worker/db.py`.
- Files affected: `pyproject.toml`, `.pre-commit-config.yaml`, `worker/db.py`, `worker/tests/test_db.py`, `docs/MEMORY.md`
- config_version before/after: `"v1"` (unchanged)

### 2026-12-04 — Task 2.2 RLS Policies, Supabase Apply & 3-Role Verification (Phase 2 Complete)
- Decision: Task 2.2: 12 tables + RLS applied to Supabase (Mumbai region). 3-role test verified (`service_role` full, `authenticated` SELECT-only, `anon` blocked). `memory_events` INFO filtered. Phase 2 complete.
- Why: Enforce least-privilege default-deny DB access so frontend JWT reads via RLS while worker/FastAPI mutate via `service_role`, keeping `memory_events` INFO noise out of direct client reads.
- Alternatives rejected: Putting helper functions inside `0001_rls_core_trading.sql`, adding redundant explicit `DENY` policies, or granting frontend direct table writes.
- Files affected: `db/policies/{0000_helpers.sql,0001_rls_core_trading.sql,0002_rls_support.sql,README.md}`, `docs/MEMORY.md` (applied with `db/migrations/{0001_core_trading_tables.sql,0002_support_tables.sql}`)
- config_version before/after: `"v1"` (unchanged)

### 2026-12-03 — Task 1.4 Strategy Configs, Hard Caps & Safe Loader (1.4a + 1.4b)
- Decision: Task 1.4b: frozen `StrategyConfig` Pydantic model with nested sub-configs; hard caps enforced via `Field(le=...)` bound to `shared/constants/risk_limits.py`; safe YAML loader (`yaml.safe_load` + mode regex + mapping check + mode-match check); 15 unit tests covering loaders, hard caps, invariants, immutability, and file-not-found. Phase 1 complete with 135 tests total (`49` Python + `86` TypeScript).
- Why: Keep strategy thresholds cleanly separated in versioned YAML while guaranteeing immutable hard safety caps fail closed at load time.
- Alternatives rejected: Mutable config objects or post-load ad-hoc validation helpers.
- Files affected: `shared/constants/risk_limits.py`, `config/strategy_{scalping,intraday,swing}.yaml`, `config/README.md`, `shared/schemas/{strategy_config.py,config_loader.py,__init__.py,README.md,tests/test_strategy_config.py}`, `pyproject.toml`, `.pre-commit-config.yaml`
- config_version before/after: N/A -> `"v1"` (scalping, intraday, swing)

### 2026-12-03 — Task 1.3 Parity Harness & Zod Mirrors (1.3a + 1.3b)
- Decision: Task 1.3b: parity harness with committed fixture (`29` schema cases + `34` reason codes + `1` unknown negative). `--check` flag prevents drift (`verify.sh` + CI). Reason code parity from Task 1.1 deferred check now complete.
- Why: Guarantee identical JSON validation behavior across Python Pydantic v2 and TypeScript Zod v3 without coupling Vitest to a Python runtime.
- Alternatives rejected: Subprocess Python calls from Vitest or `git diff --exit-code` blocking pre-commit local verification.
- Files affected: `scripts/gen_parity_fixtures.py`, `shared/schemas/tests-ts/fixtures/parity.json`, `shared/schemas/tests-ts/parity.test.ts`, `scripts/verify.sh`, `.github/workflows/ci.yml` (plus 1.3a TS/Zod files)
- config_version before/after: N/A (YAMLs deferred to Task 1.4)

### 2026-12-03 — Task 1.2 Pydantic v2 Schema Contracts (1.2a + 1.2b)
- Decision: Task 1.2: 7 Pydantic v2 schemas (gate, regime, structure, position, advisory, halt, strategy_signal) with `Decimal` money fields, UTC-only datetime (`UtcDatetime` in `aliases.py`), strict `extra="forbid"` + `validate_assignment=True`, validators for pass/block, `NONE` reason, `VETO` `risk_note`, halt state machine invariants (incl. `RECOVERING` still blocks), and `LONG`/`SHORT` `SL`/`entry`/`TP` geometry. 28 schema unit tests + 6 constant tests = 34 unit tests. `pydantic` 2.14.4 installed in `.venv` + pre-commit `mirrors-mypy` hook. `StrategySignal` is the strategy contract for Phase 6.
- Why: Lock down typed, fail-closed contracts across worker, backend, and frontend boundaries before DB or engine implementation.
- Alternatives rejected: Float money fields, naive datetimes, or stdlib-colliding `types.py` filename.
- Files affected: `shared/schemas/{__init__.py,aliases.py,gate.py,regime.py,structure.py,position.py,advisory.py,halt.py,strategy_signal.py,README.md,tests/test_market_snapshots.py,tests/test_runtime_state.py}`, `pyproject.toml`, `.pre-commit-config.yaml`
- config_version before/after: N/A (YAMLs deferred to Task 1.4)

### 2026-12-03 — Task 1.1 Canonical Reason Codes & Categories
- Decision: Task 1.1: 34 reason codes + 13 categories (incl. `RECONCILIATION` for `POSITION_MISMATCH`) in Python `StrEnum` + TS mirror; pytest paths extended to `shared/` and `scripts/` (plus `explicit_package_bases`/`namespace_packages` for `mypy --strict`); 6 unit tests passing.
- Why: Centralize canonical `UPPER_SNAKE_CASE` codes in `/shared/constants` per `RULES.md` Section 2 while satisfying `ruff` UP042 (`StrEnum`) and PEP 420 `mypy --strict`.
- Alternatives rejected: Inline string literals, `(str, Enum)` triggering `UP042`, or extra `__init__.py` outside the 5 approved Task 1.1 files.
- Files affected: `shared/constants/{__init__.py,reason_codes.py,reason_codes.ts,README.md,tests/test_reason_codes.py}`, `pyproject.toml`, `scripts/verify.sh`, `.github/workflows/ci.yml`
- config_version before/after: N/A (YAMLs deferred to Task 1.4)

### 2026-12-02 — Phase 0 Complete (Task 0.3 & Git Init)
- Decision: Phase 0 complete: git initialized, pre-commit hooks verified (`detect-secrets` Passed), CI workflow ready, `README.md` documents all 7 docs.
- Why: Lock in repository governance, secret hygiene, and verification gates before writing any Phase 1 code.
- Alternatives rejected: Proceeding to Phase 1 without local commit history or pre-commit enforcement.
- Files affected: `README.md`, `.git/*`, `docs/MEMORY.md` (and Phase 0 scaffold committed on `main`)
- config_version before/after: N/A (YAMLs deferred to Task 1.4)

### 2026-12-02 — Task 0.2 Pre-Commit Hooks & CI Skeleton
- Decision: Configured Python pre-commit hooks (`ruff`, `ruff-format`, `mypy`, `detect-secrets`), committed `.secrets.baseline`, added `[project.optional-dependencies].dev` and `[tool.setuptools.packages.find]` in `pyproject.toml`, created `.github/workflows/ci.yml` and `scripts/verify.sh`, and un-ignored `.secrets.baseline`.
- Why: Enforce automated formatting, strict typing, and secret scanning from Task 0.2 while keeping `eslint`/`prettier` deferred until `frontend/package.json` is created in Phase 12.
- Alternatives rejected: Maintaining a separate `requirements-dev.txt` or initializing `.git` prematurely.
- Files affected: `.pre-commit-config.yaml`, `.secrets.baseline`, `.gitignore`, `pyproject.toml`, `.github/workflows/ci.yml`, `scripts/verify.sh`, `README.md`
- config_version before/after: N/A (YAMLs deferred to Task 1.4)

### 2026-12-02 — Task 0.1 Repo Skeleton Created
- Decision: Created monorepo skeleton (`frontend/`, `backend/`, `worker/`, `shared/`, `config/`, `scripts/`, `db/`), `.gitignore`, `.env.example`, `README.md`, `pyproject.toml`, and `.pre-commit-config.yaml` with `.gitkeep` placeholders.
- Why: Establish clean layer boundaries and lint/secret-scan defaults before writing any application code.
- Alternatives rejected: Putting `package.json` at root or adding source/YAML files early.
- Files affected: `.gitignore`, `.env.example`, `README.md`, `pyproject.toml`, `.pre-commit-config.yaml`, 17 `.gitkeep` files
- config_version before/after: N/A (YAMLs deferred to Task 1.4)

### 2026-12-02 — Initial VIBEKIT bootstrapped
- Decision: Approved PRD, ARCHITECTURE, RULES, DESIGN, and TASKS before writing any code.
- Why: Enforce VIBEKIT safety, security, and single-task execution discipline.
- Alternatives rejected: Coding directly without contracts, risk limits, or design tokens.
- Files affected: `VIBEKIT/*`, `docs/PRD.md`, `docs/ARCHITECTURE.md`, `docs/RULES.md`, `docs/DESIGN.md`, `docs/TASKS.md`, `docs/MEMORY.md`
- config_version before/after: N/A (not yet created; next step is Task 0.1)

## 4. Known Limits & Assumptions
- Capital: ₹10,000 (v1)
- Instruments: ETH, PAXG (BTC disabled by `LOT_TOO_LARGE` unless risk budget allows at runtime)
- Broker: Delta Exchange India (trade-only keys, withdrawals disabled)
- LLM: OpenRouter primary + Ollama fallback, 20–30 calls/day cap
- Dry-run: 4 weeks minimum with all 6 promotion criteria
- Frontend lint/format (`eslint`, `prettier`) and pre-commit JS hooks are deferred to Phase 12 until `frontend/package.json` exists.
- Supabase project: Mumbai region, free tier.
- `config/macro_calendar.json` must be updated monthly (manual operational cadence TBD).
- Known limitation: `_stage_data` uses synthetic candle. Both paths pass in production because warmup fills buffer.
- `regime_snapshots` will grow ~180k rows/month; add retention policy in v2 if needed.
- BTC may pass eligibility if ATR-based SL% is small (~1.8%). PRD's 'BTC disabled' was based on 5% SL assumption. Per-cycle check is authoritative.
- `expected_hold_hours=24` for swing over-estimates funding cost by 1.5–3x (actual holds average 8–12h). Add empirical tracking post-dry-run to tune.
- `8.1b-ii`'s `adjusted_tp_pct` is placeholder (uses `DEFAULT_STARTUP_SL_PCT`). `8.2` recomputes funding authoritatively on real ATR `tp_pct`. Never trust `eligible_signal.adjusted_tp_pct` for final sizing.
- 13 tables now (12 + `peak_equity`). `trades` table contract: `realized_pnl` stores GROSS PnL (before fees), `fees` stores total fees. `portfolio_risk` computes net = `realized_pnl - fees`. Phase 10 MUST write GROSS into `realized_pnl` (never NET — would double-count fees).
- **CRITICAL INCIDENT (2026-12-07):** Discovered that Task 2.2b "applied migrations" state did not match the live `.env` Supabase DB — only `peak_equity` (`0003`) and `is_authenticated()` (`0000`) were present, while 12 tables and 12 RLS policies were missing (caught when Step 1 `INSERT INTO trades` failed with `relation "trades" does not exist`). Action taken: applied `0001_core_trading_tables.sql`, `0002_support_tables.sql`, and policy files `0000`–`0003`. Verified 13 tables (`rowsecurity=true`), 13 policies, `system_state` (`NORMAL`), and functional `authenticated` (`1` row with UUID `sub`) vs `anon` (`0` rows) RLS enforcement.
- **Lesson learned:** "Tests pass" ≠ "DB correct". Python unit tests are 100% mocked and never touch the real DB. Integration checks against Supabase MUST be re-verified with actual schema/query checks after any environment change.
- Risk stage does ~5–6 DB queries per cycle (270 queries/min at peak across 3 modes × 3 symbols). Fine for Supabase free tier. Monitor in Phase 15; Redis state caching deferred to v2 if needed.
- Duplicate `compute_portfolio_risk_state` between `_stage_risk` and `_stage_advisory` (~4 extra queries/cycle). Refactor in v2: `_stage_risk` returns `(approved, risk_state)` tuple passed to `_stage_advisory` (~20ms saved). NOT a bug — safe but redundant.
- Ollama install status: not installed on dev machine (`ollama_cli=MISSING`, `http://localhost:11434/api/tags` unreachable). Real Ollama integration NOT tested in 9.1c-i (`MockTransport` only). Verify before Phase 15 dry-run.
- Ollama is opt-in via `OLLAMA_HOST` env (`should_add_ollama` also requires `per_intent_timeout >= 45`). Tests running `_stage_advisory` must explicitly pin `OLLAMA_HOST=""` alongside `OPENROUTER_API_KEY=""`; Phase 15 dry-run must install Ollama, pull `llama3.2:3b`, and set `OLLAMA_HOST`.
- Quota counts individual LLM calls (`swing` 3-node graph = `3` calls, `intraday` 1-node graph = `1` call; daily limit `30`). Quota-exceeded and Redis-unavailable at quota-check are NOT LLM failures — they log `LLM_QUOTA_EXCEEDED` / `REDIS_UNAVAILABLE_quota` and fall back to template WITHOUT incrementing `KILL_LLM_TIMEOUT` counter.
- `ProductInfo` now requires `product_id: int` (`gt=0`). Both live and demo `/v2/products` return `null` for `min_trade_size` and `max_leverage`, handled via `LIVE_PRODUCT_FALLBACKS` (`BTCUSD`: `id=27` live / `84` demo, `max_leverage=200`; `ETHUSD`: `id=3136` live / `1699` demo, `max_leverage=200`; `PAXGUSD`: `id=123006` live / `169532` demo, `max_leverage=100`; `min_trade_size=1`). Phase 15 dry-run: verify live/demo `/v2/products` metadata + test IOC bracket execution with real demo API keys (fallback to `gtc` + stale cleanup in Task 10.3 if IOC causes unwanted immediate cancellations). Phase 10.2: fill detection via `GET /v2/orders/{id}` poll or WebSocket.
- **PHASE 15 PREREQUISITE — Bracket Atomicity Manual Check:** With real `DELTA_ENV=demo` credentials (not `PLACEHOLDER`), place ONE test bracket order (`size=min_trade_size` + SL/TP) and verify: (1) `POST /v2/orders` response includes attached bracket fields / `bracket_order`, (2) `GET /v2/orders/{id}` returns `bracket_stop_loss_price` & `bracket_take_profit_price`, and (3) `ui_config.show_bracket_orders: false` in `/v2/products` does NOT block API brackets (UI-only flag). If brackets fail or are ignored: STOP Phase 15 and redesign execution as entry + separate parent-linked SL/TP orders (3 calls). Cannot be automated in unit tests (needs real credentials).
- **PHASE 15 PREREQUISITE — `min_trade_size` Manual Check:** Place 1 small test order (`size=1`) on `BTCUSD`, `ETHUSD`, and `PAXGUSD` on `DELTA_ENV=demo`. If any symbol rejects on minimum lot size, capture exact error (`min_trade_size`) and run the 6-step fallback update below before Phase 15.
- **`LIVE_PRODUCT_FALLBACKS` Update Procedure (6 steps):** (1) Place `size=1` demo test orders on `BTCUSD`, `ETHUSD`, `PAXGUSD` under `DELTA_ENV=demo`; (2) Record exact exchange rejection message (`min_trade_size` / `leverage` / `lot_size`); (3) Query live/demo `GET /v2/products` to cross-check `id`, `tick_size`, `contract_value`, `initial_margin`, and `ui_config.leverage_slider_values`; (4) Update `LIVE_PRODUCT_FALLBACKS` in `worker/risk/startup_products.py`; (5) Update `worker/tests/test_products_startup.py` assertions and run `pre-commit` + `scripts/verify.sh`; (6) Re-run the demo smoke order to confirm `200 OK` and log verified specs in `docs/MEMORY.md`.
- **Manual demo verification for `/v2/fills` `start_time` unit & `/v2/positions?product_id=` filter pending (Phase 15 prereq):** Delta Exchange docs confirm `start_time` is in microseconds, and `fill_detector.py` implements microseconds -> milliseconds -> unfiltered fallback, but real demo credentials are not yet configured (`.env` holds `PLACEHOLDER`). Verify both endpoints with real `DELTA_ENV=demo` credentials during Phase 15 preflight.
- **Phase 15 preflight — `GET /v2/orders?states=open,pending` child SL/TP inspection:** Verify against real `DELTA_ENV=demo` credentials that spawned child SL/TP orders return `stop_order_type` = `"stop_loss_order"` / `"take_profit_order"` (update `verify_sl_tp_present` in `worker/execution/position_verifier.py` if the live response uses a different field name).
- **Phase 15 preflight (6 items tracked before dry-run):**
  1. Populate real `DELTA_ENV=demo` credentials in `.env` (currently `PLACEHOLDER`).
  2. Bracket atomicity manual test order (confirm `show_bracket_orders: false` is UI-only and `POST /v2/orders` spawns live SL/TP).
  3. `min_trade_size = 1` smoke orders on `BTCUSD`, `ETHUSD`, `PAXGUSD` (apply 6-step `LIVE_PRODUCT_FALLBACKS` path if rejected).
  4. Verify `GET /v2/orders?states=open,pending` + `GET /v2/fills` `start_time` response payloads.
  5. Verify `GET /v2/positions/margined` returns `liquidation_price` and `size` cleanly on live demo positions.
  6. Verify live Supabase `GET {SUPABASE_URL}/auth/v1/.well-known/jwks.json` reachability and sign-in ES256 token against `GET /api/v1/auth/session` during Phase 15 preflight (`SUPABASE_JWT_SECRET` no longer required).

## 5. Open Questions / Blockers
- Monthly operational cadence / reminder process for updating `config/macro_calendar.json` (TBD).
- TODO Phase 6 follow-up: unify `_stage_data` with real `CandleBuffer`.
- RESOLVED Phase 6.3: `HIGH_VOLATILITY` filtered in `evaluate_with_guards()`, returns `StrategySignal(NONE, REGIME_NO_TRADE)`.
- `polars 2.2.0` pinned by `pyvsmc 0.3.7`. Monitor for `pyvsmc` releases requiring newer `polars`.
- `USDT_INR_RATE=85` hardcoded in `risk_limits.py`. Update manually if rate moves beyond ±3%. v2: fetch from Delta `/wallet` or external FX API.
- Funding TP adjustment is direction-agnostic (`abs()`). Favorable funding (negative for long, positive for short) does NOT reduce TP in v1; direction-aware deferred to v2 (`FUNDING_COST_REJECTED` unused in v1).
- Tick rounding: SL rounds AWAY from entry (conservative). TP rounds nearest. Bracket geometry re-verified post-rounding.
- DD breaches block entries (`allowed=False`, `should_halt=False`). Kill-switch (8.3b) sets `should_halt=True` for system failures (`KILL_API_ERRORS`, `KILL_WS_DISCONNECT`, `KILL_LLM_TIMEOUT`, etc.). Do NOT conflate.
- On dirty reconciliation during `RECOVERING`, stay in `RECOVERING` (never transition `RECOVERING -> HALTED_*`); log `reconciliation_failed_staying_recovering`.
- `KILL_LLM_TIMEOUT = 2` consecutive failures (PRD-compliant, Decision 2: A includes `asyncio.TimeoutError`). Advisory is non-blocking — template fallback always works. Halt is intentional (surfaces LLM outage). If Phase 15 dry-run shows false halts from slow Ollama timeouts, relax to `3` consecutive in v2.
- 9.1b-ii had NO quota enforcement — resolved in 9.1c-ii (`Redis` quota + `KILL_LLM_TIMEOUT = 2` consecutive failures across OpenRouter+Ollama). OpenRouter free tier still has shared rate limits (429s expected during extended runs).
- `per_intent_timeout < 45s` budget guard skips `OllamaClient` before calling Ollama on constrained budgets (e.g., multi-intent `intraday` cycles) and falls back cleanly to `OpenRouterClient` or deterministic template.
- `fakeredis[lua]` added as dev dependency for quota testing without real Redis. Real Redis integration verified in Phase 15 dry-run.
- **Advisory PRD deviation:** v1 logs `advisory.decision` in `_stage_execution` but does not block execution. Reason: template fallback always emits `TRADE`, so blocking on `NO_TRADE` would invert safety during LLM outages. Reconsider gating in v2 after Phase 15 measures LLM predictive value.
- **Polling errors do NOT increment `KILL_API_ERRORS`:** `DeltaOrderClient._get_signed()` / reconciliation polling returns `None` and logs a warning on HTTP/timeout errors without calling `record_order_failure()`. Reconciliation is read-only monitoring; `KILL_API_ERRORS` strictly tracks order placement (`POST /v2/orders` / leverage sync) failures.
- **`verify_sl_tp_present` returns `bool | None`:** `None` (API error) is distinguished from `False` (API responded with missing SL or TP). Single `False` halts immediately (`POSITION_MISMATCH`), whereas `None` increments `sl_tp_verify:consecutive_api_errors` and halts only after `3` consecutive API errors (`90s`) to prevent false outage halts on transient network blips.
- **Emergency close safety order:** `POST /v2/orders` (`market_order`, `reduce_only=True`) executes FIRST -> `DELETE /v2/orders/all` residual cleanup AFTER. Never cancel SL/TP before the close succeeds; if the market close fails, resting SL stays active while `HALTED_AUTO(POSITION_MISMATCH)` engages. Delta's `reduce_only` matching-engine check prevents double-close/flip if SL fires concurrently.

## 6. Next Step
- Phase 11 Task 11.1b — REST endpoints (`/api/v1/*` telemetry, positions, PnL, kill-switch) + `python-multipart` if needed. Wait for 'go'.

## Rules
- Append to Section 3, never delete older ADR entries.
- Update Section 1 (Current State) at the end of every task.
- Update Section 2 checkboxes only during Phase 15.
- Move resolved items out of Section 5 once unblocked.
