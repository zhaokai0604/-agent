import json
from pathlib import Path
import platform
import time
import requests
import os
from cerebrum.tool.apis import call_tool
from probe import checked

here = Path(__file__).resolve().parent
base = os.environ.get("THRESHCORE_PROBE_BASE", "http://127.0.0.1:8088/award-log")
kernel = os.environ.get("THRESHCORE_PROBE_KERNEL", "http://127.0.0.1:8002")
out_path = Path(os.environ.get("THRESHCORE_PROBE_OUTPUT", str(here/"runs/linux-integration.json")))
out = {"started_at": time.time(), "client_os": platform.platform(), "backend": base,
       "kernel": kernel, "checks": []}
try:
    acceptance = requests.get(base+"/api/platform/acceptance", timeout=10).json()
    out["acceptance"] = acceptance
    assert acceptance["data"]["platform"]["osName"] == "Linux"
    for action in ["catalog", "disk", "log", "service"]:
        raw = call_tool("linux_probe", [{"name": "threshcore/read_only", "parameters": {"action": action}}],
                        base_url=kernel)
        result = json.loads(checked(raw))
        out["checks"].append({"action": action, "success": result.get("ok") is True, "result": result})
    catalog = out["checks"][0]["result"]["data"]
    out["platform_support"] = {item["name"]: item["platformSupport"] for item in catalog
                               if item["name"] in {"DiskTool", "LogAnalysisTool", "LogOpsTool", "ServiceOpsTool", "SystemdTool"}}
    out["status"] = "passed" if all(c["success"] for c in out["checks"]) else "failed"
except Exception as exc:
    out["status"] = "failed"
    out["error"] = type(exc).__name__ + ": " + str(exc)[:800]
out["finished_at"] = time.time()
out_path.parent.mkdir(parents=True, exist_ok=True)
out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps({"status": out["status"], "checks": [(c["action"], c["success"]) for c in out["checks"]],
                  "error": out.get("error")}, ensure_ascii=False))
raise SystemExit(0 if out["status"] == "passed" else 2)
