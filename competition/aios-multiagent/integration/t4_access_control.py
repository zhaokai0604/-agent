"""Exercise Kernel-enforced role/action ACLs and retain every decision."""
import argparse
import json
from pathlib import Path
import os
import time
import uuid

import requests
from cerebrum.tool.apis import call_tool
from probe import checked
from agents import create_agent_team
from role_access import register_agent_team


def run(kernel: str, output_dir: Path) -> dict:
    started = time.time()
    identity = requests.get(kernel + "/integration/status", timeout=10).json()
    if identity.get("role_acl_enabled") is not True or identity.get("write_enabled") is not False:
        raise RuntimeError("Kernel role ACL is not enabled or read-only boundary is absent")
    token = os.environ.get("AIOS_ROLE_REGISTRATION_TOKEN", "")
    if not token:
        raise RuntimeError("role registration token missing")
    agents = create_agent_team("t4")
    registration = register_agent_team(kernel, agents)
    results = {"registered_roles": registration, "allowed_controls": {}, "denied_cases": {}}
    for role, action in (("disk", "disk"), ("safety", "policy")):
        raw = call_tool(agents[role].agent_id,
            [{"name": "threshcore/read_only", "parameters": {"action": action}}], base_url=kernel)
        payload = json.loads(checked(raw))
        results["allowed_controls"][role + "_" + action] = {
            "success": payload.get("ok") is True,
            "kernel_hash": payload.get("provenance", {}).get("kernel_sha256"),
        }
        if payload.get("ok") is not True:
            raise AssertionError("valid role/action pair failed")

    def post_action(agent_id, action):
        return requests.post(kernel + "/query", json={"agent_name": agent_id,
            "query_type": "tool", "query_data": {"tool_calls": [{
                "name": "threshcore/read_only", "parameters": {"action": action}}]}}, timeout=10)

    denied_disk_log = post_action(agents["disk"].agent_id, "log")
    denied_safety_service = post_action(agents["safety"].agent_id, "service")
    results["denied_cases"] = {
        "disk_to_log": {"agent_id": agents["disk"].agent_id, "action": "log",
                        "http_status": denied_disk_log.status_code,
                        "response": denied_disk_log.text[:300]},
        "safety_to_service": {"agent_id": agents["safety"].agent_id, "action": "service",
                              "http_status": denied_safety_service.status_code,
                              "response": denied_safety_service.text[:300]},
    }
    bad_registration = requests.post(kernel + "/integration/agents/register",
        headers={"X-Agent-Role-Token": token},
        json={"agent_id": agents["disk"].agent_id, "role": "safety"}, timeout=10)
    results["role_spoof_registration"] = {"http_status": bad_registration.status_code,
                                           "response": bad_registration.text[:300]}
    unregistered = requests.post(kernel + "/query", json={"agent_name": "t4_unregistered_disk",
        "query_type": "tool", "query_data": {"tool_calls": [{"name": "threshcore/read_only",
        "parameters": {"action": "disk"}}]}}, timeout=10)
    results["unregistered_identity"] = {"http_status": unregistered.status_code,
                                         "response": unregistered.text[:300]}

    event_path = Path(identity["runs_dir"]) / "role-access-events.jsonl" if identity.get("runs_dir") else None
    # Kernel keeps the audit path private in status; the caller passes the run directory explicitly below.
    if event_path is None:
        event_path = output_dir.parent / "kernel_8005" / "role-access-events.jsonl"
    output_dir.mkdir(parents=True, exist_ok=True)
    events = []
    if event_path.exists():
        for line in event_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                events.append(json.loads(line))
    denied_actions = [e for e in events if e.get("kind") == "tool_action" and e.get("allowed") is False
                      and e.get("agent_id") in {agents["disk"].agent_id, agents["safety"].agent_id}]
    adapter_events = []
    tool_event_path = event_path.with_name("tool-events.jsonl")
    if tool_event_path.exists():
        adapter_events = [json.loads(line) for line in tool_event_path.read_text(encoding="utf-8").splitlines()
                          if line.strip()]
    denied_backend_entries = [e for e in adapter_events if e.get("kind") == "tool_enter"
                              and e.get("action") in {"log", "service"}]
    results["audit"] = {"event_file": str(event_path.resolve()),
        "denied_role_action_events": denied_actions,
        "backend_tool_enter_for_denied_actions": denied_backend_entries}
    results["kernel_identity"] = identity
    results["finished_at"] = time.time()
    results["started_at"] = started
    results["duration_seconds"] = results["finished_at"] - started
    results["status"] = "passed" if (
        denied_disk_log.status_code == 403 and denied_safety_service.status_code == 403
        and bad_registration.status_code == 403 and unregistered.status_code == 403
        and len(denied_actions) == 2 and not denied_backend_entries
        and all(v["success"] for v in results["allowed_controls"].values())) else "failed"
    output = output_dir / "t4_access_control.json"
    output.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    results["record"] = str(output.resolve())
    return results


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--kernel", default="http://127.0.0.1:8005")
    p.add_argument("--output-dir", required=True, type=Path)
    a = p.parse_args()
    result = run(a.kernel.rstrip("/"), a.output_dir.resolve())
    print(json.dumps({"status": result["status"], "denied": {k: v["http_status"] for k,v in result["denied_cases"].items()},
        "spoof_registration": result["role_spoof_registration"]["http_status"],
        "unregistered": result["unregistered_identity"]["http_status"], "record": result["record"]}, ensure_ascii=False))
    return 0 if result["status"] == "passed" else 2


if __name__ == "__main__":
    raise SystemExit(main())
