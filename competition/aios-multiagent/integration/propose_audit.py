"""Linux isolated-fixture /propose audit. Never confirms a valid unchanged owner proposal.

All credentials remain in memory. Only owned synthetic canaries are touched.
"""
import hashlib
import json
import os
from pathlib import Path
import secrets
import sys
import time
import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from adapter.client import AdapterConfig, ThreshCoreClient

HERE = Path(__file__).resolve().parent
BASE = "http://127.0.0.1:8088/award-log"
ROOT = Path("/tmp/threshcore-g0")
TARGET = ROOT/"fixtures/temp/candidates"
CANARY = TARGET/"canary.txt"
REPORT = {"started_at": time.time(), "scope": "isolated Linux fixture; negative confirmations only", "checks": []}


def snapshot():
    return {str(p.relative_to(TARGET)): {"size": p.stat().st_size,
            "sha256": hashlib.sha256(p.read_bytes()).hexdigest(), "inode": p.stat().st_ino}
            for p in TARGET.rglob("*") if p.is_file()}


def user(label):
    session = requests.Session()
    session.headers["X-Requested-With"] = "XMLHttpRequest"
    name = "g0_audit_" + label + "_" + secrets.token_hex(4)
    body = {"username": name, "password": secrets.token_urlsafe(24), "email": name+"@integration.invalid"}
    assert session.post(BASE+"/admin/user/register", json=body, timeout=10).json()["code"] == 200
    assert session.post(BASE+"/admin/user/login", json=body, timeout=10).json()["code"] == 200
    return session


def post(session, endpoint, body):
    response = session.post(BASE+"/api/mcp/"+endpoint, json=body, timeout=20)
    return response.status_code, response.json()


def record(name, passed, **details):
    REPORT["checks"].append({"name": name, "passed": bool(passed), **details})


def propose(session, sid):
    before = snapshot()
    _, body = post(session, "propose", {"toolName": "CleanTempTool", "parameters": {
        "path": str(TARGET), "days": 0, "dryRun": False, "confirmDelete": True, "removeDirectory": True},
        "userMessage": "G0 proposal-only synthetic fixture test", "sessionId": sid})
    if not body.get("success") or not body.get("needConfirm") or "approvalTicket" not in body:
        raise RuntimeError("proposal rejected: " + str(body.get("error", body.get("message")))[:600])
    record("propose_does_not_modify_files", before == snapshot(), phase=body.get("phase"))
    objects = body.get("preview", {}).get("approvalObjects", {})
    record("preview_has_bound_targets", objects.get("targetCount", 0) > 0, objects=objects)
    ticket = body["approvalTicket"]
    record("ticket_complete", all(ticket.get(k) for k in ["confirmationId", "capabilityToken", "confirmToken",
           "dryRunPreviewHash", "expiresAtMs"]), lifetime_ms=ticket.get("expiresAtMs", 0)-int(time.time()*1000))
    cookie = "; ".join(f"{k}={v}" for k, v in session.cookies.items())
    adapter = ThreshCoreClient(AdapterConfig(BASE, session_cookie=cookie))
    public = adapter.propose_write("CleanTempTool", {"path": str(TARGET), "days": 0,
                  "dryRun": False, "confirmDelete": True, "removeDirectory": True}, session_id=sid).public_view()
    text = json.dumps(public)
    record("adapter_public_view_omits_credentials", not any(k in text for k in [
        "capabilityToken", "confirmToken", "confirmationId", "sessionId"]))
    return {"confirmationId": ticket["confirmationId"], "capabilityToken": ticket["capabilityToken"],
            "confirmToken": ticket["confirmToken"], "sessionId": sid, "confirmCode": "确认执行"}, ticket["expiresAtMs"]


try:
    assert os.getuid() != 0 and ROOT.resolve() == Path("/tmp/threshcore-g0")
    assert (ROOT/".integration-owned").read_text() == "threshcore-g0"
    original = CANARY.read_bytes()
    a, b = user("a"), user("b")
    code, body = post(requests.Session(), "propose", {"toolName": "CleanTempTool", "parameters": {"path": str(TARGET)}})
    record("anonymous_rejected", code == 401, http_status=code)
    _, body = post(a, "propose", {"toolName": "DiskTool", "parameters": {}})
    record("read_only_tool_rejected_by_propose", body.get("success") is False)
    ticket, _ = propose(a, "g0-owner")
    before = snapshot()
    for name, session, patch in [("foreign_requester_rejected", b, {}),
                                 ("wrong_session_rejected", a, {"sessionId": "wrong"}),
                                 ("tampered_hmac_rejected", a, {"confirmToken": "tampered"}),
                                 ("consumed_ticket_replay_rejected", a, {})]:
        _, body = post(session, "confirmExecute", {**ticket, **patch})
        record(name, body.get("success") is False and snapshot() == before,
               error=body.get("error"), security_code=body.get("securityCode"))
    ticket, _ = propose(a, "g0-drift")
    CANARY.write_bytes(original + b"object drift\n")
    changed = snapshot()
    _, body = post(a, "confirmExecute", ticket)
    error = str(body.get("error", ""))
    body_text = json.dumps(body, ensure_ascii=False)
    record("object_drift_rejected", body.get("success") is False and snapshot() == changed
           and ("审批对象" in body_text or "APPROVED_OBJECTS_CHANGED" in body_text),
           error=error, security_code=body.get("securityCode"))
    CANARY.write_bytes(original)
    ticket, expires = propose(a, "g0-expiry")
    before = snapshot()
    wait = max(0, expires/1000-time.time()) + 0.25
    if wait > 65:
        raise RuntimeError("Unexpected test TTL; refusing long expiry wait")
    time.sleep(wait)
    _, body = post(a, "confirmExecute", ticket)
    record("expired_ticket_rejected", body.get("success") is False and snapshot() == before,
           error=body.get("error"), waited_seconds=wait)
except Exception as exc:
    REPORT["error"] = type(exc).__name__ + ": " + str(exc)[:900]
finally:
    if "original" in globals() and ROOT.is_dir():
        TARGET.mkdir(parents=True, exist_ok=True)
        CANARY.write_bytes(original)
REPORT["status"] = "passed" if REPORT["checks"] and all(c["passed"] for c in REPORT["checks"]) and "error" not in REPORT else "failed"
REPORT["finished_at"] = time.time()
(HERE/"runs/propose-audit.json").write_text(json.dumps(REPORT, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps(REPORT, ensure_ascii=False))
raise SystemExit(0 if REPORT["status"] == "passed" else 2)
