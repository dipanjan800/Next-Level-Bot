#!/usr/bin/env bash
set -euo pipefail

ruff check .
ruff format --check .

# TODO: simplify to `mypy --strict backend worker shared scripts` once all 4 dirs have .py files
MYPY_DIRS=$(python -c "import pathlib; print(' '.join(d for d in ('backend', 'worker', 'shared', 'scripts') if any(pathlib.Path(d).rglob('*.py'))))")
if [ -n "$MYPY_DIRS" ]; then
  mypy --strict $MYPY_DIRS
else
  echo "No Python source files yet; skipping mypy."
fi

set +e
pytest
PYTEST_EXIT=$?
set -e
if [ "$PYTEST_EXIT" -ne 0 ] && [ "$PYTEST_EXIT" -ne 5 ]; then
  exit "$PYTEST_EXIT"
fi

if [ -f "shared/schemas/package.json" ]; then
  if command -v cmd.exe >/dev/null 2>&1; then
    cmd.exe //c "npm --prefix shared/schemas run check"
  else
    npm --prefix shared/schemas run check
  fi
fi

PYTHON_BIN=".venv/Scripts/python"
if [ ! -f "$PYTHON_BIN" ] && [ -f ".venv/bin/python" ]; then
  PYTHON_BIN=".venv/bin/python"
fi
"$PYTHON_BIN" scripts/gen_parity_fixtures.py --check

echo "Verification passed (pytest exit: $PYTEST_EXIT)."
