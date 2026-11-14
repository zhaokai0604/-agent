#!/usr/bin/env bash
set -euo pipefail
: "${AIOS_INTEGRATION_PORT:?set an isolated validation port}"
: "${AIOS_RUN_DIR:?set a new evidence directory; legacy integration/runs is forbidden}"
case "$AIOS_INTEGRATION_PORT" in 8004|8005|8006|8007) ;; *) echo "refusing non-validation port: $AIOS_INTEGRATION_PORT" >&2; exit 2 ;; esac
RUN_DIR=$(realpath -m -- "$AIOS_RUN_DIR")
LEGACY=$(realpath -m -- "$(dirname -- "$0")/runs")
[[ "$RUN_DIR" != "$LEGACY" && "$RUN_DIR" != "$LEGACY/"* ]] || {
  echo "refusing to write into legacy integration/runs" >&2; exit 2;
}
mkdir -p -- "$RUN_DIR"
cd -- "$(dirname -- "$0")"
exec bash start_kernel.sh
