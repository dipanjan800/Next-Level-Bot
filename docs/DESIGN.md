# Design System — Next Level Bot

This specification expands **`docs/PRD.md` Section 6** and aligns with **`docs/RULES.md` Section 10** (referenced here, never duplicated). It serves as the single source of truth for all UI tokens, component anatomy, motion, and responsive layout across v1 web and v2 APK-ready surfaces.

---

## 1. BRAND & VISUAL IDENTITY

- **Product Name:** **Next Level Bot** (used verbatim across header wordmark, page titles, PWA manifest, and alerts; no alternate names or abbreviations).
- **Tagline:** *"Trade with discipline, not impulse."*
- **Visual Voice:** Apple-clean, calm, disciplined, and confident. Generous whitespace isolates high-signal financial data without dashboard clutter. No neon glow effects, no decorative multi-stop gradients (only subtle tonal surface elevation), and zero emojis anywhere in the UI.
- **Logo:** Wordmark only in **Geist Display** (fallback **Inter Display**), medium/semibold weight, rendered in `#F5F5F7` on dark surfaces and `#0A0A0B` on light surfaces. No icon mark in v1.

---

## 2. COLOR SYSTEM

**Single Brand Accent Decision:** Selected **`#00E676` (Electric Green)** in dark mode (paired with WCAG-AA **`#008744`** in light mode) as the sole accent color for active positive cues, passing gates, long bias, and profit indicators (`#C6A664` is rejected to preserve unified profit/accent semantics).

### Token Matrix

| Token | Dark Mode | Light Mode | Usage |
| --- | --- | --- | --- |
| `bg-base` | `#0A0A0B` | `#FAFAFC` | Root viewport canvas background |
| `bg-elevated` | `#141416` | `#FFFFFF` | Primary cards, header bar, modals |
| `bg-subtle` | `#1C1C1F` | `#F5F5F7` | Nested wells, `NO_TRADE` card surface, table stripes |
| `border` | `#2A2A2E` | `#E2E2E7` | 1px structural card and divider borders |
| `text-primary` | `#F5F5F7` | `#0A0A0B` | Headings, primary labels, active figures |
| `text-secondary` | `#A1A1A6` | `#48484D` | Metadata labels, timestamps, axis text |
| `text-tertiary` | `#6E6E73` | `#6E6E73` | Disabled labels, muted captions |
| `accent` | `#00E676` | `#008744` | Single brand accent, `TRENDING`, `PASS` border, active controls |
| `semantic-profit` | `#00E676` | `#008744` | Positive PnL values and `LONG` side indicators only |
| `semantic-loss` | `#FF453A` | `#D70015` | Negative PnL, `SHORT` badge, kill-switch error, `CLOSE-ALL` |
| `semantic-warning` | `#FFD60A` | `#9A6700` | Cautious states (`HIGH_VOLATILITY`, `HALTED_*`, liquidation < 5%) |
| `semantic-neutral` | `#8E8E93` | `#6E6E73` | `NO_TRADE` accents, `RANGING`, `NONE`, calm inactive indicators |
| `semantic-recovering` | `#0A84FF` | `#0066CC` | `RECOVERING` kill-switch transition pill only |
| `bg-hover` | `#222226` | `#EFEFF4` | Interactive surface hover (`+4%` luminance step) |
| `shimmer-base` | `#1C1C1F` | `#EBEBF0` | Skeleton loading placeholder base tone |
| `shimmer-sweep` | `#2A2A2E` | `#F7F7FA` | Skeleton loading linear-gradient highlight sweep |
| `chart-ob-fill` | `rgba(0,230,118,0.15)` | `rgba(0,135,68,0.15)` | Order Block rectangle translucent overlay fill |
| `focus-ring` | `#00E676` | `#008744` | `2px` accessibility focus outline (`2px` offset) |
| `modal-scrim` | `rgba(10,10,11,0.72)` | `rgba(10,10,11,0.36)` | Modal backdrop overlay behind `12px` blur |

**Light Mode Contrast Parity:** Every light-mode foreground/background pair is tuned to preserve WCAG AA contrast (`>= 4.5:1` body text, `>= 3:1` borders and large metrics) without sacrificing the calm monochrome aesthetic.

**Critical `NO_TRADE` Color Rule:** `NO_TRADE` and `GATE_BLOCKED` surfaces use neutral grey tokens (`bg-subtle` + `semantic-neutral`) exclusively. Red (`semantic-loss`) is strictly forbidden on `NO_TRADE` states and is reserved solely for realized/unrealized losses, `SHORT` side tags, kill-switch triggers, `CLOSE-ALL` confirmation, and critical error banners.

---

## 3. TYPOGRAPHY

- **UI Font:** **Geist** (fallback **Inter Display**, system sans) at weights `400` (regular), `500` (medium), `600` (semibold), and `700` (bold). Weights `800+` are banned.
- **Numeric Font:** **JetBrains Mono** with OpenType `tabular-nums` enabled for **all** prices, INR PnL figures, contract quantities, percentages, indicator metrics, and IST/UTC timestamps.
- **Type Scale (`px`):** `12`, `14`, `16`, `20`, `24`, `32`, `40`, `56`.
- **Role Pairings:**
  - *Hero Equity / Primary KPI:* `32px` mobile / `40px` desktop, `JetBrains Mono` weight `600`, line height `1.2`, tracking `-0.01em`.
  - *Wordmark:* `20px` **Geist Display** weight `600`, line height `1.2`.
  - *Card & Section Headings:* `16px`–`20px` **Geist** weight `600`, line height `1.2`.
  - *Advisory Summary Copy:* `16px` **Geist** weight `400`, line height `1.5`.
  - *Body & Reasoning Copy:* `14px` minimum (`Geist` for prose, `JetBrains Mono` for `NO_TRADE` reason codes), line height `1.5`.
  - *Axis & Timestamp Micro-Labels:* `12px` `JetBrains Mono` weight `400`, never smaller than `12px` on mobile.
- **Line Height & Tracking:** `1.2` line height for headings, `1.5` for body copy. Letter-spacing `-0.01em` on headings `32px` and larger; normal tracking everywhere else.

---

## 4. SPACING & LAYOUT GRID

- **Base Unit:** `4px`.
- **Spacing Scale (`px`):** `4`, `8`, `12`, `16`, `24`, `32`, `48`, `64`, `96`, `128`.
- **Container & Gutters:** `1440px` maximum desktop container width; `375px` mobile design baseline. Outer/grid gutters are `24px` on desktop (`>= 1024px`) and `16px` on mobile (`375px`–`1023px`).
- **Breakpoints:** Mobile baseline `375px`, small tablet `640px`, desktop two-column `1024px`, primary desktop frame `1440px`.
- **Card Internal Rhythm:** Standard card padding `16px` on mobile and `24px` on desktop; inter-card gap `16px` mobile / `24px` desktop; vertical section rhythm `24px`–`32px`.
- **Border Radius (`px`):** `8px` for cards, `12px` for modals, `6px` for buttons and inputs, `999px` for status pills and badges. Sharp (`0px`) corners are disallowed except inside price chart canvases.

---

## 5. ELEVATION & SHADOWS

- **Dark Mode:** Flat elevation defined by crisp `1px` borders (`#2A2A2E`) and tonal stepping (`#0A0A0B` -> `#141416` -> `#1C1C1F`), never heavy drop shadows on cards. Only floating overlays (modals, dropdowns, toasts) use `0 8px 24px rgba(0, 0, 0, 0.4)`.
- **Light Mode:** Cards pair `1px` `#E2E2E7` borders with a whisper-light surface shadow `0 1px 2px rgba(0, 0, 0, 0.04)`; overlays retain `0 8px 24px rgba(0, 0, 0, 0.12)`.
- **Layering Hierarchy (Z-Index Tiers):** Base content (`0`) -> Sticky header & status banners (`10`) -> Alert toast stack (`20`) -> Modal backdrop blur (`30`) -> Modal dialog (`40`).

---

## 6. MOTION & INTERACTION

- **Spring Micro-Interactions:** Buttons, toggles, badges, and interactive cards animate over `150–250ms` using Framer Motion spring physics (`stiffness: 220`, `damping: 26`).
- **Page & Panel Transitions:** `200ms` opacity fade combined with a `4px` upward translation. Bouncy overshoots and multi-step staged delays are prohibited.
- **Loading States:** Use directional skeleton shimmers (`linear-gradient` sweep on a `1.4s` infinite linear loop, matching exact card geometry). Bare spinners alone are banned.
- **Interactive States:**
  - *Hover (Dark Mode):* Surface lightens by `4%`; scale transforms are disallowed on cards and reserved exclusively for buttons (`1.02` max scale over `150ms`).
  - *Active / Pressed:* Subtle `0.98` button press compression (`150ms`) with immediate haptic-clean visual feedback.
  - *Disabled:* `45%` opacity, muted `text-tertiary` color, cursor `not-allowed`, zero hover elevation.
- **Reduced Motion:** Under `prefers-reduced-motion: reduce`, all transition durations collapse to `0ms`, shimmer animations freeze to static tonal placeholders, and parallax or auto-panning chart animations are disabled.

---

## 7. COMPONENT SPECIFICATIONS

- **Header (Top Bar):**
  - Fixed `56px` height, full width inside `1440px` container, `1px` bottom border (`border`).
  - Left: "Next Level Bot" wordmark (zero navigation tabs; strict single-page architecture).
  - Right: theme toggle icon (`44px` hit target), WebSocket status dot (`8px` circle: green connected / amber reconnecting / red disconnected), operator avatar menu, and desktop kill-switch controls.
- **Gate Status Card:**
  - Full-width status hero showing `PASS` or `BLOCKED` badge, active `config_version`, and five indicators in a compact row (`ADX`, `Choppiness`, `ATR ratio`, `RVOL`, `BB Width` in `JetBrains Mono`).
  - `PASS` uses a `3px` `accent` left border; `FAIL` / `BLOCKED` uses a `1px` neutral grey border (`semantic-neutral`) with zero red.
  - Loading state renders a 5-cell horizontal skeleton shimmer matching indicator widths.
- **Regime Badge:**
  - `999px` pill displaying `TRENDING` (`accent`), `RANGING` (`semantic-neutral`), `HIGH_VOLATILITY` (`semantic-warning`), or `NO_TRADE_ZONE` (`bg-subtle` + `semantic-neutral`, never red).
- **Structure Signal Chip:**
  - Compact `999px` chip showing `LONG` (`accent`), `SHORT` (`semantic-loss`), or `NONE` (`semantic-neutral`) paired with a minimal geometric sweep + OB confluence glyph.
- **Price Chart:**
  - TradingView Lightweight Charts canvas (`420px` height desktop, `300px` height mobile).
  - Bull candles use `accent`; bear candles use `semantic-loss`.
  - Order Block (OB) zones render as `15%` opacity `accent` fills with a `1px` `accent` stroke.
  - Liquidity sweep markers render as small directional triangles above/below the sweep candle in muted amber (`semantic-warning`).
  - Right-aligned price axis; bottom time axis formatted in **IST** (`Asia/Kolkata`).
- **Position Card:**
  - Displays symbol (`ETH` / `PAXG` / `BTC`), side pill (`LONG` in `accent` / `SHORT` in `semantic-loss`), quantity (`mono`), entry price (`mono`), current mark price (`mono`), unrealized PnL in INR (`mono`, semantic profit/loss color), `SL`/`TP` levels (`mono`, `12px`), and liquidation distance (`%` highlighted in `semantic-warning` whenever `< 5%`).
- **PnL Summary Strip:**
  - Four equal horizontal cells on desktop (`2x2` grid on `375px` mobile): **Equity**, **Daily PnL**, **Weekly PnL**, and **Cumulative Drawdown**.
  - All figures in `JetBrains Mono` with `tabular-nums`; red (`semantic-loss`) applies strictly to negative values.
- **Advisory Card (Hero Card):**
  - *`TRADE` Decision:* `3px` `accent` left border, plain-language summary (`16px` UI font), confidence `%` in `JetBrains Mono`, and a collapsible Bull/Bear/Risk reasoning accordion with `prompt_version` and `config_version` footer.
  - *`NO_TRADE` Decision:* Calm `bg-subtle` neutral grey surface (`#1C1C1F` dark / `#F5F5F7` light), `1px` neutral border, calm circle icon (never a warning triangle), and monospaced reason text. Never red.
  - *`LLM_UNAVAILABLE` State:* Identical calm neutral styling to `NO_TRADE` with an inline secondary note: *"Advisory unavailable — using deterministic fallback."*
- **Kill-Switch Control:**
  - Two distinct, permanently visible controls (never combined into one action):
  - *`HALT` Button:* Amber outline (`semantic-warning`), `44px` height, triggers confirmation dialog before halting new entries only (leaves existing SL/TP untouched).
  - *`CLOSE-ALL` Button:* Red outline (`semantic-loss`), `44px` height, opens modal requiring exact typed confirmation `"CLOSE-ALL"` before submitting flatten orders.
  - *State Pill:* `NORMAL` (`accent` dot), `HALTED_AUTO` (`semantic-warning`), `HALTED_MANUAL` (`semantic-warning`), `RECOVERING` (`semantic-recovering` blue).
- **Alert Toast:**
  - Bottom-right floating stack (`320px` width desktop, full width minus `32px` gutters mobile).
  - Auto-dismisses after `6s`, except kill-switch halts which stay persistent until manually dismissed.
  - `3px` severity left border: info (`semantic-neutral`), warning (`semantic-warning`), error (`semantic-loss`).
- **Modal:**
  - `12px` radius, `12px` backdrop blur over `modal-scrim`, `480px` max width, `200ms` slide-up entrance.
  - Dismissible via close `X` button, `ESC` key, or backdrop click (locked during active submission).
  - *`HALT` Confirmation:* Summarizes pause behavior ("stops new entries; existing broker SL/TP remain open").
  - *`CLOSE-ALL` Confirmation:* Displays open position count and requires exact `"CLOSE-ALL"` text match to enable submit.
- **Recent Advisories List:**
  - Compact vertical feed showing timestamp (`IST` in `JetBrains Mono`), symbol + mode pill, `TRADE` / `NO_TRADE` chip (neutral grey for `NO_TRADE`), one-line summary, and `prompt_version` tag.
  - Clicking any row expands the full Bull/Bear/Risk note inline without leaving the single-page view.
  - Empty history displays a neutral single-row message (*"No advisories recorded yet."*).

---

## 8. MOBILE-FIRST LAYOUT (375px Baseline)

- **Single-Column Stacked Order (`375px` Viewport):**
  1. Header (`56px` bar)
  2. Halt / Close-All controls (always visible above the fold)
  3. Gate Status Card
  4. Regime Badge + Structure Signal Chip row
  5. Advisory Card (hero)
  6. Position Card
  7. PnL Summary Strip
  8. Price Chart (`300px` height)
  9. Recent Advisories list
- **Touch & Gesture Ergonomics:** Every interactive element meets `>= 44px` minimum touch target height and width with at least `8px` spacing between destructive actions (`HALT` and `CLOSE-ALL`). Hover-only affordances are banned.
- **Chart Mobile Legibility:** Price chart supports pinch-zoom and horizontal pan; below `640px`, hide OB zone text labels while keeping OB boxes and sweep markers crisp.
- **PWA / APK Readiness:** Honor `env(safe-area-inset-*)` padding on header and bottom scroll edges for v2 Android APK packaging.

---

## 9. DESKTOP LAYOUT (1440px)

- **Two-Column Grid (`1440x900` Above-the-Fold Target):**
  - *Left Column (`60%` width):* Price Chart (`420px`) stacked above the Advisory Card hero, followed by Recent Advisories below the fold.
  - *Right Column (`40%` width):* Gate Status Card, Regime + Structure row, Position Card, and PnL Summary Strip stacked cleanly so all six core signals sit above the fold at `1440x900`.
- **Header Controls:** Halt and Close-All controls sit in the top-right header cluster, permanently accessible with zero horizontal scroll across `1024px`–`1440px+` widths.

---

## 10. ACCESSIBILITY

- **Contrast:** Enforce WCAG AA minimum contrast (`4.5:1` for body text, `3:1` for large headings and UI borders/icons) in both dark and light themes.
- **Focus Management:** Visible `2px` `accent` focus ring with `2px` offset on every focusable control; `outline: none` without replacement is banned. Focus returns to the invoking trigger when any modal closes.
- **Keyboard Navigation:** Logical `Tab` order mirrors visual layout; `ESC` closes active modals/menus; `Enter` submits confirmed forms; arrow keys scrub chart/accordion controls where supported.
- **Screen Readers:** `aria-live="polite"` regions announce gate, regime, and advisory updates (`assertive` for kill-switch halts). Numeric values carry descriptive `aria-label` attributes with explicit units (e.g., *"Unrealized profit: minus 250 rupees"*).
- **Motion:** Global `prefers-reduced-motion` support overrides all Framer Motion springs and shimmers.

---

## 11. DARK MODE DEFAULT + LIGHT MODE

- **Default Theme:** Dark mode (`#0A0A0B`) loads by default on first visit without white flash before hydration.
- **Theme Toggle & Persistence:** Compact sun/moon icon toggle in the header (`44px` hit target) persists selection via a storage adapter under key `nlb-theme` (backed by `localStorage` in browser environments, APK-safe).
- **Full Parity:** Light mode uses semantic CSS variables exclusively (zero hardcoded hex overrides in components). Every card, badge, tooltip, and chart canvas must be visually verified in both dark and light modes before marking any UI task complete.

---

## 12. EMPTY STATES & EDGE CASES

- **No Open Position:** Calm neutral card displaying *"No open position. The bot is watching."* in `text-secondary` over `bg-subtle`.
- **No Advisory Yet:** Render structural skeleton shimmer matching the Advisory Card layout until the first cycle completes.
- **Connection Lost:** Persistent top slim banner in `semantic-warning` reading *"Reconnecting..."*—never block the UI with a modal.
- **Halted State:** Persistent top `semantic-warning` banner stating the `halt_reason`; the `HALT` button transitions to a `Resume` action styled in `accent`.
- **First-Run State:** Empty TradingView chart frame displaying centered calm copy: *"Awaiting first cycle."*
- **Instrument Disabled (`LOT_TOO_LARGE` / `PAXG_DISABLED_AT_STARTUP`):** Disabled instruments display a calm `semantic-neutral` badge explaining eligibility exclusion without triggering red error states.
- **Dry-Run Sandbox Indicator:** While `TRADING_MODE` is `dry_run`, a subtle `semantic-neutral` pill in the header shows `"DRY-RUN"` alongside promotion progress (`weeks / 4`) inside the status popover.
- **API / Fetch Error:** Card-level inline banner with manual retry trigger (never blank screens or raw stack traces).
