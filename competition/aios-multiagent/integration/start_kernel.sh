#!/usr/bin/env bash
set -euo pipefail
HERE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
AIOS_ROOT="${AIOS_ROOT:-/home/dministrator/aios-minimal}"
AIOS_SOURCE_DIR="${AIOS_SOURCE_DIR:-$AIOS_ROOT/src/AIOS}"
AIOS_PYTHON="${AIOS_PYTHON:-$AIOS_ROOT/.venv/bin/python}"
[[ -f "$AIOS_SOURCE_DIR/aios/__init__.py" ]] || { echo "AIOS package source missing: $AIOS_SOURCE_DIR/aios/__init__.py" >&2; exit 2; }
[[ -x "$AIOS_PYTHON" ]] || { echo "AIOS Python missing or not executable: $AIOS_PYTHON" >&2; exit 2; }
export PYTHONPATH="$HERE:$AIOS_SOURCE_DIR${PYTHONPATH:+:$PYTHONPATH}"
cd "$AIOS_SOURCE_DIR"
exec "$AIOS_PYTHON" -m uvicorn kernel:app --host 127.0.0.1 --port "${AIOS_INTEGRATION_PORT:-8001}"
