#!/usr/bin/env bash
set -euo pipefail
HERE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
AIOS=/home/dministrator/aios-minimal
export PYTHONPATH="$HERE:$AIOS/src/AIOS${PYTHONPATH:+:$PYTHONPATH}"
cd "$AIOS/src/AIOS"
exec "$AIOS/.venv/bin/python" -m uvicorn kernel:app --host 127.0.0.1 --port "${AIOS_INTEGRATION_PORT:-8001}"
