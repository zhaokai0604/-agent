#!/usr/bin/env bash
set -Eeuo pipefail

MODE="${1:-run}"
if [[ "$MODE" != "run" && "$MODE" != "--preflight" && "$MODE" != "--help" ]]; then
  echo "usage: $0 [run|--preflight|--help]" >&2
  exit 2
fi
if [[ "$MODE" == "--help" ]]; then
  cat <<'HELP'
One-command, read-only AIOS + four-agent + Linux ThreshCore runtime reproduction.
Required external services: Ollama with qwen2.5:7b and an isolated Linux ThreshCore
backend already provisioned. The script can bootstrap pinned AIOS/Cerebrum sources
and Python dependencies when absent. It never invokes propose/approve/execute routes.
Set AIOS_OLLAMA_HOST_OVERRIDE, THRESHCORE_INTEGRATION_BASE, THRESHCORE_LOG_PATH,
and THRESHCORE_FIXTURE_ROOT when the defaults do not match this Linux host.
Use --preflight to check dependencies and HTTP endpoints without starting a Kernel
or invoking ThreshCore tools.
HELP
  exit 0
fi

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd -- "$SCRIPT_DIR/.." && pwd)"
INTEGRATION_DIR="$PROJECT_ROOT/integration"
LOCK_FILE="$INTEGRATION_DIR/runs/upstream-lock.json"
FREEZE_FILE="$INTEGRATION_DIR/requirements.freeze.txt"
AIOS_ROOT="${AIOS_ROOT:-$HOME/aios-minimal}"
AIOS_SOURCE_DIR="${AIOS_SOURCE_DIR:-$AIOS_ROOT/src/AIOS}"
CEREBRUM_SOURCE_DIR="${CEREBRUM_SOURCE_DIR:-$AIOS_ROOT/src/Cerebrum}"
AIOS_PYTHON="${AIOS_PYTHON:-$AIOS_ROOT/.venv/bin/python}"
KERNEL_PORT="${AIOS_INTEGRATION_PORT:-8007}"
KERNEL_URL="http://127.0.0.1:$KERNEL_PORT"
MODEL="${AIOS_MODEL:-qwen2.5:7b}"
OLLAMA_PORT="${OLLAMA_PORT:-11434}"
THRESHCORE_INTEGRATION_BASE="${THRESHCORE_INTEGRATION_BASE:-http://127.0.0.1:8091/award-log}"
THRESHCORE_LOG_PATH="${THRESHCORE_LOG_PATH:-/home/dministrator/threshcore-g1fresh_a/logs/backend.log}"
THRESHCORE_FIXTURE_ROOT="${THRESHCORE_FIXTURE_ROOT:-/home/dministrator/threshcore-g1fresh_a}"
DATE_TAG="$(date +%Y%m%d)"
RUN_TAG="$(date +%Y%m%d_%H%M%S)_$$"
EVIDENCE_ROOT="${AIOS_REPRO_EVIDENCE_ROOT:-$PROJECT_ROOT/validation_$DATE_TAG/T6_repro_$RUN_TAG}"
LEGACY_RUNS="$(realpath -m -- "$INTEGRATION_DIR/runs")"
KERNEL_RUN_DIR="$EVIDENCE_ROOT/kernel"
WORKFLOW_RUN_DIR="$EVIDENCE_ROOT/workflow"
KERNEL_PID=""
TEMP_REQUIREMENTS=""
BOOTSTRAP_NOTE=""

case "$KERNEL_PORT" in
  8004|8005|8006|8007) ;;
  *) echo "refusing non-validation port: $KERNEL_PORT" >&2; exit 2 ;;
esac
EVIDENCE_ROOT="$(realpath -m -- "$EVIDENCE_ROOT")"
case "$EVIDENCE_ROOT" in
  "$LEGACY_RUNS"|"$LEGACY_RUNS"/*) echo "refusing to write into legacy integration/runs" >&2; exit 2 ;;
esac
if [[ -e "$EVIDENCE_ROOT" ]]; then
  echo "evidence directory already exists; refusing overwrite: $EVIDENCE_ROOT" >&2
  exit 2
fi
mkdir -p -- "$EVIDENCE_ROOT" "$KERNEL_RUN_DIR" "$WORKFLOW_RUN_DIR"
exec > >(tee -a "$EVIDENCE_ROOT/repro.log") 2>&1

cleanup() {
  local rc=$?
  if [[ -n "$KERNEL_PID" ]]; then
    if kill -0 "$KERNEL_PID" 2>/dev/null; then
      if bash "$INTEGRATION_DIR/stop_kernel_validation.sh" "$KERNEL_PORT" "$KERNEL_RUN_DIR" \
          >>"$EVIDENCE_ROOT/kernel_stop.log" 2>&1; then
        wait "$KERNEL_PID" 2>/dev/null || true
      else
        echo "Kernel cleanup refused; inspect kernel_stop.log; no unrelated PID was killed" >&2
        rc=1
      fi
    fi
  fi
  if [[ -n "$TEMP_REQUIREMENTS" && -f "$TEMP_REQUIREMENTS" ]]; then
    rm -f -- "$TEMP_REQUIREMENTS"
  fi
  exit "$rc"
}
trap cleanup EXIT

die() {
  echo "ERROR: $*" >&2
  exit 1
}

for command_name in bash curl git ip realpath sed ss tee od tr seq; do
  command -v "$command_name" >/dev/null 2>&1 || die "required command missing: $command_name"
done
[[ -f "$LOCK_FILE" ]] || die "upstream lock not found: $LOCK_FILE"
[[ -f "$FREEZE_FILE" ]] || die "Python dependency freeze not found: $FREEZE_FILE"

read_lock_field() {
  python3 - "$LOCK_FILE" "$1" <<'PY'
import json, sys
lock = json.load(open(sys.argv[1], encoding="utf-8"))
print(lock[sys.argv[2]]["commit"])
PY
}
AIOS_COMMIT="$(read_lock_field AIOS)"
CEREBRUM_COMMIT="$(read_lock_field Cerebrum)"
AIOS_URL="https://github.com/agiresearch/AIOS.git"
CEREBRUM_URL="https://github.com/agiresearch/Cerebrum.git"

clone_pinned_if_missing() {
  local url="$1" dest="$2" commit="$3" required="$4"
  if [[ -f "$required" ]]; then
    return
  fi
  if [[ -e "$dest" ]]; then
    die "source path exists but is incomplete; refusing to replace it: $dest"
  fi
  mkdir -p -- "$(dirname -- "$dest")"
  GIT_TERMINAL_PROMPT=0 git clone --no-checkout "$url" "$dest"
  git -C "$dest" fetch --depth 1 origin "$commit"
  git -C "$dest" checkout --detach "$commit"
}

clone_pinned_if_missing "$AIOS_URL" "$AIOS_SOURCE_DIR" "$AIOS_COMMIT" "$AIOS_SOURCE_DIR/aios/__init__.py"
clone_pinned_if_missing "$CEREBRUM_URL" "$CEREBRUM_SOURCE_DIR" "$CEREBRUM_COMMIT" "$CEREBRUM_SOURCE_DIR/cerebrum/llm/apis.py"

verify_source_revision() {
  local label="$1" src="$2" expected="$3"
  if [[ -e "$src/.git" ]]; then
    local actual
    actual="$(git -C "$src" rev-parse HEAD)"
    [[ "$actual" == "$expected" ]] || die "$label source commit mismatch: expected $expected, found $actual"
    echo "$label source revision verified from Git: $actual"
  else
    echo "$label source has no Git metadata; pinned revision is recorded by upstream-lock.json: $expected"
  fi
}
verify_source_revision AIOS "$AIOS_SOURCE_DIR" "$AIOS_COMMIT"
verify_source_revision Cerebrum "$CEREBRUM_SOURCE_DIR" "$CEREBRUM_COMMIT"

install_python_environment() {
  if [[ ! -x "$AIOS_PYTHON" ]]; then
    command -v python3.10 >/dev/null 2>&1 || die "Python 3.10 is required to bootstrap AIOS"
    mkdir -p -- "$AIOS_ROOT"
    python3.10 -m venv "$AIOS_ROOT/.venv"
    AIOS_PYTHON="$AIOS_ROOT/.venv/bin/python"
  fi
  if ! "$AIOS_PYTHON" -c 'import fastapi, uvicorn, requests, cerebrum' >/dev/null 2>&1; then
    TEMP_REQUIREMENTS="$(mktemp)"
    sed '/^-e file:.*\/Cerebrum$/d' "$FREEZE_FILE" > "$TEMP_REQUIREMENTS"
    "$AIOS_PYTHON" -m pip install --upgrade pip
    "$AIOS_PYTHON" -m pip install --extra-index-url https://download.pytorch.org/whl/cpu -r "$TEMP_REQUIREMENTS"
    "$AIOS_PYTHON" -m pip install --no-deps -e "$CEREBRUM_SOURCE_DIR"
    "$AIOS_PYTHON" -c 'import fastapi, uvicorn, requests, cerebrum'
    BOOTSTRAP_NOTE="Python virtual environment/dependencies bootstrapped from requirements.freeze.txt"
  else
    BOOTSTRAP_NOTE="existing AIOS Python virtual environment passed imports"
  fi
}
install_python_environment

GATEWAY="$(ip route | awk '$1 == "default" {print $3; exit}')"
[[ -n "$GATEWAY" ]] || die "no default route; set AIOS_OLLAMA_HOST_OVERRIDE"
OLLAMA_ENDPOINT="${AIOS_OLLAMA_HOST_OVERRIDE:-http://$GATEWAY:$OLLAMA_PORT}"
MODEL_JSON="$(curl -fsS --max-time 12 "$OLLAMA_ENDPOINT/api/tags")" || die "Ollama tags endpoint unavailable: $OLLAMA_ENDPOINT"
python3 - "$MODEL_JSON" "$MODEL" <<'PY' || die "required model is not installed in Ollama"
import json, sys
names = {item.get("name") for item in json.loads(sys.argv[1]).get("models", [])}
if sys.argv[2] not in names:
    raise SystemExit(1)
PY
[[ -r "$THRESHCORE_LOG_PATH" ]] || die "ThreshCore Linux log is not readable: $THRESHCORE_LOG_PATH"
BACKEND_CODE="$(curl -sS --max-time 8 -o /dev/null -w '%{http_code}' "$THRESHCORE_INTEGRATION_BASE" || true)"
case "$BACKEND_CODE" in
  200|201|202|204|301|302|303|307|308) ;;
  *) die "ThreshCore endpoint is not reachable (HTTP $BACKEND_CODE): $THRESHCORE_INTEGRATION_BASE" ;;
esac
if ss -ltnH "sport = :$KERNEL_PORT" | grep -q .; then
  die "validation Kernel port $KERNEL_PORT is already occupied"
fi

python3 - "$EVIDENCE_ROOT/preflight.json" "$AIOS_COMMIT" "$CEREBRUM_COMMIT" \
  "$OLLAMA_ENDPOINT" "$MODEL" "$KERNEL_PORT" "$BACKEND_CODE" "$THRESHCORE_LOG_PATH" \
  "$THRESHCORE_FIXTURE_ROOT" "$BOOTSTRAP_NOTE" <<'PY'
import json, os, platform, sys
path, aios, cerebrum, ollama, model, port, backend_code, log_path, fixture_root, note = sys.argv[1:]
record = {
    "mode": "preflight",
    "python": platform.python_version(),
    "platform": platform.platform(),
    "aios_commit": aios,
    "cerebrum_commit": cerebrum,
    "model": model,
    "ollama_endpoint": ollama,
    "ollama_num_parallel": os.environ.get("OLLAMA_NUM_PARALLEL", "not exposed to this client process"),
    "context_length_reference": os.environ.get("AIOS_CONTEXT_LENGTH", "4096 (T5 measured environment; runtime setting depends on Ollama launch)"),
    "kernel_port": int(port),
    "threshcore_http_status": int(backend_code),
    "threshcore_log_readable": os.access(log_path, os.R_OK),
    "fixture_root": fixture_root,
    "expected_kernel_write_enabled": False,
    "role_acl_required": True,
    "bootstrap": note,
}
with open(path, "w", encoding="utf-8") as stream:
    json.dump(record, stream, ensure_ascii=False, indent=2)
    stream.write("\n")
print(json.dumps(record, ensure_ascii=False, indent=2))
PY

if [[ "$MODE" == "--preflight" ]]; then
  echo "Preflight passed. No Kernel was started and no ThreshCore tool was invoked."
  exit 0
fi

AIOS_ROLE_REGISTRATION_TOKEN="$(od -An -N32 -tx1 /dev/urandom | tr -d ' \n')"
export AIOS_ROLE_REGISTRATION_TOKEN
export AIOS_ROOT AIOS_SOURCE_DIR AIOS_PYTHON
export AIOS_INTEGRATION_PORT="$KERNEL_PORT"
export AIOS_RUN_DIR="$KERNEL_RUN_DIR"
export AIOS_OLLAMA_HOST_OVERRIDE="$OLLAMA_ENDPOINT"
export THRESHCORE_LINUX_MODE=1
export THRESHCORE_INTEGRATION_BASE THRESHCORE_LOG_PATH THRESHCORE_FIXTURE_ROOT

bash "$INTEGRATION_DIR/start_kernel_validation.sh" >"$EVIDENCE_ROOT/kernel_start.log" 2>&1 &
KERNEL_PID=$!

for _ in $(seq 1 60); do
  if ! kill -0 "$KERNEL_PID" 2>/dev/null; then
    cat "$EVIDENCE_ROOT/kernel_start.log" >&2
    die "AIOS Kernel exited during startup"
  fi
  if curl -fsS --max-time 2 "$KERNEL_URL/integration/status" -o "$EVIDENCE_ROOT/kernel_status.json" 2>/dev/null; then
    break
  fi
  sleep 1
done
[[ -s "$EVIDENCE_ROOT/kernel_status.json" ]] || die "AIOS Kernel did not become ready"
python3 - "$EVIDENCE_ROOT/kernel_status.json" "$OLLAMA_ENDPOINT" <<'PY' || die "Kernel did not report read-only role ACL mode"
import json, sys
s = json.load(open(sys.argv[1], encoding="utf-8"))
if s.get("write_enabled") is not False or s.get("role_acl_enabled") is not True:
    raise SystemExit(1)
if s.get("model_endpoint") != sys.argv[2]:
    raise SystemExit(1)
PY

set +e
"$AIOS_PYTHON" "$INTEGRATION_DIR/live_workflow.py" --kernel "$KERNEL_URL" --workers 4 \
  --output-dir "$WORKFLOW_RUN_DIR" >"$EVIDENCE_ROOT/workflow_console.log" 2>&1
WORKFLOW_EXIT=$?
set -e
cat "$EVIDENCE_ROOT/workflow_console.log"
(( WORKFLOW_EXIT == 0 )) || die "live_workflow.py exited $WORKFLOW_EXIT; run record and logs are retained"

shopt -s nullglob
RECORDS=("$WORKFLOW_RUN_DIR"/live-workflow-*.json)
[[ ${#RECORDS[@]} -eq 1 ]] || die "expected exactly one live workflow record, found ${#RECORDS[@]}"
python3 - "${RECORDS[0]}" <<'PY'
import json, sys
record = json.load(open(sys.argv[1], encoding="utf-8"))
if record.get("status") != "passed":
    raise SystemExit("workflow record is not passed")
if record.get("final", {}).get("write_authorized") is not False:
    raise SystemExit("final record does not explicitly deny write authorization")
if len(record.get("messages", [])) < 6:
    raise SystemExit("expected at least six peer messages")
print(json.dumps({
    "record": sys.argv[1],
    "status": record.get("status"),
    "workers": record.get("workers"),
    "messages": len(record.get("messages", [])),
    "write_authorized": record.get("final", {}).get("write_authorized"),
}, ensure_ascii=False, indent=2))
PY

echo "Minimum live workflow passed. Evidence: $EVIDENCE_ROOT"

