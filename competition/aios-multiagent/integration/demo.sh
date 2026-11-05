#!/usr/bin/env bash
set -euo pipefail
HERE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PY=/home/dministrator/aios-minimal/.venv/bin/python
"$PY" "$HERE/probe.py"
"$PY" "$HERE/workflow.py"
