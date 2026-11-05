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
from fastapi import HTTPException

HERE = Path(__file__).resolve().parent
CODE_SHA256 = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
RUNS = HERE / "runs"
RUNS.mkdir(exist_ok=True)
sys.path.insert(0, str(HERE.parent))
from adapter.client import AdapterConfig, ThreshCoreClient

GATEWAY = next(line.split()[2] for line in subprocess.check_output(
    ["ip", "route"], text=True).splitlines() if line.startswith("default "))
BASE = os.environ.get("THRESHCORE_INTEGRATION_BASE", "http://127.0.0.1:18088/award-log")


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
_lock = threading.Lock()


def event(**fields):
    with (RUNS / "tool-events.jsonl").open("a", encoding="utf-8") as stream:
        stream.write(json.dumps({"time": time.time(), **fields}, ensure_ascii=False) + "\n")


def client():
    global _client
    if _client is None:
        username = "aios_it_" + str(int(time.time()))
        password = secrets.token_urlsafe(24)
        user = {"username": username, "password": password,
                "email": username + "@integration.invalid"}
        registered = _session.post(BASE + "/admin/user/register", json=user, timeout=15)
        registered.raise_for_status()
        if registered.json().get("code") != 200:
            raise RuntimeError("isolated test account registration rejected")
        logged_in = _session.post(BASE + "/admin/user/login", json=user, timeout=15)
        logged_in.raise_for_status()
        if logged_in.json().get("code") != 200:
            raise RuntimeError("isolated test account login rejected")
        cookie = "; ".join(f"{k}={v}" for k, v in _session.cookies.items())
        _client = ThreshCoreClient(AdapterConfig(BASE, session_cookie=cookie))
        event(kind="test_account", username=username,
              user_id=registered.json().get("data"), credentials_persisted=False)
    return _client


class ThreshCoreReadOnly:
    def run(self, params):
        with _lock:
            action = params.get("action")
            allowed = {"catalog", "disk"}
            if BASE == "http://127.0.0.1:8088/award-log":
                allowed |= {"log", "service"}
            if set(params) != {"action"} or action not in allowed:
                event(kind="tool_denied", action=str(action)[:80])
                return json.dumps({"ok": False, "error": "READ_ONLY_ALLOWLIST_DENIED"})
            started = time.perf_counter()
            try:
                c = client()
                if action == "catalog":
                    result = [{k: item.get(k) for k in (
                        "name", "status", "operationPermissions", "platformSupport")}
                        for item in c.list_tools()]
                elif action == "disk":
                    result = c.invoke_read("DiskTool", {}, user_message="AIOS first read-only integration")
                elif action == "log":
                    result = c.invoke_read("LogAnalysisTool", {
                        "logPath": "/tmp/threshcore-g0/fixtures/logs/demo.log", "lines": 20})
                else:
                    result = c.invoke_read("SystemdTool", {"operation": "failed"}, operation="failed")
                elapsed = round((time.perf_counter() - started) * 1000)
                event(kind="tool_result", action=action, success=True, elapsed_ms=elapsed)
                return json.dumps({"ok": True, "action": action, "data": result}, ensure_ascii=False)
            except Exception as exc:
                # Adapter errors omit request headers and credentials.
                event(kind="tool_result", action=action, success=False,
                      error_type=type(exc).__name__, error=str(exc)[:800])
                return json.dumps({"ok": False, "error_type": type(exc).__name__,
                                   "error": str(exc)[:800]}, ensure_ascii=False)


from aios.config.config_manager import config
config.config["storage"]["root_dir"] = "/home/dministrator/aios-minimal/integration-storage-" + os.environ.get("AIOS_INTEGRATION_PORT", "8001")
from runtime import launch

app = launch.app
handler = logging.FileHandler(RUNS / "kernel.log", encoding="utf-8")
handler.setFormatter(logging.Formatter("%(asctime)s %(name)s %(levelname)s %(message)s"))
logging.getLogger().addHandler(handler)
launch.active_components["tool"].load_tool_instance = lambda name: (
    ThreshCoreReadOnly() if name == "threshcore/read_only" else
    (_ for _ in ()).throw(ValueError("Tool is not registered in this integration kernel")))

# Upstream's tool branch constructs ToolQuery(params=..., operation_type=...),
# inconsistent with installed Cerebrum ToolQuery(tool_calls=...). Keep the fix
# isolated here; LLMQuery is forwarded intact to preserve temperature/token caps.
app.router.routes[:] = [route for route in app.router.routes
                       if getattr(route, "path", None) != "/query"]


@app.get("/integration/status")
async def integration_status():
    return {"integration": "threshcore-readonly-v1", "kernel": "AIOS",
            "code_sha256": CODE_SHA256,
            "tools": ["threshcore/read_only"], "actions": ["catalog", "disk"] + (
                ["log", "service"] if BASE == "http://127.0.0.1:8088/award-log" else []),
            "backend": BASE, "write_enabled": False}


@app.post("/query")
async def query(request: launch.QueryRequest):
    if request.query_type not in {"llm", "tool"}:
        raise HTTPException(403, "Only LLM and allowlisted read-only tool syscalls enabled")
    if request.query_type == "tool":
        calls = request.query_data.tool_calls
        if len(calls) != 1 or calls[0].get("name") != "threshcore/read_only":
            raise HTTPException(403, "Tool is outside integration allowlist")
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
