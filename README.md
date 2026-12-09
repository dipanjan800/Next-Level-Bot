# Next Level Bot

Safety-first, transparent algorithmic trading bot and dashboard for Delta Exchange India futures.

## Tech Stack
- **Frontend:** Next.js 15, React 19, TypeScript (strict), Tailwind CSS v4, shadcn/ui, TradingView Lightweight Charts (PWA-ready)
- **Backend & Worker:** Python 3.11+, FastAPI (REST + WS), Freqtrade + `freqtrade-delta-exchange`, `pyvsmc`, LangGraph, APScheduler
- **Data & LLM:** Supabase (PostgreSQL + Auth), Redis, OpenRouter (primary) + Ollama (fallback)

## Documentation & Rules
- [docs/PRD.md](docs/PRD.md) — product requirements
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — system design
- [docs/RULES.md](docs/RULES.md) — coding + security rules (34 reason codes)
- [docs/DESIGN.md](docs/DESIGN.md) — UI tokens + component specs
- [docs/TASKS.md](docs/TASKS.md) — 18-phase, 68-task build roadmap
- [docs/MEMORY.md](docs/MEMORY.md) — living project state + ADR log
- [VIBEKIT/VIBEKIT.md](VIBEKIT/VIBEKIT.md) — universal security + trading bot rules

## Local Setup
- Install dev tools (`pyproject.toml` `[project.optional-dependencies].dev`): `pip install -e ".[dev]"`
- Run local checks (`ruff` + `mypy` + `pytest`): `bash scripts/verify.sh`
- Copy `.env.example` to `.env` locally before running services (never commit `.env`).

## Running the Backend
- Set `SUPABASE_URL`, `SUPABASE_ANON_KEY`, `SUPABASE_SERVICE_KEY`, `SUPABASE_DB_URL`, and `APP_URL` in `.env`.
- Authentication verifies Supabase `ES256` JWTs via JWKS (`{SUPABASE_URL}/auth/v1/.well-known/jwks.json`); `SUPABASE_JWT_SECRET` is no longer required.
- Run backend tests (offline, mock JWKS, no DB required): `pytest backend/tests/`
- Run development server: `uvicorn backend.main:app --reload --port 8000`
- Run production server: `uvicorn backend.main:app --host 0.0.0.0 --port 8000`
