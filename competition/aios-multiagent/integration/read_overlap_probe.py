"""Observe whether four independent read-only tool syscalls overlap in the Kernel."""
import concurrent.futures
import json
from pathlib import Path
import time

from cerebrum.tool.apis import call_tool
from probe import checked

HERE = Path(__file__).resolve().parent
KERNEL = "http://127.0.0.1:8002"
ACTIONS = ("disk", "log", "service", "policy")


def call(action):
    started = time.time()
    try:
        raw = json.loads(checked(call_tool("overlap_" + action,
            [{"name": "threshcore/read_only", "parameters": {"action": action}}], base_url=KERNEL)))
        success = raw.get("ok") is True and raw.get("action") == action
        return {"action": action, "success": success, "started_at": started,
                "finished_at": time.time(), "error": None if success else str(raw.get("error"))[:300]}
    except Exception as exc:
        return {"action": action, "success": False, "started_at": started,
                "finished_at": time.time(), "error": type(exc).__name__ + ": " + str(exc)[:300]}


def main():
    warmup = call("disk")
    rounds = []
    for _ in range(3):
        started = time.time()
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            calls = list(pool.map(call, ACTIONS))
        rounds.append({"started_at": started, "finished_at": time.time(), "calls": calls})
    log = HERE/"runs/tool-events.jsonl"
    events = [json.loads(line) for line in log.read_text().splitlines() if line.strip()]
    for row in rounds:
        relevant = [event for event in events if event.get("kind") == "tool_enter"
                    and row["started_at"] <= event.get("time", 0) <= row["finished_at"]]
        row["kernel_tool_enter_count"] = len(relevant)
        row["kernel_peak_inflight"] = max((event.get("inflight", 0) for event in relevant), default=0)
        row["wall_ms"] = round((row["finished_at"] - row["started_at"]) * 1000)
    output = {"scope": "four Linux read-only tool syscalls through AIOS; backend concurrency not inferred",
              "kernel": KERNEL, "warmup": warmup, "rounds": rounds,
              "status": "passed" if warmup["success"] and all(
                  len(row["calls"]) == 4 and row["kernel_tool_enter_count"] == 4
                  and all(item["success"] for item in row["calls"]) for row in rounds) else "failed"}
    out = HERE/"runs/read-overlap-after-unlock.json"
    out.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"status": output["status"],
                      "kernel_peaks": [row["kernel_peak_inflight"] for row in rounds],
                      "wall_ms": [row["wall_ms"] for row in rounds], "record": str(out)}))
    return 0 if output["status"] == "passed" else 2


if __name__ == "__main__":
    raise SystemExit(main())
