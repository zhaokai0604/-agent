import json
from pathlib import Path
import platform
import time
import requests
from cerebrum.tool.apis import call_tool
from probe import checked

here = Path(__file__).resolve().parent
out = {"started_at": time.time(), "client_os": platform.platform(), "checks": []}
try:
    acceptance = requests.get("http://127.0.0.1:8088/award-log/api/platform/acceptance", timeout=10).json()
    out["acceptance"] = acceptance
    assert acceptance["data"]["platform"]["osName"] == "Linux"
    for action in ["catalog", "disk", "log", "service"]:
        raw = call_tool("linux_probe", [{"name": "threshcore/read_only", "parameters": {"action": action}}],
                        base_url="http://127.0.0.1:8002")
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
(here/"runs/linux-integration.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps({"status": out["status"], "checks": [(c["action"], c["success"]) for c in out["checks"]],
                  "error": out.get("error")}, ensure_ascii=False))
raise SystemExit(0 if out["status"] == "passed" else 2)
