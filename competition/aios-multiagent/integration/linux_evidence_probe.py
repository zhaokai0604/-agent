"""Verify anomaly and healthy Linux log evidence passes through AIOS without backend model calls."""
import json
import os
from pathlib import Path
import time
from cerebrum.tool.apis import call_tool
from probe import checked

kernel = os.environ.get("THRESHCORE_PROBE_KERNEL", "http://127.0.0.1:8002")
here = Path(__file__).resolve().parent
results = []
for action, expected_min in [("log_anomaly", 1), ("log_healthy", 0)]:
    raw = json.loads(checked(call_tool("linux_log_boundary", [
        {"name": "threshcore/read_only", "parameters": {"action": action}}], base_url=kernel)))
    data = raw["data"]["businessData"]
    results.append({"action": action, "status": raw["data"]["status"], "success": raw["data"]["success"],
        "mode": data.get("diagnosisMode"), "model_invocation_allowed": data.get("modelInvocationAllowed"),
        "error_count": data.get("errorCount"), "source_evidence": data.get("sourceEvidence"),
        "sample": data.get("anomalySamples", [])[:1]})
    if (raw["data"]["success"] is not True or data.get("diagnosisMode") != "EVIDENCE_ONLY"
            or data.get("modelInvocationAllowed") is not False
            or (action == "log_anomaly" and data.get("errorCount", 0) < expected_min)
            or (action == "log_healthy" and data.get("errorCount") != 0)):
        raise SystemExit("Log evidence mode did not meet the expected read-only contract")
out = {"status": "passed", "kernel": kernel, "created_at": time.time(), "observations": results,
       "interpretation": "Both a known anomaly and a healthy sample were parsed; diagnosis text is explicitly deferred to AIOS.",
       "boundary": "Live outbound-call counter is recorded by linux_scenario.py; unit tests verify AiDiagnosisService is untouched."}
path = here/"runs/linux-evidence-boundary.json"
path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps({"status": out["status"], "observations": [(r["action"], r["error_count"], r["mode"]) for r in results]}))
