#!/usr/bin/env bash
set -euo pipefail
[[ $# -eq 6 ]] || { echo "usage: $0 <token-file> <fixture-json> <output-dir> <kernel-url> <condition> <trial-index>" >&2; exit 2; }
TOKEN_FILE=$(realpath -- "$1")
FIXTURE=$(realpath -- "$2")
OUT=$(realpath -m -- "$3")
[[ "$TOKEN_FILE" == /mnt/* && -f "$TOKEN_FILE" && "$FIXTURE" == /mnt/* && "$OUT" == /mnt/* ]] || {
  echo "token, fixture and output must stay on the mounted evidence drive" >&2; exit 2;
}
AIOS_ROLE_REGISTRATION_TOKEN=$(cat -- "$TOKEN_FILE"); export AIOS_ROLE_REGISTRATION_TOKEN
export T5_OLLAMA_NUM_PARALLEL=4 T5_CONTEXT_LENGTH=4096
HERE=$(cd -- "$(dirname -- "$0")" && pwd)
exec /home/dministrator/aios-minimal/.venv/bin/python "$HERE/../tools/t5_runner.py" \
  --fixture "$FIXTURE" --kernel "$4" --condition "$5" --trial-index "$6" --output-dir "$OUT"
