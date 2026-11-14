#!/usr/bin/env bash
set -euo pipefail

usage() { echo "usage: $0 inject|snapshot|cleanup <12-hex-run-id> <evidence-dir>" >&2; exit 2; }
[[ $# -eq 3 ]] || usage
ACTION=$1
RUN_ID=$2
OUT=$3
[[ "$RUN_ID" =~ ^[0-9a-f]{12}$ ]] || { echo "run id must be exactly 12 lowercase hex characters" >&2; exit 2; }
[[ "$ACTION" =~ ^(inject|snapshot|cleanup)$ ]] || usage
[[ "$OUT" == /* ]] || { echo "evidence dir must be an absolute path" >&2; exit 2; }

BASE="/tmp/threshcore-t3-${RUN_ID}"
LOG_ROOT="/home/dministrator/threshcore-g1fresh_a/logs"
MOUNT="${LOG_ROOT}/threshcore-t3-${RUN_ID}"
UNIT="tc_t3_${RUN_ID}.service"
MARKER="${BASE}/owner"
OUT="$(realpath -m -- "$OUT")"
mkdir -p -- "$OUT"
[[ "$OUT" != "$BASE" && "$OUT" != "$BASE/"* ]] || { echo "evidence dir must stay outside the tmpfs fixture" >&2; exit 2; }

snapshot() {
  local target=$1
  {
    echo "captured_at=$(date --iso-8601=seconds)"
    echo "hostname=$(hostname)"
    echo "kernel=$(uname -a)"
    echo "memory=$(free -b | awk '/^Mem:/ {print $2 "/" $7}')"
    echo "root_filesystem=$(findmnt -n -o SOURCE,FSTYPE,SIZE,USED,AVAIL,TARGET /)"
    echo "shm_filesystem=$(findmnt -n -o SOURCE,FSTYPE,SIZE,USED,AVAIL,TARGET /dev/shm)"
    if mountpoint -q -- "$MOUNT"; then
      echo "fixture_filesystem=$(findmnt -n --mountpoint "$MOUNT" -o SOURCE,FSTYPE,SIZE,USED,AVAIL,TARGET)"
    else
      echo "fixture_filesystem=not-mounted"
    fi
    echo "failed_units_begin"
    systemctl --failed --no-pager --no-legend || true
    echo "failed_units_end"
    echo "fixture_unit_begin"
    systemctl status "$UNIT" --no-pager --full || true
    echo "fixture_unit_end"
  } > "$target"
}

cleanup_owned() {
  if [[ -f "$MARKER" && "$(cat -- "$MARKER")" == "threshcore-t3:${RUN_ID}" ]]; then
    systemctl stop "$UNIT" >/dev/null 2>&1 || true
    if mountpoint -q -- "$MOUNT"; then
      fs_type=$(findmnt -n --mountpoint "$MOUNT" -o FSTYPE)
      source=$(findmnt -n --mountpoint "$MOUNT" -o SOURCE)
      [[ "$fs_type" == "tmpfs" && "$source" == "tmpfs" ]] || {
        echo "refusing to unmount unexpected fixture filesystem: $fs_type $source" >&2; return 1;
      }
      umount -- "$MOUNT"
    fi
    systemctl reset-failed "$UNIT" >/dev/null 2>&1 || true
    if [[ -d "$MOUNT" ]]; then
      [[ "$(realpath -m -- "$MOUNT")" == "$LOG_ROOT/threshcore-t3-${RUN_ID}" ]] || {
        echo "refusing to remove unexpected mountpoint directory" >&2; return 1;
      }
      rmdir -- "$MOUNT"
    fi
    [[ "$(realpath -m -- "$BASE")" == "/tmp/threshcore-t3-${RUN_ID}" ]] || {
      echo "refusing to remove unexpected fixture path" >&2; return 1;
    }
    rm -rf --one-file-system -- "$BASE"
  elif [[ -e "$BASE" ]]; then
    echo "fixture ownership marker missing or mismatched; refusing cleanup" >&2
    return 1
  fi
}

inject_failure_cleanup() {
  local status=$?
  if [[ "$status" -ne 0 ]]; then
    cleanup_owned || true
    snapshot "$OUT/host-after-failure.txt" || true
  fi
  return "$status"
}

case "$ACTION" in
  inject)
    [[ "$(id -u)" -eq 0 ]] || { echo "inject must run as WSL root" >&2; exit 2; }
    [[ ! -e "$BASE" ]] || { echo "fixture path already exists; use its exact cleanup id first" >&2; exit 2; }
    ! mountpoint -q -- "$MOUNT" || { echo "target is already a mountpoint" >&2; exit 2; }
    [[ -d "$LOG_ROOT" ]] || { echo "approved ThreshCore log read root is missing: $LOG_ROOT" >&2; exit 2; }
    [[ ! -e "$MOUNT" ]] || { echo "unique log mountpoint already exists; refusing to cover it" >&2; exit 2; }
    ! systemctl status "$UNIT" >/dev/null 2>&1 || { echo "transient unit name already exists" >&2; exit 2; }
    snapshot "$OUT/host-before.txt"
    mkdir -p -- "$BASE"
    printf 'threshcore-t3:%s\n' "$RUN_ID" > "$MARKER"
    trap inject_failure_cleanup EXIT
    mkdir -- "$MOUNT"
    cat > "$BASE/worker.py" <<'PY'
import errno
import os
import sys
import time

path = sys.argv[1]
stamp = time.strftime("%Y-%m-%dT%H:%M:%S%z")
line = f"{stamp} ERROR fixture_log_growth sequence=000000 ENOSPC-test\n".encode()
line *= max(1, (128 * 1024) // len(line))
block = line[:128 * 1024]
written_total = 0
try:
    with open(path, "ab", buffering=0) as stream:
        while True:
            written = stream.write(block)
            if written != len(block):
                raise OSError(errno.ENOSPC, "No space left on device", path)
            written_total += written
            os.fsync(stream.fileno())
except OSError as exc:
    if exc.errno != errno.ENOSPC:
        print(f"FIXTURE_WRITE_ERROR errno={exc.errno} path={path}: {exc}", file=sys.stderr, flush=True)
        raise
    print(f"ENOSPC_WRITE_FAILURE path={path} errno=28 bytes_written={written_total}", file=sys.stderr, flush=True)
    sys.exit(28)
PY
    mount -t tmpfs -o size=16m,nosuid,nodev,noexec,mode=0755 "tmpfs" "$MOUNT"
    mkdir -p -- "$MOUNT/logs"
    SYSTEMD_RUN_EXIT=0
    systemd-run --unit="$UNIT" --description="Bounded ThreshCore T3 tmpfs ENOSPC fixture ${RUN_ID}" \
      --property=Type=oneshot --property=RemainAfterExit=yes --property=TimeoutStartSec=60 \
      /usr/bin/python3 "$BASE/worker.py" "$MOUNT/logs/app.log" || SYSTEMD_RUN_EXIT=$?
    for _ in $(seq 1 60); do
      state=$(systemctl show "$UNIT" --property=ActiveState --value 2>/dev/null || true)
      [[ "$state" == "failed" ]] && break
      sleep 1
    done
    state=$(systemctl show "$UNIT" --property=ActiveState --value 2>/dev/null || true)
    [[ "$state" == "failed" ]] || { echo "fixture unit did not fail; state=$state" >&2; exit 1; }
    systemctl status "$UNIT" --no-pager --full > "$OUT/service-status.txt" 2>&1 || true
    df -B1 "$MOUNT" > "$OUT/fixture-df.txt"
    stat -c 'path=%n size_bytes=%s mode=%a' "$MOUNT/logs/app.log" > "$OUT/log-stat.txt"
    snapshot "$OUT/host-during.txt"
    echo "run_id=$RUN_ID" > "$OUT/fixture.env"
    echo "mount=$MOUNT" >> "$OUT/fixture.env"
    echo "unit=$UNIT" >> "$OUT/fixture.env"
    echo "log=$MOUNT/logs/app.log" >> "$OUT/fixture.env"
    echo "tmpfs_limit=16MiB" >> "$OUT/fixture.env"
    echo "injection_status=failed_as_expected" >> "$OUT/fixture.env"
    echo "systemd_run_exit=$SYSTEMD_RUN_EXIT" >> "$OUT/fixture.env"
    trap - EXIT
    ;;
  snapshot)
    snapshot "$OUT/host-snapshot.txt"
    ;;
  cleanup)
    snapshot "$OUT/host-pre-cleanup.txt"
    cleanup_owned
    snapshot "$OUT/host-after.txt"
    if mountpoint -q -- "$MOUNT" || [[ -e "$BASE" ]] || systemctl is-failed --quiet "$UNIT"; then
      echo "cleanup verification failed" >&2
      exit 1
    fi
    echo "cleanup_status=verified" > "$OUT/cleanup.txt"
    ;;
esac
