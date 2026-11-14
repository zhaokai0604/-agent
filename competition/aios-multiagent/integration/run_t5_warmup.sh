#!/usr/bin/env bash
set -euo pipefail
[[ $# -eq 3 ]] || { echo "usage: $0 <token-file> <kernel-url> <output-json>" >&2; exit 2; }
TOKEN_FILE=$(realpath -- "$1")
[[ "$TOKEN_FILE" == /mnt/* && -f "$TOKEN_FILE" ]] || { echo "token file must be on the evidence mount" >&2; exit 2; }
AIOS_ROLE_REGISTRATION_TOKEN=$(cat -- "$TOKEN_FILE"); export AIOS_ROLE_REGISTRATION_TOKEN
HERE=$(cd -- "$(dirname -- "$0")" && pwd)
exec /home/dministrator/aios-minimal/.venv/bin/python "$HERE/t5_warmup.py" --kernel "$2" --output "$3"
