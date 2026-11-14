"""Paired four-request AIOS microbenchmark for one isolated Ollama setting."""
import argparse
import concurrent.futures
import hashlib
import json
import math
from pathlib import Path
import re
import statistics
import time

import requests
from cerebrum.llm.apis import LLMQuery
from cerebrum.utils.communication import send_request

from probe import checked

HERE = Path(__file__).resolve().parent
PROMPT = ("Output the decimal integers from 1 through 500 in exact increasing order, "
          "separated only by commas. No introduction, no explanation, no markdown. "
          "Continue until you reach 500 or the output limit. Begin with 1,2,3,4,5.")
AGENTS = ("matrix_disk", "matrix_log", "matrix_service", "matrix_safety")


def infer(agent, kernel, output_tokens):
    started = time.perf_counter()
    entered = time.time()
    try:
        raw = send_request(agent, LLMQuery(
            llms=[{"name": "qwen2.5:7b", "backend": "ollama"}],
            messages=[{"role": "user", "content": PROMPT}],
            temperature=0, max_new_tokens=output_tokens), kernel)
        content = checked(raw).strip()
        numbers = [int(value) for value in re.findall(r"\d+", content)]
        valid = len(numbers) >= 10 and numbers[:10] == list(range(1, 11))
        return {"agent": agent, "success": valid, "entered_at": entered,
                "returned_at": time.time(), "elapsed_ms": round((time.perf_counter()-started)*1000),
                "output_chars": len(content), "numeric_items": len(numbers),
                "output_sha256": hashlib.sha256(content.encode()).hexdigest(),
                "first_80_chars": content[:80],
                "error": None if valid else "SEQUENCE_PREFIX_MISMATCH"}
    except Exception as exc:
        return {"agent": agent, "success": False, "entered_at": entered,
                "returned_at": time.time(), "elapsed_ms": round((time.perf_counter()-started)*1000),
                "error": type(exc).__name__ + ": " + str(exc)[:500]}


def execute(mode, kernel, output_tokens):
    started = time.perf_counter()
    if mode == "serial":
        calls = [infer(agent, kernel, output_tokens) for agent in AGENTS]
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            calls = list(pool.map(lambda agent: infer(agent, kernel, output_tokens), AGENTS))
    events = sorted([(item["entered_at"], 1) for item in calls]
                    + [(item["returned_at"], -1) for item in calls])
    inflight = peak = 0
    for _, change in events:
        inflight += change
        peak = max(peak, inflight)
    return {"mode": mode, "wall_ms": round((time.perf_counter()-started)*1000),
            "success": all(item["success"] for item in calls),
            "client_peak_inflight": peak, "calls": calls}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--kernel", default="http://127.0.0.1:8003")
    parser.add_argument("--num-parallel", type=int, choices=[1, 2, 4], required=True)
    parser.add_argument("--output-tokens", type=int, choices=[64, 256], required=True)
    parser.add_argument("--pairs", type=int, default=2)
    args = parser.parse_args()
    if not 1 <= args.pairs <= 20:
        parser.error("pairs must be in [1, 20]")
    identity = requests.get(args.kernel + "/integration/status", timeout=10).json()
    if identity.get("model_endpoint") != "http://172.23.0.1:11435":
        raise SystemExit("Matrix Kernel is not pointed at isolated Ollama port 11435")
    result = {"scope": "four independent identical-input AIOS LLM requests; excludes tools and collaboration",
              "model": "qwen2.5:7b", "model_endpoint": identity["model_endpoint"],
              "kernel": args.kernel, "kernel_identity": identity, "num_parallel_declared": args.num_parallel,
              "num_parallel_verification": "isolated server startup log must be checked by orchestration",
              "output_token_cap": args.output_tokens, "actual_output_proxy": "characters and numeric items; not tokenizer tokens",
              "temperature": 0, "prompt_sha256": hashlib.sha256(PROMPT.encode()).hexdigest(),
              "warmup": {}, "pairs": [], "started_at": time.time()}
    # Ollama may resize/reload its runner on the first concurrent batch after a
    # single-request warmup. Exclude both modes' first full batches.
    result["warmup"] = {mode: execute(mode, args.kernel, args.output_tokens)
                        for mode in ("serial", "parallel")}
    for pair in range(args.pairs):
        order = ("serial", "parallel") if pair % 2 == 0 else ("parallel", "serial")
        row = {"pair_id": pair + 1, "order": order}
        for mode in order:
            row[mode] = execute(mode, args.kernel, args.output_tokens)
        row["saving"] = 1 - row["parallel"]["wall_ms"]/row["serial"]["wall_ms"]
        result["pairs"].append(row)
        print(json.dumps({"pair": pair + 1, "serial_ms": row["serial"]["wall_ms"],
                          "parallel_ms": row["parallel"]["wall_ms"],
                          "saving": round(row["saving"], 4),
                          "valid": row["serial"]["success"] and row["parallel"]["success"]}), flush=True)
    for mode in ("serial", "parallel"):
        timings = sorted(row[mode]["wall_ms"] for row in result["pairs"])
        result[mode] = {"median_ms": statistics.median(timings),
                        "p90_ms": timings[math.ceil(0.9*len(timings))-1],
                        "success_runs": sum(row[mode]["success"] for row in result["pairs"])}
    result["saving"] = 1-result["parallel"]["median_ms"]/result["serial"]["median_ms"]
    result["all_valid"] = all(row["success"] for row in result["warmup"].values()) and all(
        row[mode]["success"] for row in result["pairs"] for mode in ("serial", "parallel"))
    result["output_stats"] = {mode: {"median_chars": statistics.median(
        item["output_chars"] for row in result["pairs"] for item in row[mode]["calls"] if item["success"])
        if any(item["success"] for row in result["pairs"] for item in row[mode]["calls"]) else None}
        for mode in ("serial", "parallel")}
    result["finished_at"] = time.time()
    out = HERE/"runs"/f"matrix-np{args.num_parallel}-tok{args.output_tokens}-pairs{args.pairs}.json"
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"record": str(out), "all_valid": result["all_valid"],
                      "serial_median_ms": result["serial"]["median_ms"],
                      "parallel_median_ms": result["parallel"]["median_ms"],
                      "saving": round(result["saving"], 4), "output_stats": result["output_stats"]}))
    return 0 if result["all_valid"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
