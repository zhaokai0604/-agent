"""Paired two-task microbenchmark; excludes warmup, never pads task duration."""
import argparse
import concurrent.futures
from importlib.metadata import version
import json
import math
from pathlib import Path
import statistics
import time

import requests
from cerebrum.llm.apis import LLMQuery
from cerebrum.utils.communication import send_request
from probe import checked

HERE = Path(__file__).resolve().parent
KERNEL = "http://127.0.0.1:8001"
CASES = [
    ("disk", {"used_percent": 93, "risk": "high", "evidence_ref": "fixture.disk"}),
    ("log", {"growth_mb_10m": 640, "correlation": "unconfirmed", "evidence_ref": "fixture.log"}),
]
FOUR_CASES = CASES + [
    ("service", {"health": "degraded", "evidence_ref": "fixture.service"}),
    ("safety", {"mode": "analysis_only", "evidence_ref": "fixture.policy"}),
]


def infer(case):
    role, expected = case
    prompt = ("Analyze only this synthetic observation. Return one JSON object, no markdown. "
              "Copy the evidence values exactly; add no other facts. Observation/result contract: "
              + json.dumps({"role": role, **expected}, ensure_ascii=False))
    started = time.perf_counter()
    entered_at = time.time()
    try:
        raw = send_request(role + "_agent", LLMQuery(
            llms=[{"name": "qwen2.5:7b", "backend": "ollama"}],
            messages=[{"role": "user", "content": prompt}],
            temperature=0, max_new_tokens=128), KERNEL)
        text = checked(raw).strip()
        if text.startswith("```"):
            text = "\n".join(text.splitlines()[1:-1])
        data = json.loads(text)
        valid = data == {"role": role, **expected}
        return {"role": role, "success": valid, "elapsed_ms": (time.perf_counter()-started)*1000,
                "entered_at": entered_at, "returned_at": time.time(),
                "response": data, "error": None if valid else "RESULT_CONTRACT_MISMATCH"}
    except Exception as exc:
        return {"role": role, "success": False, "elapsed_ms": (time.perf_counter()-started)*1000,
                "entered_at": entered_at, "returned_at": time.time(),
                "error": type(exc).__name__ + ": " + str(exc)[:500]}


def run(mode, cases):
    started = time.perf_counter()
    if mode == "serial":
        calls = [infer(case) for case in cases]
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=len(cases)) as pool:
            calls = list(pool.map(infer, cases))
    events = sorted([(c["entered_at"], 1) for c in calls] + [(c["returned_at"], -1) for c in calls])
    inflight = peak = 0
    for _, delta in events:
        inflight += delta
        peak = max(peak, inflight)
    return {"mode": mode, "wall_ms": (time.perf_counter()-started)*1000,
            "success": all(c["success"] for c in calls), "calls": calls, "client_peak_inflight": peak}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--pairs", type=int, default=10)
    parser.add_argument("--tasks", type=int, choices=[2, 4], default=2)
    args = parser.parse_args()
    cases = CASES if args.tasks == 2 else FOUR_CASES
    if not 1 <= args.pairs <= 100:
        parser.error("pairs must be in [1, 100]")
    results = {"scope": f"{args.tasks} independent synthetic LLM tasks through AIOS; not complete contest workflow",
               "kernel_identity": requests.get(KERNEL + "/integration/status", timeout=10).json(),
               "model": "qwen2.5:7b", "kernel": KERNEL,
               "temperature": 0, "max_new_tokens": 128, "workers": len(cases),
               "retry_policy": "none; retain all failures", "started_at": time.time(),
               "versions": {p: version(p) for p in ["litellm", "aios-agent-sdk", "requests"]},
               "warmup": [], "pairs": []}
    results["warmup"] = [infer(case) for case in cases]
    for pair in range(args.pairs):
        order = ["serial", "parallel"] if pair % 2 == 0 else ["parallel", "serial"]
        row = {"pair_id": pair+1, "order": order}
        for mode in order:
            row[mode] = run(mode, cases)
        row["saving"] = 1 - row["parallel"]["wall_ms"] / row["serial"]["wall_ms"]
        results["pairs"].append(row)
        print(json.dumps({"pair": pair+1, "serial_ms": round(row["serial"]["wall_ms"]),
                          "parallel_ms": round(row["parallel"]["wall_ms"]),
                          "saving": round(row["saving"], 4),
                          "success": row["serial"]["success"] and row["parallel"]["success"]}), flush=True)
    for mode in ("serial", "parallel"):
        values = sorted(p[mode]["wall_ms"] for p in results["pairs"])
        results[mode] = {"median_ms": statistics.median(values),
                         "p90_ms": values[math.ceil(len(values)*0.9)-1],
                         "success_runs": sum(p[mode]["success"] for p in results["pairs"])}
    results["saving"] = 1-results["parallel"]["median_ms"]/results["serial"]["median_ms"]
    results["all_success"] = all(c["success"] for c in results["warmup"]) and all(
        p[m]["success"] for p in results["pairs"] for m in ("serial", "parallel"))
    results["microbenchmark_20pct_passed"] = results["all_success"] and results["saving"] >= 0.2
    results["finished_at"] = time.time()
    filename = "benchmark.json" if args.tasks == 2 else "benchmark-4way.json"
    (HERE/"runs"/filename).write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: results[k] for k in ["serial", "parallel", "saving", "all_success", "microbenchmark_20pct_passed"]}))
    return 0 if results["all_success"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
