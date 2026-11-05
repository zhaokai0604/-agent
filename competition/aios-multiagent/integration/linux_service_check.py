"""Record read-only service gate results without bypassing confirmation."""
import json
from pathlib import Path
import secrets
import requests
base = "http://127.0.0.1:8088/award-log"
s = requests.Session()
s.headers["X-Requested-With"] = "XMLHttpRequest"
name = "service_probe_" + secrets.token_hex(5)
body = {"username": name, "password": secrets.token_urlsafe(24), "email": name+"@integration.invalid"}
assert s.post(base+"/admin/user/register", json=body).json()["code"] == 200
assert s.post(base+"/admin/user/login", json=body).json()["code"] == 200
results = []
for tool in ["ServiceOpsTool", "SystemdTool"]:
    r = s.post(base+"/api/mcp/execute", json={"toolName": tool,
        "parameters": {"operation": "failed"}, "userMessage": "查询服务状态"}, timeout=15).json()
    results.append({"tool": tool, **{k: r.get(k) for k in ["success", "needConfirm", "message", "error", "securityCode", "riskScore"]}})
path = Path(__file__).resolve().parent/"runs/linux-service-gate.json"
path.write_text(json.dumps(results, ensure_ascii=False, indent=2))
print(json.dumps(results, ensure_ascii=False))
