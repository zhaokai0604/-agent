"""Produce failure-inclusive T5 group statistics and paired bootstrap intervals."""
import argparse
import csv
import hashlib
import json
import math
import random
import statistics
from pathlib import Path

CONDITIONS = ("single", "multi1", "multi4")


def percentile(values, q):
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    position = (len(ordered) - 1) * q
    low = math.floor(position)
    high = math.ceil(position)
    if low == high:
        return ordered[low]
    return ordered[low] * (high - position) + ordered[high] * (position - low)


def nearest_rank_p90(values):
    ordered = sorted(values)
    return ordered[math.ceil(.9 * len(ordered)) - 1] if ordered else None


def paired_bootstrap_r(multi1, multi4, samples=10000, seed=20261107):
    left = {r.get("trial_index"): r.get("duration_seconds") for r in multi1
            if isinstance(r.get("trial_index"), int) and isinstance(r.get("duration_seconds"), (int, float))}
    right = {r.get("trial_index"): r.get("duration_seconds") for r in multi4
             if isinstance(r.get("trial_index"), int) and isinstance(r.get("duration_seconds"), (int, float))}
    paired = sorted(set(left) & set(right))
    if not paired:
        return {"r": None, "ci95": [None, None], "bootstrap_samples": 0, "paired_trials": []}
    median1 = statistics.median(left[t] for t in paired)
    median4 = statistics.median(right[t] for t in paired)
    point = 1 - median4 / median1 if median1 else None
    rng = random.Random(seed)
    draws = []
    for _ in range(samples):
        chosen = [rng.choice(paired) for _ in paired]
        m1 = statistics.median(left[t] for t in chosen)
        m4 = statistics.median(right[t] for t in chosen)
        if m1:
            draws.append(1 - m4 / m1)
    return {"r": point, "ci95": [percentile(draws, .025), percentile(draws, .975)],
            "bootstrap_samples": len(draws), "paired_trials": paired,
            "formula": "1 - median(multi4 seconds) / median(multi1 seconds)"}


def group_stats(rows, expected_trials):
    times = [r["duration_seconds"] for r in rows if isinstance(r.get("duration_seconds"), (int, float))]
    calls = sum(r.get("model_calls_actual", 0) or 0 for r in rows)
    rejects = sum(r.get("schema_rejected_responses", 0) or 0 for r in rows)
    attempted_tools = sum(r.get("live_tool_calls_actual", 0) or 0 for r in rows)
    successful_tools = sum(sum(v.get("status") == "passed" for v in r.get("live_tool_evidence", {}).values())
                           for r in rows)
    return {"attempts": len(rows), "expected_trials": expected_trials,
        "missing_expected_records": max(0, expected_trials - len(rows)),
        "passed": sum(r.get("status") == "passed" for r in rows),
        "failed_or_unknown": sum(r.get("status") != "passed" for r in rows),
        "scenario_correct": sum(r.get("scenario_pass") is True for r in rows),
        "scenario_incorrect_or_unknown": sum(r.get("scenario_pass") is not True for r in rows),
        "pass_rate": sum(r.get("status") == "passed" for r in rows) / len(rows) if rows else None,
        "scenario_accuracy": sum(r.get("scenario_pass") is True for r in rows) / len(rows) if rows else None,
        "timed_samples": len(times), "missing_timings": len(rows) - len(times),
        "median_seconds": statistics.median(times) if times else None,
        "p90_seconds": nearest_rank_p90(times),
        "model_calls_actual": calls, "model_calls_baseline": 7 * len(rows),
        "retry_count": sum(r.get("retry_count", 0) or 0 for r in rows),
        "schema_rejected_responses": rejects,
        "schema_rejection_rate_per_call": rejects / calls if calls else None,
        "live_tool_calls_attempted": attempted_tools,
        "live_tool_calls_successful": successful_tools,
        "live_tool_call_failures": attempted_tools - successful_tools,
        "kernel_hashes": sorted({r.get("kernel_identity", {}).get("code_sha256") for r in rows
                                  if r.get("kernel_identity", {}).get("code_sha256")})}


def read_runs(root):
    rows, manifest, unreadable = [], [], []
    for path in sorted(root.rglob("live-workflow-*.json")):
        raw = path.read_bytes()
        manifest.append({"path": str(path.resolve()), "sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw)})
        try:
            value = json.loads(raw)
            if value.get("benchmark_condition") not in CONDITIONS:
                continue
            value["source_path"] = str(path.resolve())
            rows.append(value)
        except (ValueError, TypeError) as exc:
            unreadable.append({"path": str(path.resolve()), "error": type(exc).__name__ + ": " + str(exc)})
    return rows, manifest, unreadable


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--runs-root", required=True, type=Path)
    p.add_argument("--output-dir", required=True, type=Path)
    p.add_argument("--expected-trials", type=int, default=10)
    p.add_argument("--bootstrap-samples", type=int, default=10000)
    p.add_argument("--seed", type=int, default=20261107)
    a = p.parse_args()
    root, out = a.runs_root.resolve(), a.output_dir.resolve()
    if not root.exists() or out == root or root in out.parents:
        p.error("runs root must exist and output must be a new sibling or ancestor directory")
    rows, manifest, unreadable = read_runs(root)
    if out.exists():
        p.error("output directory already exists; refusing to overwrite")
    scenarios = sorted({r.get("scenario_id", "unknown") for r in rows})
    groups = {}
    for scenario in scenarios:
        groups[scenario] = {}
        for condition in CONDITIONS:
            sample = [r for r in rows if r.get("scenario_id") == scenario and
                      r.get("benchmark_condition") == condition]
            sample.sort(key=lambda r: r.get("trial_index", -1))
            groups[scenario][condition] = group_stats(sample, a.expected_trials)
    speedups = {scenario: paired_bootstrap_r(
        [r for r in rows if r.get("scenario_id") == scenario and r.get("benchmark_condition") == "multi1"],
        [r for r in rows if r.get("scenario_id") == scenario and r.get("benchmark_condition") == "multi4"],
        a.bootstrap_samples, a.seed + index) for index, scenario in enumerate(scenarios)}
    result = {"runs_root": str(root), "record_count": len(rows), "source_files": len(manifest),
        "unreadable_count": len(unreadable), "expected_trials_per_group": a.expected_trials,
        "bootstrap_samples_requested": a.bootstrap_samples, "bootstrap_seed": a.seed,
        "scenarios": groups, "parallel4_vs_parallel1": speedups,
        "input_manifest": manifest, "unreadable": unreadable,
        "kernel_hashes": sorted({r.get("kernel_identity", {}).get("code_sha256") for r in rows
                                  if r.get("kernel_identity", {}).get("code_sha256")})}
    out.mkdir(parents=True, exist_ok=False)
    (out / "summary.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    fields = ["scenario_id", "condition", "trial_index", "status", "scenario_pass", "duration_seconds",
              "model_calls_actual", "retry_count", "schema_rejected_responses", "live_tool_calls_actual", "failure_reasons", "source_path"]
    with (out / "per_run.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for row in sorted(rows, key=lambda r: (r.get("scenario_id", ""), r.get("trial_index", -1), r.get("benchmark_condition", ""))):
            flat = dict(row, condition=row.get("benchmark_condition"))
            writer.writerow(flat)
    lines = ["| 场景 | 条件 | 次数 | 流程通过 | 标签正确 | 中位秒 | p90秒 | 调用 | 重试 | Schema拒绝 | 实际工具成功/调用 |",
             "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for scenario in scenarios:
        for condition in CONDITIONS:
            m = groups[scenario][condition]
            lines.append(f"| {scenario} | {condition} | {m['attempts']}/{a.expected_trials} | {m['passed']}/{m['attempts']} | {m['scenario_correct']}/{m['attempts']} | {m['median_seconds']} | {m['p90_seconds']} | {m['model_calls_actual']} | {m['retry_count']} | {m['schema_rejected_responses']} | {m['live_tool_calls_successful']}/{m['live_tool_calls_attempted']} |")
        r = speedups[scenario]
        lines.append(f"| {scenario} | R=1-median(4)/median(1) | R={r['r']} | 95% bootstrap CI [{r['ci95'][0]}, {r['ci95'][1]}] | paired trials={len(r['paired_trials'])} | bootstrap={r['bootstrap_samples']} | | | | | |")
    (out / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps({"record_count": len(rows), "scenario_count": len(scenarios),
        "kernel_hashes": result["kernel_hashes"], "summary": str(out / "summary.json")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
