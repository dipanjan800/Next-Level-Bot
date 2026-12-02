#!/usr/bin/env bash
set -euo pipefail

ruff check .
ruff format --check .

# TODO: remove empty-dir guard once Phase 1 Python files exist
if python -c "import pathlib, sys; sys.exit(0 if any(p for d in ('backend', 'worker', 'shared', 'scripts') for p in pathlib.Path(d).rglob('*.py')) else 1)"; then
  mypy --strict backend worker shared scripts
else
  echo "No Python source files yet; skipping mypy until Phase 1."
fi

set +e
pytest backend worker
PYTEST_EXIT=$?
set -e
if [ "$PYTEST_EXIT" -ne 0 ] && [ "$PYTEST_EXIT" -ne 5 ]; then
  exit "$PYTEST_EXIT"
fi

echo "Verification passed (pytest exit: $PYTEST_EXIT)."
