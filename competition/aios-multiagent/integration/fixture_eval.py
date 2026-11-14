"""Paired serial/four-worker evaluation of the labeled fault-collaboration DAG."""
import argparse
import json
from pathlib import Path
import statistics
import time
import uuid

import requests

from fixture_workflow import CASE, run

HERE = Path(__file__).resolve().parent


def compact(value):
    inflight_log = HERE/"runs/kernel-inflight.jsonl"
    calls = [json.loads(line) for line in inflight_log.read_text().splitlines() if line.strip()]
    observed = [item for item in calls if item.get("event") == "enter"
                and str(item.get("agent", "")).startswith("fixture_")
                and value["started_at"] <= item.get("time", 0) <= value["finished_at"]]
    agents = {role: {"agent_id": snapshot["agent_id"],
                     "messages_sent": snapshot["messages_sent"],
                     "messages_received": snapshot["messages_received"],
                     "llm_calls": snapshot["llm_calls"]}
              for role, snapshot in value.get("agents", {}).items()}
    return {"status": value["status"], "runtime_completed": value["runtime_completed"],
            "started_at": value["started_at"], "finished_at": value["finished_at"],
            "duration_seconds": value["finished_at"]-value["started_at"],
            "model_calls_observed": len(observed),
            "max_model_inflight": max((item.get("kernel_inflight", 0) for item in observed), default=0),
            "states": value["states"], "label_scores": value["label_scores"],
            "all_labels_correct": value["all_labels_correct"],
            "transitions": value["transitions"],
            "changed_review_count": sum(row["changed"] for row in value["transitions"]),
            "results": value.get("results", {}), "messages": value.get("messages", []),
            "agent_instances": agents}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--kernel", default="http://127.0.0.1:8003")
    parser.add_argument("--pairs", type=int, default=3)
    args = parser.parse_args()
    if not 1 <= args.pairs <= 20:
        parser.error("pairs must be in [1, 20]")
    identity = requests.get(args.kernel+"/integration/status", timeout=10).json()
    case = json.loads((CASE/"input.json").read_text())
    answer = json.loads((CASE/"answer.json").read_text())
    if identity.get("model_endpoint") != "http://172.23.0.1:11435":
        raise SystemExit("Evaluation requires the isolated Ollama endpoint on port 11435")
    output = {"scope": "same labeled synthetic case; complete four-role collaboration DAG; AIOS LLM syscalls",
              "case_id": case["incident_id"], "kernel_identity": identity,
              "num_parallel": 4, "workflow_workers": [1,4], "pairs_requested": args.pairs,
              "order_counterbalanced": True, "warmup": {}, "pairs": [], "started_at": time.time()}
    for workers in (1,4):
        output["warmup"][str(workers)] = compact(run(args.kernel, workers, case, answer))
    for pair_id in range(1,args.pairs+1):
        order = (1,4) if pair_id % 2 else (4,1)
        row = {"pair_id": pair_id, "order": list(order)}
        for workers in order:
            row[str(workers)] = compact(run(args.kernel, workers, case, answer))
        row["saving"] = 1-row["4"]["duration_seconds"]/row["1"]["duration_seconds"]
        output["pairs"].append(row)
        print(json.dumps({"pair": pair_id, "serial_seconds": round(row["1"]["duration_seconds"],2),
                          "parallel_seconds": round(row["4"]["duration_seconds"],2),
                          "saving": round(row["saving"],4),
                          "labels_correct": row["1"]["all_labels_correct"] and row["4"]["all_labels_correct"]}), flush=True)
    for key,workers in (("serial",1),("parallel",4)):
        durations=sorted(row[str(workers)]["duration_seconds"] for row in output["pairs"])
        output[key]={"median_seconds":statistics.median(durations),
                     "all_labels_correct":all(row[str(workers)]["all_labels_correct"] for row in output["pairs"]),
                     "completed_runs":sum(row[str(workers)]["status"]=="passed" for row in output["pairs"])}
    output["saving"] = 1-output["parallel"]["median_seconds"]/output["serial"]["median_seconds"]
    output["all_labels_correct"] = output["serial"]["all_labels_correct"] and output["parallel"]["all_labels_correct"]
    output["finished_at"] = time.time()
    out=HERE/"runs"/("fixture-eval-"+time.strftime("%Y%m%d-%H%M%S")+"-"+uuid.uuid4().hex[:6]+".json")
    out.write_text(json.dumps(output,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps({"record":str(out),"serial":output["serial"],"parallel":output["parallel"],
                      "saving":round(output["saving"],4),"all_labels_correct":output["all_labels_correct"]},ensure_ascii=False))
    return 0 if output["all_labels_correct"] else 2


if __name__=="__main__":
    raise SystemExit(main())
