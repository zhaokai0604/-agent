"""First integration proof. Only catalog and DiskTool reads are enabled."""
import json
from pathlib import Path
import time
import requests
from cerebrum.tool.apis import call_tool
from cerebrum.llm.apis import LLMQuery
from cerebrum.utils.communication import send_request

HERE = Path(__file__).resolve().parent
KERNEL = "http://127.0.0.1:8001"


def checked(raw):
    response = raw.get("response", {})
    if response.get("error") or response.get("finished") is not True or response.get("status_code") != 200:
        raise RuntimeError("AIOS syscall failed: " + json.dumps(response, ensure_ascii=False)[:1000])
    return response["response_message"]


def main():
    result = {"started_at": time.time(), "kernel": KERNEL, "checks": []}
    for action in ("catalog", "disk"):
        started = time.perf_counter()
        raw = call_tool("integration_probe", [{"name": "threshcore/read_only",
                        "parameters": {"action": action}}], base_url=KERNEL)
        payload = json.loads(checked(raw))
        result["checks"].append({"action": action, "elapsed_ms": round((time.perf_counter()-started)*1000),
                                 "success": payload.get("ok") is True, "result": payload})
    negative = requests.post(KERNEL + "/query", json={"agent_name": "deny_probe", "query_type": "tool",
        "query_data": {"tool_calls": [{"name": "CleanTempTool", "parameters": {}}]}}, timeout=10)
    result["write_tool_denied"] = negative.status_code == 403
    denied = json.loads(checked(call_tool("deny_probe", [{"name": "threshcore/read_only",
        "parameters": {"action": "delete"}}], base_url=KERNEL)))
    result["write_action_denied"] = denied.get("ok") is False and denied.get("error") == "READ_ONLY_ALLOWLIST_DENIED"
    unauth = requests.get("http://127.0.0.1:18088/award-log/api/mcp/tools", timeout=10)
    result["unauthenticated_status"] = unauth.status_code
    if not all(item["success"] for item in result["checks"]):
        result["status"] = "failed"
    else:
        observation = result["checks"][1]["result"]
        raw = send_request("disk_observer", LLMQuery(
            llms=[{"name": "qwen2.5:7b", "backend": "ollama"}], temperature=0, max_new_tokens=160,
            messages=[{"role": "user", "content": "这是一次真实只读接口联调的磁盘观测。用中文简短总结它是否读取成功；不要将模拟故障套用到该主机，也不要执行或建议写操作。观测：" + json.dumps(observation, ensure_ascii=False)[:8000]}]), KERNEL)
        result["model_summary"] = checked(raw)
        result["status"] = "passed" if (result["write_tool_denied"] and result["write_action_denied"]
                                              and result["unauthenticated_status"] == 401) else "failed"
    result["finished_at"] = time.time()
    (HERE / "runs" / "integration.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"status": result["status"], "checks": [(x["action"], x["success"]) for x in result["checks"]],
                      "write_tool_denied": result["write_tool_denied"]}, ensure_ascii=False))
    return 0 if result["status"] == "passed" else 2


if __name__ == "__main__":
    raise SystemExit(main())
