"""Capture final G0 evidence without collecting credentials or environment values."""
import hashlib
import json
from pathlib import Path
import platform
import subprocess
import time
import xml.etree.ElementTree as ET
import requests

here = Path(__file__).resolve().parent
repo = here.parents[2]
runs = here / "runs"
freeze = subprocess.check_output([
    "/home/dministrator/.local/bin/uv", "pip", "freeze", "--python",
    "/home/dministrator/aios-minimal/.venv/bin/python"], text=True)
(here / "requirements.freeze.txt").write_text(freeze)
bench = json.loads((runs / "benchmark-4way.json").read_text())
events = [json.loads(line) for line in (runs / "kernel-inflight.jsonl").read_text().splitlines()]
selected = [event for event in events if bench["started_at"] <= event["time"] <= bench["finished_at"]]
tests = []
for name in ["com.award.log.controller.McpProposeControllerTest",
             "com.award.log.governance.OpsExecutionPipelineCoverageTest"]:
    path = repo / "target/surefire-reports" / f"TEST-{name}.xml"
    root = ET.parse(path).getroot()
    tests.append({key: root.get(key) for key in ["name", "tests", "failures", "errors", "skipped"]})
gateway = next(line.split()[2] for line in subprocess.check_output(["ip", "route"], text=True).splitlines()
               if line.startswith("default "))
model_tags = requests.get(f"http://{gateway}:11434/api/tags", timeout=10).json()
result = {
    "captured_at": time.time(), "platform": platform.platform(),
    "git_branch": subprocess.check_output(["git", "-C", str(repo), "branch", "--show-current"], text=True).strip(),
    "baseline_commit": "b7c0453e4f07e82a57e644430bd52ba0ad328d96",
    "kernel_runtime": {str(port): requests.get(f"http://127.0.0.1:{port}/integration/status", timeout=10).json()
                       for port in [8001, 8002]},
    "benchmark_inflight": {"event_count": len(selected),
                          "entered_requests": sum(e["event"] == "enter" for e in selected),
                          "kernel_peak": max((e["kernel_inflight"] for e in selected), default=0),
                          "meaning": "Accepted requests including waiting; not GPU decode concurrency"},
    "model": [m for m in model_tags["models"] if m["name"] == "qwen2.5:7b"],
    "java_tests": tests,
    "hashes_sha256": {str(p.relative_to(repo)): hashlib.sha256(p.read_bytes()).hexdigest()
                      for p in [*here.glob("*.py"), here/"requirements.freeze.txt",
                                repo/"target/award-log-1.0-SNAPSHOT.jar",
                                Path("/home/dministrator/threshcore-g0/award-log.jar")]
                      if p.is_relative_to(repo)},
    "linux_jar_sha256": hashlib.sha256(Path("/home/dministrator/threshcore-g0/award-log.jar").read_bytes()).hexdigest(),
    "limits": ["Ollama remains on Windows", "manual collation repair in isolated Linux schema",
               "healthy synthetic log only", "negative approval tests only; no approved write executed"]
}
assert result["benchmark_inflight"]["entered_requests"] == 84
assert result["benchmark_inflight"]["kernel_peak"] == 4
assert result["kernel_runtime"]["8001"]["code_sha256"] == bench["kernel_identity"]["code_sha256"]
assert all(int(t["failures"]) == 0 and int(t["errors"]) == 0 for t in tests)
(runs / "g0-evidence.json").write_text(json.dumps(result, ensure_ascii=False, indent=2))
print(json.dumps({"kernel_peak": 4, "requests": 84, "java_tests": tests}, ensure_ascii=False))
