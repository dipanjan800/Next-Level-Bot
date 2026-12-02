# Project Memory — Delta India Algorithmic Trading Bot

## 1. Current State
- Current Phase: Phase 0 — COMPLETE
- Active Task: Pending Phase 1, Task 1.1
- Last Completed Task: Task 0.3
- Last Updated (UTC): 2026-12-02T13:47Z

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

## 5. Open Questions / Blockers
- (none yet)

## 6. Next Step
- Task 1.1 — `shared/constants`: 34 reason codes as Python Enum + TS const. Wait for `'go'`.

## Rules
- Append to Section 3, never delete older ADR entries.
- Update Section 1 (Current State) at the end of every task.
- Update Section 2 checkboxes only during Phase 15.
- Move resolved items out of Section 5 once unblocked.
