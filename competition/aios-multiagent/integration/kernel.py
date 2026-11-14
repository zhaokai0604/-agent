"""Local integration entry: AIOS syscalls -> allowlisted ThreshCore reads.

Run from WSL with the AIOS source on PYTHONPATH. No upstream source is edited.
The /query compatibility route preserves SDK LLM parameters and ToolQuery fields.
"""
import asyncio
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import secrets
import select
import socket
import socketserver
import subprocess
import sys
import threading
import time
import uuid

import requests
from cerebrum.tool.apis import ToolResponse
from fastapi import Header, HTTPException

HERE = Path(__file__).resolve().parent
CODE_SHA256 = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
RUNS = Path(os.environ.get("AIOS_RUN_DIR", str(HERE / "runs"))).expanduser().resolve()
RUNS.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(HERE.parent))
from adapter.client import AdapterConfig, AdapterError, ThreshCoreClient
from role_access import ROLE_ACTIONS, agent_role_from_id, role_action_allowed

GATEWAY = next(line.split()[2] for line in subprocess.check_output(
    ["ip", "route"], text=True).splitlines() if line.startswith("default "))
BASE = os.environ.get("THRESHCORE_INTEGRATION_BASE", "http://127.0.0.1:18088/award-log")
LINUX_MODE = os.environ.get("THRESHCORE_LINUX_MODE") == "1" or BASE == "http://127.0.0.1:8088/award-log"
LOG_PATH = os.environ.get("THRESHCORE_LOG_PATH", "/tmp/threshcore-g0/fixtures/logs/demo.log")
FIXTURES = Path(os.environ.get("THRESHCORE_FIXTURE_ROOT", "/tmp/threshcore-g0/fixtures"))
LINUX_ACTIONS = {"log", "service", "service_fixture", "policy", "log_anomaly", "log_healthy"}


class Relay(socketserver.BaseRequestHandler):
    def handle(self):
        with socket.create_connection((GATEWAY, 8088), timeout=10) as upstream:
            sockets = [self.request, upstream]
            while True:
                readable, _, _ = select.select(sockets, [], [], 60)
                if not readable:
                    return
                for source in readable:
                    chunk = source.recv(65536)
                    if not chunk:
                        return
                    (upstream if source is self.request else self.request).sendall(chunk)


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


if BASE == "http://127.0.0.1:18088/award-log":
    relay = Server(("127.0.0.1", 18088), Relay)
    threading.Thread(target=relay.serve_forever, daemon=True).start()
_session = requests.Session()
_session.headers.update({"X-Requested-With": "XMLHttpRequest"})
_client = None
_test_user = None
_last_login = 0.0
_auth_lock = threading.RLock()
_event_lock = threading.Lock()
_tool_count_lock = threading.Lock()
_tool_inflight = 0
_access_event_lock = threading.Lock()
_registered_agent_roles = {}
_role_registration_token = os.environ.get("AIOS_ROLE_REGISTRATION_TOKEN", "")


def access_event(**fields):
    with _access_event_lock:
        with (RUNS / "role-access-events.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps({"time": time.time(), **fields}, ensure_ascii=False) + "\n")


def event(**fields):
    with _event_lock:
        with (RUNS / "tool-events.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps({"time": time.time(), **fields}, ensure_ascii=False) + "\n")


def client():
    global _client, _test_user, _last_login
    # Only account/session mutation is serialized. Read-only backend requests run outside this lock.
    with _auth_lock:
        if _client is not None and time.monotonic() - _last_login > 15 * 60:
            _client = None
            _session.cookies.clear()
            event(kind="auth_refresh", reason="proactive local test-session renewal")
        if _client is None:
            if _test_user is None:
                username = "aios_it_" + secrets.token_hex(8)
                password = secrets.token_urlsafe(24)
                _test_user = {"username": username, "password": password,
                              "email": username + "@integration.invalid"}
                registered = _session.post(BASE + "/admin/user/register", json=_test_user, timeout=15)
                registered.raise_for_status()
                if registered.json().get("code") != 200:
                    _test_user = None
                    raise RuntimeError("isolated test account registration rejected")
                event(kind="test_account", username=username,
                      user_id=registered.json().get("data"), credentials_persisted=False)
            logged_in = _session.post(BASE + "/admin/user/login", json=_test_user, timeout=15)
            logged_in.raise_for_status()
            if logged_in.json().get("code") != 200 or not _session.cookies:
                raise RuntimeError("isolated test account login/session rejected")
            cookie = "; ".join(f"{k}={v}" for k, v in _session.cookies.items())
            _client = ThreshCoreClient(AdapterConfig(BASE, session_cookie=cookie))
            _last_login = time.monotonic()
        return _client


def refresh_client(stale):
    global _client
    with _auth_lock:
        if _client is stale:
            _client = None
            _session.cookies.clear()
            event(kind="auth_refresh", reason="backend rejected the expired read-only session")


def perform_read(c, action, allowed, params):
    if action == "catalog":
        return [{k: item.get(k) for k in ("name", "status", "operationPermissions", "platformSupport")}
                for item in c.list_tools()]
    if action == "disk":
        return c.invoke_read("DiskTool", {}, user_message="AIOS first read-only integration")
    if action in {"log", "log_anomaly", "log_healthy"}:
        path = LOG_PATH if action == "log" else str(FIXTURES/"logs"/(
            "anomaly.log" if action == "log_anomaly" else "healthy.log"))
        result = c.invoke_read("LogAnalysisTool", {
            "operation": "evidence", "logPath": path, "lines": 40}, operation="evidence")
        business = result.get("businessData", {})
        if business.get("diagnosisMode") != "EVIDENCE_ONLY" or business.get("modelInvocationAllowed") is not False:
            raise RuntimeError("Backend lacks the required evidence-only log contract")
        return result
    if action == "policy":
        descriptors = c.list_tools()
        acceptance = requests.get(BASE + "/api/platform/acceptance", timeout=10)
        acceptance.raise_for_status()
        platform = acceptance.json().get("data", {}).get("platform", {})
        if platform.get("osName") != "Linux":
            raise RuntimeError("Linux policy observation requires a Linux backend")
        return {"platform": platform, "integration_write_enabled": False,
            "integration_actions": sorted(allowed), "policy_scope": "integration allowlist and public tool contract; not administrator path policy",
            "tools": [{k: d.get(k) for k in ["name", "status", "operationPermissions", "platformSupport"]}
                      for d in descriptors if d["name"] in {"DiskTool", "LogAnalysisTool", "SystemdTool"}]}
    if action == "service_fixture":
        unit = params.get("unit", "")
        if not re.fullmatch(r"tc_t3_[0-9a-f]{12}\.service", unit):
            raise ValueError("service_fixture accepts only a T3-owned transient unit name")
        return c.invoke_read("SystemdTool", {"operation": "status", "serviceName": unit},
                             operation="status")
    return c.invoke_read("SystemdTool", {"operation": "failed"}, operation="failed")


class ThreshCoreReadOnly:
    def run(self, params):
        global _tool_inflight
        action = params.get("action")
        allowed = {"catalog", "disk"}
        if LINUX_MODE:
            allowed |= LINUX_ACTIONS
        expected_params = {"action", "unit"} if action == "service_fixture" else {"action"}
        if set(params) != expected_params or action not in allowed:
            event(kind="tool_denied", action=str(action)[:80])
            return json.dumps({"ok": False, "error": "READ_ONLY_ALLOWLIST_DENIED"})
        with _tool_count_lock:
            _tool_inflight += 1
            count = _tool_inflight
        event(kind="tool_enter", action=action, inflight=count)
        started = time.perf_counter()
        try:
            for attempt in range(2):
                used_client = client()
                try:
                    result = perform_read(used_client, action, allowed, params)
                    break
                except AdapterError as exc:
                    if attempt != 0 or "HTTP 401:" not in str(exc):
                        raise
                    refresh_client(used_client)
            elapsed = round((time.perf_counter() - started) * 1000)
            event(kind="tool_result", action=action, success=True, elapsed_ms=elapsed)
            return json.dumps({"ok": True, "action": action, "data": result,
                "provenance": {"backend": BASE, "kernel_sha256": CODE_SHA256,
                               "observed_at": time.time(), "source": "live ThreshCore HTTP response"}}, ensure_ascii=False)
        except Exception as exc:
            # Adapter errors omit request headers and credentials.
            event(kind="tool_result", action=action, success=False,
                  error_type=type(exc).__name__, error=str(exc)[:800])
            return json.dumps({"ok": False, "error_type": type(exc).__name__,
                               "error": str(exc)[:800]}, ensure_ascii=False)
        finally:
            with _tool_count_lock:
                _tool_inflight -= 1
                count = _tool_inflight
            event(kind="tool_leave", action=action, inflight=count)


from aios.config.config_manager import config
config.config["storage"]["root_dir"] = "/home/dministrator/aios-minimal/integration-storage-" + os.environ.get("AIOS_INTEGRATION_PORT", "8001")
MODEL_ENDPOINT = os.environ.get("AIOS_OLLAMA_HOST_OVERRIDE", "").strip()
if MODEL_ENDPOINT:
    # The matrix uses a separate Ollama server on the Windows WSL gateway, never the user's 11434 service.
    if MODEL_ENDPOINT not in {f"http://{GATEWAY}:11435", "http://127.0.0.1:11435"}:
        raise RuntimeError("Benchmark Ollama override must use the isolated local port 11435")
    for model in config.config["llms"]["models"]:
        if model.get("backend") == "ollama" and model.get("name") == "qwen2.5:7b":
            model["hostname"] = MODEL_ENDPOINT
else:
    MODEL_ENDPOINT = next(model.get("hostname") for model in config.config["llms"]["models"]
                          if model.get("backend") == "ollama" and model.get("name") == "qwen2.5:7b")
from runtime import launch

app = launch.app
handler = logging.FileHandler(RUNS / "kernel.log", encoding="utf-8")
handler.setFormatter(logging.Formatter("%(asctime)s %(name)s %(levelname)s %(message)s"))
logging.getLogger().addHandler(handler)
launch.active_components["tool"].load_tool_instance = lambda name: (
    ThreshCoreReadOnly() if name == "threshcore/read_only" else
    (_ for _ in ()).throw(ValueError("Tool is not registered in this integration kernel")))

# Upstream FIFO starts one tool queue worker and ToolManager holds one global
# conflict lock throughout tool.run(). This instance registers only a bounded
# read-only tool, so use four workers on the same AIOS tool queue and bypass
# that global lock for this single allowlisted tool. Upstream source is untouched.
def read_only_tool_request(syscall):
    calls = getattr(syscall.query, "tool_calls", None)
    if not isinstance(calls, list) or len(calls) != 1 or calls[0].get("name") != "threshcore/read_only":
        return ToolResponse(response_message="Integration tool allowlist denied", finished=False)
    result = ThreshCoreReadOnly().run(calls[0].get("parameters", {}))
    return ToolResponse(response_message=result, finished=True)


launch.active_components["tool"].address_request = read_only_tool_request
_scheduler = launch.active_components["scheduler"]
for _worker_index in range(1, 4):
    _worker_name = f"integration_read_tool_worker_{_worker_index}"
    _worker = threading.Thread(target=_scheduler.process_tool_requests, name=_worker_name, daemon=True)
    _scheduler.processing_threads[_worker_name] = _worker
    _worker.start()

# Upstream's tool branch constructs ToolQuery(params=..., operation_type=...),
# inconsistent with installed Cerebrum ToolQuery(tool_calls=...). Keep the fix
# isolated here; LLMQuery is forwarded intact to preserve temperature/token caps.
app.router.routes[:] = [route for route in app.router.routes
                       if getattr(route, "path", None) != "/query"]


@app.get("/integration/status")
async def integration_status():
    return {"integration": "threshcore-readonly-v2-evidence", "kernel": "AIOS",
            "code_sha256": CODE_SHA256,
            "tools": ["threshcore/read_only"], "actions": ["catalog", "disk"] + (
                sorted(LINUX_ACTIONS) if LINUX_MODE else []),
            "backend": BASE, "model_endpoint": MODEL_ENDPOINT, "tool_queue_workers": 4,
            "tool_dispatch": "local read-only workers over AIOS tool queue", "write_enabled": False,
            "role_acl_enabled": bool(_role_registration_token),
            "role_action_allowlist": {role: sorted(actions) for role, actions in ROLE_ACTIONS.items()}}


@app.post("/integration/agents/register")
async def register_agent(payload: dict, x_agent_role_token: str = Header(default="")):
    agent_id = payload.get("agent_id") if isinstance(payload, dict) else None
    role = payload.get("role") if isinstance(payload, dict) else None
    derived_role = agent_role_from_id(agent_id)
    authenticated = bool(_role_registration_token and secrets.compare_digest(
        str(x_agent_role_token), _role_registration_token))
    allowed = authenticated and derived_role == role
    access_event(kind="agent_registration", agent_id=str(agent_id)[:80], claimed_role=str(role)[:24],
                 derived_role=derived_role, allowed=allowed,
                 reason="registered" if allowed else "token_or_identity_mismatch")
    if not allowed:
        raise HTTPException(403, "Agent role registration denied")
    previous = _registered_agent_roles.get(agent_id)
    if previous is not None and previous != role:
        raise HTTPException(409, "Agent ID is already bound to another role")
    _registered_agent_roles[agent_id] = role
    return {"registered": True, "agent_id": agent_id, "role": role}


@app.post("/query")
async def query(request: launch.QueryRequest):
    if request.query_type not in {"llm", "tool"}:
        raise HTTPException(403, "Only LLM and allowlisted read-only tool syscalls enabled")
    agent_id = request.agent_name
    registered_role = _registered_agent_roles.get(agent_id)
    if registered_role is None:
        access_event(kind="syscall_denied", agent_id=str(agent_id)[:80], role=None,
                     action=None, allowed=False, reason="unregistered_agent")
        raise HTTPException(403, "Unregistered Agent identity")
    if request.query_type == "tool":
        calls = request.query_data.tool_calls
        if len(calls) != 1 or calls[0].get("name") != "threshcore/read_only":
            access_event(kind="syscall_denied", agent_id=agent_id, role=registered_role,
                         action=None, allowed=False, reason="tool_name_or_call_count_denied")
            raise HTTPException(403, "Tool is outside integration allowlist")
        parameters = calls[0].get("parameters", {})
        action = parameters.get("action") if isinstance(parameters, dict) else None
        allowed = role_action_allowed(registered_role, action)
        access_event(kind="tool_action", agent_id=agent_id, role=registered_role,
                     action=action, allowed=allowed,
                     reason="role_action_allowlist" if allowed else "role_action_denied")
        if not allowed:
            raise HTTPException(403, "Agent role is not authorized for this tool action")
    logging.info("INTEGRATION_SYSCALL agent=%s type=%s", request.agent_name, request.query_type)
    global _llm_inflight
    rid = str(uuid.uuid4())
    is_llm = request.query_type == "llm"
    if is_llm:
        _llm_inflight += 1
        inflight_event(rid, "enter", request.agent_name, _llm_inflight)
    try:
        return await asyncio.to_thread(launch.execute_request, request.agent_name, request.query_data)
    finally:
        if is_llm:
            _llm_inflight -= 1
            inflight_event(rid, "leave", request.agent_name, _llm_inflight)


_llm_inflight = 0


def inflight_event(rid, kind, agent, count):
    with (RUNS / "kernel-inflight.jsonl").open("a", encoding="utf-8") as stream:
        stream.write(json.dumps({"time": time.time(), "request_id": rid, "event": kind,
                                 "agent": agent, "kernel_inflight": count}) + "\n")
