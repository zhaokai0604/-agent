#!/usr/bin/env bash
set -euo pipefail
[[ $# -eq 2 ]] || { echo "usage: $0 <8004|8005|8006|8007> <expected-run-dir>" >&2; exit 2; }
PORT=$1
EXPECTED=$(realpath -m -- "$2")
case "$PORT" in 8004|8005|8006|8007) ;; *) echo "refusing non-validation port: $PORT" >&2; exit 2 ;; esac
LINE=$(ss -ltnpH "sport = :${PORT}" | head -n 1 || true)
[[ -n "$LINE" ]] || { echo "validation port $PORT is already closed"; exit 0; }
PID=$(sed -n 's/.*pid=\([0-9][0-9]*\).*/\1/p' <<< "$LINE")
[[ "$PID" =~ ^[0-9]+$ && -r "/proc/$PID/cmdline" && -r "/proc/$PID/environ" ]] || {
  echo "cannot identify Kernel owner on port $PORT" >&2; exit 1;
}
CMD=$(tr '\0' ' ' < "/proc/$PID/cmdline")
ENV_RUN=$(tr '\0' '\n' < "/proc/$PID/environ" | grep -F -x "AIOS_RUN_DIR=$EXPECTED" || true)
[[ "$CMD" == *"uvicorn"* && "$CMD" == *"kernel:app"* && "$CMD" == *"--port $PORT"* && -n "$ENV_RUN" ]] || {
  echo "owner identity mismatch; refusing to stop PID $PID: $CMD" >&2; exit 1;
}
kill -TERM "$PID"
for _ in $(seq 1 50); do
  ss -ltnH "sport = :${PORT}" | grep -q . || { echo "stopped_validation_kernel_pid=$PID port=$PORT"; exit 0; }
  sleep 0.2
done
echo "Kernel PID $PID did not stop within 10 seconds" >&2
exit 1
