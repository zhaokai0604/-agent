#!/usr/bin/env bash
set -euo pipefail
[[ $# -eq 3 ]] || { echo "usage: $0 <token-file> <output-dir> <kernel-url>" >&2; exit 2; }
TOKEN_FILE=$(realpath -- "$1")
OUT=$(realpath -m -- "$2")
KERNEL=$3
[[ "$TOKEN_FILE" == /mnt/* && -f "$TOKEN_FILE" ]] || { echo "role token must be in a local mounted evidence file" >&2; exit 2; }
[[ "$OUT" == /mnt/* ]] || { echo "output must be outside WSL root and use the evidence mount" >&2; exit 2; }
AIOS_ROLE_REGISTRATION_TOKEN=$(cat -- "$TOKEN_FILE")
export AIOS_ROLE_REGISTRATION_TOKEN
HERE=$(cd -- "$(dirname -- "$0")" && pwd)
exec /home/dministrator/aios-minimal/.venv/bin/python "$HERE/t4_access_control.py" --kernel "$KERNEL" --output-dir "$OUT"
