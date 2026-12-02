# Product Requirements Document (PRD) — Delta India Algorithmic Trading Bot

## 1. Overview & Problem Statement

**Project Type:** Single-user, browser-based algorithmic trading bot web application and live dashboard for **Delta Exchange India** futures (v1). The frontend is built to be APK-ready (mobile-first responsive layout, PWA manifest, and zero browser-only APIs in core trading or state logic) so it can be wrapped as an Android APK in v2 via Capacitor or Tauri Mobile.

**Core Problem:** Retail traders on Delta Exchange India consistently lose capital because conventional trading bots suffer from two fatal flaws:
1. They trade continuously without evaluating whether current market conditions are actually tradeable.
2. They operate as opaque black boxes that provide no plain-language rationale for entering, holding, or skipping a trade.

This product solves both problems by uniting a deterministic pre-trade gate, a market regime classifier, a liquidity-sweep and order-block market structure layer, deterministic risk enforcement, and an advisory LLM layer that explains in plain language why each trade should or should not happen. The core goal is a reliable, accurate, fully automated trading system that knows when to stay flat—and tells the trader why.

---

## 2. Target Users

- **Primary User (v1):** A single retail trader in India starting with **₹10,000** capital, trading **BTC, ETH, and PAXG** futures on **Delta Exchange India** across scalping, intraday, and swing timeframes, comfortable operating Python and Antigravity.
- **Secondary User (v2 — Future):** Small retail traders in India (₹10,000–₹1,00,000 capital) seeking a transparent, safety-first algorithmic trading product instead of an opaque black box.
- **Explicitly Non-Target Users:** Institutional trading desks, hedge or fund managers, and multi-exchange arbitrageurs. These segments are strictly out of scope.

---

## 3. Goals & Success Criteria

- **Safety-First Execution Discipline:** Zero orders ever bypass the deterministic pre-trade gate, deterministic risk limits, or the global `TRADING_HALTED` flag; the advisory LLM never places, modifies, or cancels orders directly.
- **Transparent "Do Nothing" Decisions:** Every skipped cycle logs and displays a calm, human-readable `NO_TRADE` explanation so the user always understands why the bot stayed out of the market.
- **Pre-Live Validation Discipline:** Every strategy configuration passes historical backtesting, walk-forward validation, Monte Carlo simulation, and a continuous **4-week dry-run** on Delta India demo before any live capital is risked.
- **Cost & Rate-Limit Efficiency:** Advisory LLM calls remain within **20–30 calls/day** (< ₹500/month), and broker requests stay strictly inside Delta India rate limits.
- **Product-Grade Experience:** The main dashboard presents gate status, regime, structure signal, active position, PnL, and the latest advisory above the fold on a 1440px desktop and in a clean stacked scroll at 375px mobile width.
- **Audit Readiness:** Every decision cycle, indicator snapshot, structure signal, advisory text, and order event is persisted to PostgreSQL so post-trade reviews are 100% reproducible.
- **Zero Scope Creep:** Only P0 features listed in Section 4 are implemented in v1; all non-P0 requests are deferred to v2.
- **v1 Success Target:** >= 3% net monthly return after fees across 3 consecutive months, Sharpe >= 1.0, win rate >= 50%. Zero `LOT_TOO_LARGE` trades; zero unprotected positions at broker; zero halt-loss on restart; 100% position reconciliation match over 30 days.

---

## 4. MVP Features (P0)

Every implemented feature in v1 is restricted to the P0 capabilities listed below:

1. **Deterministic Pre-Trade Gate**
   - Evaluates market tradeability at the start of every scheduled bot cycle before any structure analysis or LLM call executes.
   - Computes five deterministic indicators: **ADX**, **Choppiness Index**, **ATR**, **Relative Volume (RVOL)**, and **Bollinger Band Width (BB Width)**.
   - Blocks untradeable chop, abnormally low liquidity, or extreme volatility spikes with a structured reason tag.
   - Caches gate evaluations in Redis to avoid redundant API/compute load.

2. **Market Regime Classifier**
   - Classifies each tracked instrument (**BTC, ETH, PAXG** futures) across scalping, intraday, and swing timeframes into four mutually exclusive regimes: `TRENDING`, `RANGING`, `HIGH_VOLATILITY`, or `NO_TRADE_ZONE`.
   - Routes only eligible regimes into downstream structure analysis and surfaces the active regime badge on the dashboard.

3. **Liquidity Sweep + Order Block Confluence Layer**
   - Uses **`pyvsmc`** to detect institutional market structure events: liquidity sweeps and valid order block (OB) zones.
   - Generates deterministic confluence signals when structure aligns with the active regime.
   - Emits clean coordinate overlays (OB rectangles and sweep markers) for direct rendering on the frontend price chart.

4. **Deterministic Risk Engine & Kill Switch**
   - Checks the global `TRADING_HALTED` flag immediately before every order submission.
   - Enforces hard sizing limits: **Kelly fraction <= 0.5**, **risk per trade <= 2%** of account equity, and **total leverage <= 5x**.
   - Enforces portfolio-level limits: maximum cumulative drawdown <= 15% of starting equity (halts all new entries); maximum daily loss <= 2% of equity (bot stops for the day); maximum weekly loss <= 5% of equity. All loss and drawdown windows are calendar-based on IST (India Standard Time), not rolling. Daily reset at 00:00 IST. Weekly reset at Monday 00:00 IST.
   - Automatically trips the kill switch (`TRADING_HALTED = true`) on **3 consecutive API errors**, **WebSocket disconnect > 30s**, or **2 consecutive LLM timeouts**.
   - Exposes a manual halt/resume override in the dashboard; executes approved trades solely via **Freqtrade + `freqtrade-delta-exchange`**.

5. **Advisory LLM Layer (LangGraph)**
   - Runs a structured **LangGraph** graph (bull, bear, and risk review nodes) strictly **after** deterministic gate and `pyvsmc` structure checks qualify a setup.
   - Produces a plain-language explanation (`TRADE` advisory or `NO_TRADE` rationale) saved to PostgreSQL and pushed to the dashboard.
   - Strictly **advisory only**—has zero execution tools or broker credentials and can never place orders.
   - Uses **OpenRouter free tier** as primary provider and local **Ollama** as fallback, capped at **20–30 calls/day**.
   - If both OpenRouter and Ollama fail or time out twice consecutively, the bot MUST NOT place the trade. It falls back to a deterministic rule-based advisory template and logs an `'LLM_UNAVAILABLE'` event. Fail-closed, never fail-open.

6. **Backtest, Walk-Forward & Monte Carlo Module**
   - Runs historical backtests against Delta Exchange India futures OHLCV data for BTC, ETH, and PAXG.
   - Runs out-of-sample walk-forward validation to detect overfitting and regime fragility.
   - Runs Monte Carlo simulations to stress-test maximum drawdown, losing streaks, and tail risk prior to dry-run approval.

7. **Dry-Run (Sandbox) Mode against Delta India Demo**
   - Operates the full scheduled pipeline (gate, regime, `pyvsmc`, LangGraph advisory, risk sizing, and simulated order execution) against **Delta Exchange India demo/testnet**.
   - Persists every gate outcome, advisory note, simulated fill, PnL snapshot, and kill-switch event to PostgreSQL (`MEMORY` events and trade logs) to fulfill the **4-week dry-run** gate.
   - Dry-run promotion criteria (all required before any live capital): (a) >= 4 calendar weeks completed, (b) dry-run max drawdown <= 10%, (c) dry-run win rate >= 45%, (d) zero kill-switch triggers caused by bot bugs (market-triggered halts are acceptable), (e) 100% position reconciliation match, (f) explicit manual user sign-off in the dashboard. If any criterion fails, the 4-week dry-run period restarts from week 1.

8. **Premium Single-Page, Mobile-First Dashboard & Alerts**
   - Single-page **Next.js 15 / React 19** dashboard featuring TradingView Lightweight Charts (candles + OB zones + sweep markers), live FastAPI WebSocket telemetry, gate/regime status, active position, PnL, last advisory card, and kill-switch controls.
   - Protected by single-user **Supabase Auth** with light mode available as an optional toggle alongside default dark mode.
   - Ships with a **PWA manifest and service worker** so the same codebase stays ready for v2 Android APK packaging.
   - Delivers critical notifications (trade fills, kill-switch halts, daily summaries) via **email and Telegram** only.
   - Alert throttle: max 1 alert per trade event per 60s, max 20 alerts/day total.
   - Alert delivery cascade: try Telegram first, fall back to email after 30 seconds, fall back to in-dashboard banner (persisted in PostgreSQL) if both fail. Kill-switch halts are ALWAYS persisted to the dashboard regardless of external alert success. Never depend on external services for halt visibility.

9. **P0-9: Broker-Side Safety Nets & Persistent State**
   - Every entry is submitted as a Delta bracket order (entry + SL + TP) in a single API call; if bracket fails, abort entry.
   - Verify SL/TP presence at broker every cycle via `/positions` endpoint.
   - `TRADING_HALTED` state is persisted in PostgreSQL `system_state` table, read on startup before any cycle, and survives restarts/crashes.
   - Position reconciliation: local state vs Delta `/positions` must match every cycle; mismatch = immediate halt + alert.
   - Liquidation price monitoring: if current price within 5% of liquidation, warn and reduce position.

10. **P0-10: Instrument Eligibility & Correlation Guard**
    - Lot-size check: if `min_lot_notional * SL% > risk_budget`, SKIP trade and log `LOT_TOO_LARGE`. Never round up.
    - For ₹10,000 capital: BTC disabled by default (0.001 lot = ₹5,000–8,500 notional, exceeds 2% risk with 5% SL); ETH and PAXG only in v1.
    - Funding rate check: fetch current funding; if `abs(funding) > 0.05%` per 8h AND `expected_hold > 4h`, adjust TP upward by funding cost or skip. Log funding cost per trade.
    - Correlation guard: rolling 30-day correlation between BTC/ETH/PAXG; if `corr > 0.7`, simultaneous positions count as ONE aggregated exposure with combined risk <= 3%.
    - Single-strategy-per-symbol enforcement in v1: if a symbol already has an open position from one strategy mode (e.g., swing), the same symbol cannot open a new position from another mode (e.g., scalping). Modes run sequentially on the same symbol, not in parallel. Log `MODE_CONFLICT_BLOCKED` when this triggers.

11. **P0-11: Data & Event Quality Gate**
    - Stale data check: if last candle older than 2x timeframe, skip cycle.
    - Malformed OHLC or zero-volume candle: skip cycle, log data anomaly.
    - Macro event blackout: no new entries 30 min before/after CPI, FOMC, NFP (calendar via `forexfactory` package). Critical for PAXG.
    - Regime hysteresis: entry threshold ADX > 25, exit threshold ADX < 20; prevents whipsaw flip-flops.
    - Order idempotency: `client_order_id = hash(symbol + cycle_ts + side)`; prevent duplicate orders on retry.

---

## 5. Out of Scope (v1)

The following must **NOT** be built in v1, even if requested later:

- Multi-user accounts, signup flows, billing, or subscriptions
- Android APK packaging (v2 only — codebase must remain APK-ready)
- Copy trading, social features, or leaderboards
- Fund management or pooled capital
- Options trading (futures only in v1)
- Backtesting marketplace or strategy sharing
- Multi-exchange support (Delta India only)
- Mobile push notifications (email/Telegram alerts only in v1)
- AI that can place orders directly — the LLM is advisory only; execution is always behind deterministic risk controls
- Any feature not listed as P0 in this PRD

---

## 6. Design Direction — Premium / Awwwards-grade

1. Visual language: Apple-clean. Generous whitespace. Bold, confident typography (Geist or Inter Display). Numbers use tabular figures and JetBrains Mono.
2. Default dark mode with a refined palette (near-black #0A0A0B, soft off-white #F5F5F7, ONE accent color only — choose a single accent such as electric green #00E676 or muted gold #C6A664 for trading cues; do not mix multiple accents).
3. Micro-interactions: every button, toggle, and card has a 150–250ms spring transition. Loading states use skeleton shimmers, never spinners alone.
4. Charts: TradingView Lightweight Charts style. Candles and structure overlays (OB zones, sweep markers) must be legible on mobile too.
5. "NO_TRADE" advisory must be visually distinct — a calm, non-alarming card (soft grey, monospaced reason text), never red. Red is reserved only for actual losses or kill-switch.
6. Mobile-first: design at 375px width first, then scale up. Mandatory because APK is planned for v2.
7. Accessibility: WCAG AA contrast, full keyboard navigation, reduced-motion support.
8. One-page principle: the main dashboard must show — gate status, regime, structure signal, current position, PnL, and the last advisory — all above the fold on a 1440px desktop and in a stacked scroll on mobile.

---

## 7. Non-Functional Requirements

All design, implementation, and deployment work must strictly satisfy **`VIBEKIT/VIBEKIT.md`**, specifically:

- **Security Rules (`VIBEKIT/VIBEKIT.md` Section 3 & `VIBEKIT/checklists/security-audit.md`):**
  - Zero hardcoded secrets; secrets stored only in `.env` or environment secret managers, never in client bundles, with `.env` listed in `.gitignore`.
  - Full Git history scanned for leaked secrets prior to every release; unused files and dependencies removed before launch.
  - Authentication enforced on every route by default via Supabase Auth (with public routes explicitly listed and stronger auth/2FA on privileged/admin routes).
  - Parameterized SQL queries only; strict input validation, XSS sanitization/escaping, and CSRF protection on state-changing requests.
  - Rate limiting active on all public APIs, restrictive CORS policy, and mandatory security headers (CSP, `X-Content-Type-Options`, HSTS).
  - Debug mode OFF in production; stack traces and raw internal errors never exposed to clients; passwords hashed with `bcrypt`/`argon2` and RLS applied where relevant.
- **Trading Bot Rules (`VIBEKIT/VIBEKIT.md` Section 4 & `VIBEKIT/checklists/trading-bot-audit.md`):**
  - Delta Exchange India API key restricted to **trade-only** permissions with **withdrawals disabled**.
  - If Delta India 2FA is enabled, every authenticated API request includes a valid TOTP from a secret stored in `.env`; `freqtrade-delta-exchange` is configured with `totp_secret`; TOTP secrets are never logged.
  - Broker rate limits respected (**20,000 weighted quota / 5 min**; **500 matching-engine ops/sec per product**) via Redis rate-limit counters.
  - Global `TRADING_HALTED` flag verified immediately before every order submission.
  - Automated kill switch triggers on **3 consecutive API errors**, **WebSocket disconnect > 30s**, or **2 consecutive LLM timeouts**.
  - Deterministic position sizing caps enforced: `kelly_fraction <= 0.5`, risk per trade `<= 2%`, and total leverage `<= 5x`.
  - No live trading permitted without passing backtest, walk-forward validation, Monte Carlo stress test, and **4 weeks of dry-run** execution.
  - Backtest execution model: next-bar fill (not close), taker 0.05% + maker 0.02%, slippage 0.02–0.05%, limit fill probability 70%. All metrics (Sharpe, DD, win rate) reported net of fees.
  - Multi-timeframe conflict resolution: when 1h and 5m disagree, upper timeframe wins; lower-TF entry is cancelled.
  - Disaster recovery: FastAPI + bot worker must run independently of the Next.js dashboard; dashboard down does not stop trading.
  - LLM prompt versioning: every prompt carries `prompt_version` label; logged in advisory records; changes create new version.
- **Pre-Launch Gate (`VIBEKIT/VIBEKIT.md` Section 5):**
  - All pre-launch checklist items are blocking; zero production deployments or live-capital runs until every item passes.
- **APK-Readiness & Responsiveness:**
  - Core trading, state, and API clients must avoid browser-only APIs so v2 Capacitor/Tauri Mobile wrapping requires no core rewrite.
  - UI must render cleanly from 375px mobile width upward with PWA offline-shell support and non-blocking WebSocket updates.

---

## 8. Constraints & Assumptions

- **Approved Tech Stack:**
  - **Frontend:** Next.js 15 (App Router), React 19, TypeScript (strict mode), Tailwind CSS v4, shadcn/ui, Radix UI, Framer Motion, TradingView Lightweight Charts (or Recharts), Geist/Inter + JetBrains Mono, PWA manifest + service worker.
  - **Backend / Bot Engine:** Python 3.11+, FastAPI (REST + WebSocket), Freqtrade + `freqtrade-delta-exchange`, `pyvsmc`, LangGraph, APScheduler or Celery + Redis.
  - **Data & Infrastructure:** PostgreSQL + Auth (Supabase), Redis, Vercel (frontend), Railway or Render (FastAPI + Freqtrade worker).
  - **LLM Providers:** OpenRouter free tier (primary), local Ollama (fallback), hard-capped at 20–30 calls/day (< ₹500/month).
- **Capital & Asset Scope:**
  - Starting capital is **₹10,000** on **Delta Exchange India**.
  - Supported instruments in v1 are **BTC, ETH, and PAXG** futures only, across scalping, intraday, and swing timeframes.
  - Timeframes: scalping = 5m candles (60s cycle), intraday = 15m candles (3min cycle), swing = 1h candles (10min cycle).
  - Timeframes and lot sizes: BTC 0.001 (~₹5,000–8,500 notional), ETH 0.01 (~₹250). For ₹10,000: BTC disabled unless risk-budget check passes. At bot startup, fetch PAXG contract size from Delta `/products` endpoint; validate against risk budget using the same `LOT_TOO_LARGE` check as BTC and ETH; if PAXG fails the check, disable PAXG and log `PAXG_DISABLED_AT_STARTUP`.
  - Funding interval: 8 hours on all Delta perpetuals.
  - All strategy parameters (indicator thresholds, multipliers, lookbacks, regime boundaries) live in a single versioned `config/strategy.yaml` file per mode (scalping/intraday/swing). They are NOT hardcoded in Python, NOT in `.env`, NOT in DB during v1. Every parameter change increments `config_version` and is recorded in `docs/MEMORY.md`. Backtests and live must reference the same `config_version`.
- **Execution Discipline:**
  - Implement **ONE task at a time** from `docs/TASKS.md`, update `docs/MEMORY.md`, and wait for explicit user approval after every task.
  - Never add features outside this PRD or write application code before `docs/TASKS.md` is approved.
