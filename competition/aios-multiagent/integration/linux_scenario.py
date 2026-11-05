"""Run live log-boundary checks and the four-role workflow while counting forbidden backend AI calls."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import uuid

HERE = Path(__file__).resolve().parent
calls = []
guard = threading.Lock()

class NoModelHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        if length:
            self.rfile.read(min(length, 1024*1024))
        with guard:
            calls.append({"time": time.time(), "method": "POST", "path": self.path,
                          "content_length": length, "body_recorded": False})
        body = b'{"error":"local model boundary sentinel; request denied"}'
        self.send_response(503)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def do_GET(self):
        with guard:
            calls.append({"time": time.time(), "method": "GET", "path": self.path,
                          "content_length": 0, "body_recorded": False})
        self.send_error(503)
    def log_message(self, *_):
        pass

def invoke(script, *args):
    return subprocess.run([sys.executable, str(HERE/script), *args], text=True,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=300)

def main():
    kernel = os.environ.get("THRESHCORE_PROBE_KERNEL", "http://127.0.0.1:8002")
    server = ThreadingHTTPServer(("127.0.0.1", 19090), NoModelHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    result = {"started_at": time.time(), "kernel": kernel,
              "sentinel": "local 127.0.0.1:19090; all requests return 503; bodies are discarded",
              "events": calls}
    try:
        boundary = invoke("linux_evidence_probe.py")
        result["log_evidence_probe_exit"] = boundary.returncode
        result["log_evidence_probe_output"] = boundary.stdout[-1800:]
        result["boundary_calls"] = len(calls)
        workflow = invoke("live_workflow.py", "--kernel", kernel, "--workers", "4")
        result["workflow_exit"] = workflow.returncode
        result["workflow_output"] = workflow.stdout[-1800:]
        latest = max(HERE.joinpath("runs").glob("live-workflow-*.json"), key=lambda p: p.stat().st_mtime)
        parsed = json.loads(latest.read_text())
        result["workflow_record"] = str(latest)
        llm_events = [json.loads(line) for line in (HERE/"runs/kernel-inflight.jsonl").read_text().splitlines()
                      if line.strip()]
        observed = [event for event in llm_events if event.get("event") == "enter"
                    and str(event.get("agent", "")).startswith("linux_")
                    and parsed.get("started_at", 0) <= event.get("time", 0) <= parsed.get("finished_at", 0)]
        result["workflow"] = {"status": parsed.get("status"), "states": parsed.get("states"),
            "evidence_ids": sorted(parsed.get("evidence", {})), "messages": len(parsed.get("messages", [])),
            "model_calls_expected": parsed.get("model_calls_expected_on_success"),
            "model_calls_observed_in_kernel": len(observed),
            "max_kernel_llm_inflight": max((event.get("kernel_inflight", 0) for event in observed), default=0),
            "duration_seconds": parsed.get("finished_at", 0)-parsed.get("started_at", 0)}
        result["backend_ai_calls_total"] = len(calls)
        result["status"] = "passed" if (boundary.returncode == 0 and workflow.returncode == 0 and not calls
            and parsed.get("status") == "passed" and len(parsed.get("evidence", {})) == 4
            and len(parsed.get("messages", [])) == 6 and len(observed) == 7) else "failed"
    except Exception as exc:
        result["status"] = "failed"
        result["error"] = type(exc).__name__ + ": " + str(exc)[:1000]
        result["backend_ai_calls_total"] = len(calls)
    finally:
        result["events"] = list(calls)
        result["finished_at"] = time.time()
        server.shutdown()
        out = HERE/"runs"/("linux-scenario-"+time.strftime("%Y%m%d-%H%M%S")+"-"+uuid.uuid4().hex[:6]+".json")
        out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"status": result["status"], "workflow": result.get("workflow"),
                          "backend_ai_calls_total": result["backend_ai_calls_total"], "record": str(out)}, ensure_ascii=False))
    return 0 if result["status"] == "passed" else 2

if __name__ == "__main__":
    raise SystemExit(main())
