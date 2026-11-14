"""Summarize every live T3 workflow record, preserving failures and retry counts."""
import argparse
import json
import math
import statistics
from pathlib import Path


def summarize(path: Path, value: dict) -> dict:
    agents = value.get("agents", {})
    calls = []
    retries_by_task = {}
    for role, agent in agents.items():
        for call in agent.get("llm_calls", []):
            calls.append(call)
            key = (role, call.get("task_id"))
            retries_by_task[key] = retries_by_task.get(key, 0) + 1
    rejected = [c for c in calls if c.get("validation_status") == "REJECTED"]
    chain = value.get("final", {}).get("fixture_root_cause_chain", {})
    checks = chain.get("checks", {}) if isinstance(chain, dict) else {}
    failures = [e.get("error", "unknown task failure") for e in value.get("events", [])
                if e.get("event") == "FAILED"]
    if value.get("error"):
        failures.append(value["error"])
    start, end = value.get("started_at"), value.get("finished_at")
    seconds = end - start if isinstance(start, (int, float)) and isinstance(end, (int, float)) and end >= start else None
    return {
        "run_id": path.stem,
        "source_path": str(path.resolve()),
        "kernel_hash": value.get("kernel_identity", {}).get("code_sha256"),
        "status": value.get("status", "unknown"),
        "duration_seconds": seconds,
        "task_states": value.get("states", {}),
        "model_calls": len(calls),
        "retry_count": sum(max(0, n - 1) for n in retries_by_task.values()),
        "schema_rejected_responses": len(rejected),
        "schema_rejection_details": [c.get("validation_error") for c in rejected],
        "root_chain_status": chain.get("status", "missing") if isinstance(chain, dict) else "missing",
        "root_chain_checks": checks,
        "failure_reasons": failures,
    }


def p90(values):
    ordered = sorted(values)
    return ordered[math.ceil(0.9 * len(ordered)) - 1] if ordered else None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs-root", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args()
    root, out = args.runs_root.resolve(), args.output_dir.resolve()
    if not root.exists() or root in out.parents or out == root:
        parser.error("runs root must exist and output must be outside it")
    paths = sorted(root.rglob("live-workflow-*.json"))
    if not paths:
        parser.error("no live-workflow records found")
    rows, unreadable = [], []
    for path in paths:
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
            rows.append(summarize(path, value))
        except (OSError, ValueError, TypeError) as exc:
            unreadable.append({"source_path": str(path.resolve()), "error": type(exc).__name__ + ": " + str(exc)})
    durations = [r["duration_seconds"] for r in rows if r["duration_seconds"] is not None]
    summary = {
        "record_count": len(paths), "parsed_count": len(rows), "unreadable_count": len(unreadable),
        "workflow_passed": sum(r["status"] == "passed" for r in rows),
        "workflow_failed_or_unknown": sum(r["status"] != "passed" for r in rows),
        "root_chain_supported": sum(r["root_chain_status"] == "supported" and
                                     bool(r["root_chain_checks"]) and all(r["root_chain_checks"].values()) for r in rows),
        "total_model_calls": sum(r["model_calls"] for r in rows),
        "total_retries": sum(r["retry_count"] for r in rows),
        "total_schema_rejected_responses": sum(r["schema_rejected_responses"] for r in rows),
        "timed_runs": len(durations),
        "median_seconds": statistics.median(durations) if durations else None,
        "p90_seconds": p90(durations),
        "kernel_hashes": sorted({r["kernel_hash"] for r in rows if r["kernel_hash"]}),
        "unreadable": unreadable,
    }
    result = {"summary": summary, "runs": rows}
    out.mkdir(parents=True, exist_ok=False)
    (out / "summary.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    headers = ["run_id", "status", "duration_seconds", "model_calls", "retry_count",
               "schema_rejected_responses", "root_chain_status", "failure_reasons", "source_path"]
    lines = ["| " + " | ".join(headers) + " |", "|" + "|".join(["---"] * len(headers)) + "|"]
    for row in rows:
        cells = []
        for key in headers:
            value = row.get(key)
            if isinstance(value, list):
                value = "; ".join(str(x) for x in value)
            cells.append(str(value if value is not None else "unknown").replace("|", "\\|").replace("\n", " "))
        lines.append("| " + " | ".join(cells) + " |")
    (out / "runs.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
