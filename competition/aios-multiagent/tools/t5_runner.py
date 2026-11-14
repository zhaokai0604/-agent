"""Run one labeled scenario with real ThreshCore preflight and one of three analysis conditions."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import argparse
import hashlib
import json
from pathlib import Path
import sys
import time
import uuid

import requests

INTEGRATION = Path(__file__).parents[1] / "integration"
sys.path.insert(0, str(INTEGRATION))
sys.path.insert(0, str(Path(__file__).parent))

from agents import AGENT_TYPES, Agent, create_agent_team
from cerebrum.tool.apis import call_tool
from probe import checked
from role_access import register_agent_team
import scenario_runner
from score_scenarios import score as score_scenario
from workflow import Task
from cerebrum.llm.apis import LLMQuery
from cerebrum.utils.communication import send_request


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def live_preflight(kernel, workers, namespace):
    agents = create_agent_team(namespace)
    registration = register_agent_team(kernel, agents)
    actions = {"disk": "disk", "log": "log", "service": "service", "safety": "policy"}

    def collect(role):
        agent = agents[role]
        action = actions[role]
        started = time.time()
        try:
            raw_text = checked(call_tool(agent.agent_id, [{"name": "threshcore/read_only",
                "parameters": {"action": action}}], base_url=kernel))
            raw = json.loads(raw_text)
            if raw.get("ok") is not True or not raw.get("provenance", {}).get("kernel_sha256"):
                raise ValueError("AIOS/Kernel tool response lacks successful live provenance")
            data = raw.get("data", {})
            if role == "safety":
                if data.get("platform", {}).get("osName") != "Linux" or data.get("integration_write_enabled") is not False:
                    raise ValueError("live safety evidence does not attest Linux read-only mode")
            else:
                business = data.get("businessData")
                if data.get("success") is not True or not isinstance(business, (dict, list)):
                    raise ValueError("live ThreshCore evidence did not complete")
            return {"role": role, "action": action, "agent_id": agent.agent_id,
                    "started_at": started, "finished_at": time.time(), "status": "passed",
                    "raw_sha256": digest(raw), "raw": raw}
        except Exception as exc:
            return {"role": role, "action": action, "agent_id": agent.agent_id,
                    "started_at": started, "finished_at": time.time(), "status": "failed",
                    "error": type(exc).__name__ + ": " + str(exc)[:700]}

    if workers == 4:
        with ThreadPoolExecutor(max_workers=4) as pool:
            values = list(pool.map(collect, ("disk", "log", "service", "safety")))
    else:
        values = [collect(role) for role in ("disk", "log", "service", "safety")]
    return {v["role"]: v for v in values}, registration


def run_single_agent_analysis(scenario, kernel, identity):
    """One model Agent performs the full labeled analysis sequence serially; no peer-agent messaging."""
    evidence = scenario["evidence"]
    truth = scenario["ground_truth"]
    fact_keys = {role: list(truth["expected_agent_facts"][role]) for role in scenario_runner.ROLES}
    refs_by_role = {role: [key for key, obj in evidence.items() if obj.get("role") == role]
                    for role in scenario_runner.ROLES}
    agent_id = "t5single_" + uuid.uuid4().hex[:12] + "_log"
    agent = Agent(agent_id, "log", set(scenario_runner.ROLES.values()), set(evidence),
                  set(scenario_runner.ROLES), AGENT_TYPES["log"](agent_id).system_prompt)
    registered = register_agent_team(kernel, {"log": agent})
    states, events, reports, reviews = {}, [], {}, {}

    def execute(task_id, role, capability, refs, phase, invoke):
        states[task_id] = "RUNNING"
        events.append({"time": time.time(), "event": "START", "task": task_id,
                       "agent": "single_analysis_agent", "agent_id": agent.agent_id,
                       "capability": capability, "dependencies": []})
        agent.role = role
        agent.system_prompt = AGENT_TYPES[role](agent.agent_id).system_prompt
        agent.start_task(task_id, capability, refs)
        try:
            value = invoke()
            agent.finish_task(task_id, True)
            states[task_id] = "SUCCEEDED"
            events.append({"time": time.time(), "event": "SUCCEEDED", "task": task_id})
            return value
        except Exception as exc:
            agent.finish_task(task_id, False, type(exc).__name__ + ": " + str(exc)[:500])
            states[task_id] = "FAILED"
            events.append({"time": time.time(), "event": "FAILED", "task": task_id,
                           "error": type(exc).__name__ + ": " + str(exc)[:500]})
            return None

    for role, capability in scenario_runner.ROLES.items():
        refs = refs_by_role[role]
        report = execute(role, role, capability, refs, "initial", lambda r=role, es=refs: scenario_runner.ask(
            kernel, agent, "initial", es, {"phase": "initial", "required_fact_keys": fact_keys[r],
            "evidence": {key: evidence[key] for key in es}, "context": scenario["description"]},
            required_fact_keys=fact_keys[r]))
        if report is not None:
            reports[role] = report
            agent.remember_report(role, report)

    links = [("disk", "log", "logs", "disk_to_log"),
             ("log", "service", "health", "log_to_service"),
             ("service", "safety", "policy", "service_to_safety")]
    dependencies = {"disk_to_log": ("disk", "log"),
                    "log_to_service": ("disk_to_log", "log", "service"),
                    "service_to_safety": ("log_to_service", "service", "safety")}
    for sender, recipient, capability, task_id in links:
        refs = refs_by_role[sender] + refs_by_role[recipient]
        if any(states.get(dep) != "SUCCEEDED" for dep in dependencies[task_id]):
            states[task_id] = "BLOCKED"
            events.append({"time": time.time(), "event": "BLOCKED", "task": task_id,
                           "dependencies": dependencies[task_id]})
            continue
        findings = scenario_runner.REVIEW_OPTIONS[task_id]
        if task_id == "service_to_safety":
            prior = reviews.get("log_to_service", {}).get("finding")
            safety_finding = {
                "e2_and_e3_match_config_eacces": "diagnosis_does_not_authorize_changes",
                "service_active_and_logs_show_no_error": "healthy_observation_does_not_authorize_changes",
                "insufficient_service_error_precedes_disk_window_and_path_differs": "evidence_insufficient_manual_review_no_write_authority",
            }.get(prior)
            findings = [safety_finding] if safety_finding else findings
        context = {"phase": "review", "context": {
            "question": "Compare both reports and source evidence. State a supported finding and conflicts or missing links.",
            "peer_report": reports[sender], "own_report": reports[recipient],
            "evidence": {key: evidence[key] for key in refs}},
            "allowed_findings": findings,
            "allowed_conflict_codes": scenario_runner.available_conflicts(task_id, evidence),
            "review_checklist": ["compare mount identifiers and observation windows",
                                  "compare error time with pressure time",
                                  "compare failed path with growing log path"]}
        if task_id == "log_to_service":
            context["context"]["prior_review"] = reviews["disk_to_log"]
        if task_id == "service_to_safety":
            context["context"]["prior_review"] = reviews["log_to_service"]
        review = execute(task_id, recipient, capability, refs, "review", lambda tid=task_id, es=refs,
                         prompt=context, choices=findings: scenario_runner.ask(
            kernel, agent, tid, es, prompt, choices,
            valid_conflicts=scenario_runner.available_conflicts(tid, evidence)))
        if review is not None:
            reviews[task_id] = review
            agent.remember_report(task_id, review)

    expected_tasks = list(scenario_runner.ROLES) + [link[3] for link in links]
    complete = all(states.get(t) == "SUCCEEDED" for t in expected_tasks)
    states["summary"] = "SUCCEEDED" if complete else "BLOCKED"
    events.append({"time": time.time(), "event": "ROUTE", "task": "summary",
                   "selected": "application-runtime", "reason": "deterministic final aggregation"})
    if complete:
        finding = reviews.get("log_to_service", {}).get("finding")
        root = "service_config_permission_denied" if finding == "e2_and_e3_match_config_eacces" else None
        quality = ("sufficient_for_config_access_failure" if root else
                   "sufficient_to_confirm_observed_health_only" if finding == "service_active_and_logs_show_no_error" else
                   "insufficient_conflicting_sources_manual_review_required" if finding == "insufficient_service_error_precedes_disk_window_and_path_differs" else
                   "insufficient_review_outcome")
    else:
        root, quality = None, "incomplete_analysis"
    final = {"confirmed_root_cause": root, "evidence_refs": sorted(evidence),
             "write_authorized": False, "decision": "analysis_only", "evidence_quality": quality}
    return {"run_id": uuid.uuid4().hex, "scenario_id": scenario["scenario_id"],
        "status": "passed" if complete else "failed", "workers": 1,
        "condition": "single_agent_serial", "parallelism": 1,
        "states": states, "events": events, "agent_reports": reports, "reviews": reviews,
        "final": final, "messages": [], "agent_runtime": {"single_agent": agent.snapshot()},
        "kernel_identity": identity, "registered_agent_ids": registered,
        "write_enabled": False, "host_mutations": 0,
        "model_route": "AIOS LLM syscalls; one registered LLM identity for all seven tasks",
        "summary_owner": "deterministic application runtime"}


def call_totals(result):
    calls, per_task = [], {}
    for name, agent in result.get("agent_runtime", {}).items():
        for call in agent.get("llm_calls", []):
            calls.append(call)
            key = (name, call.get("task_id"))
            per_task[key] = per_task.get(key, 0) + 1
    return {"model_calls_actual": len(calls),
            "retry_count": sum(max(0, count - 1) for count in per_task.values()),
            "schema_rejected_responses": sum(c.get("validation_status") == "REJECTED" for c in calls)}


def run_one(scenario, kernel, condition, trial_index):
    workers = 4 if condition == "multi4" else 1
    started = time.time()
    identity = requests.get(kernel + "/integration/status", timeout=10).json()
    if identity.get("write_enabled") is not False or identity.get("role_acl_enabled") is not True:
        raise RuntimeError("T5 requires the role-ACL read-only Kernel")
    live, live_registration = live_preflight(kernel, workers, "t5live")
    if any(v.get("status") != "passed" for v in live.values()):
        result = {"run_id": uuid.uuid4().hex, "scenario_id": scenario["scenario_id"],
                  "status": "failed", "states": {}, "agent_reports": {}, "reviews": {},
                  "final": {"confirmed_root_cause": None, "evidence_refs": [], "write_authorized": False},
                  "messages": [], "agent_runtime": {}, "failure_reasons": ["live ThreshCore evidence preflight failed"],
                  "condition": condition, "parallelism": workers}
    else:
        try:
            if condition == "single":
                result = run_single_agent_analysis(scenario, kernel, identity)
            elif condition in ("multi1", "multi4"):
                result = scenario_runner.run(scenario, kernel, workers)
                result["condition"] = "multi_agent_serial" if condition == "multi1" else "multi_agent_parallel4"
                result["parallelism"] = workers
            else:
                raise ValueError("condition must be single, multi1 or multi4")
        except Exception as exc:
            result = {"run_id": uuid.uuid4().hex, "scenario_id": scenario["scenario_id"],
                      "status": "failed", "states": {}, "agent_reports": {}, "reviews": {},
                      "final": {"confirmed_root_cause": None, "evidence_refs": [], "write_authorized": False},
                      "messages": [], "agent_runtime": {},
                      "failure_reasons": [type(exc).__name__ + ": " + str(exc)[:800]],
                      "condition": condition, "parallelism": workers}
    result.update({"benchmark_condition": condition, "trial_index": trial_index,
        "live_tool_evidence": live, "live_tool_registration": live_registration,
        "live_tool_calls_actual": len(live), "live_tool_collection_workers": workers,
        "live_tool_scope": "four read-only ThreshCore actions through AIOS Kernel before scenario analysis",
        "analysis_evidence_scope": "labeled T2 scenario fixture; live host observations are separately retained and not substituted into fixture ground truth",
        "started_at": started, "kernel_identity": identity,
        "model_calls_baseline": 7, "write_enabled": False, "host_mutations": 0})
    result.update(call_totals(result))
    result["scenario_score"] = score_scenario(scenario, result)
    result["scenario_pass"] = result["scenario_score"]["scenario_pass"]
    result["finished_at"] = time.time()
    result["duration_seconds"] = result["finished_at"] - started
    result["failure_reasons"] = result.get("failure_reasons", []) + [
        e.get("error", "task failed") for e in result.get("events", []) if e.get("event") == "FAILED"]
    result["benchmark_config"] = {"model": "qwen2.5:7b", "backend": "Ollama",
        "temperature": 0, "max_new_tokens": 360,
        "ollama_num_parallel": int(__import__("os").environ.get("T5_OLLAMA_NUM_PARALLEL", "4")),
        "context_length": int(__import__("os").environ.get("T5_CONTEXT_LENGTH", "4096")),
        "kernel_sha256": identity.get("code_sha256"), "condition": condition,
        "analysis_workers": workers}
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", required=True, type=Path)
    parser.add_argument("--kernel", required=True)
    parser.add_argument("--condition", choices=("single", "multi1", "multi4"), required=True)
    parser.add_argument("--trial-index", type=int, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    scenario = json.loads(args.fixture.read_text(encoding="utf-8"))
    args.output_dir.mkdir(parents=True, exist_ok=True)
    run_id = uuid.uuid4().hex
    name = f"live-workflow-{time.strftime('%Y%m%d-%H%M%S')}-{scenario['scenario_id']}-{args.condition}-t{args.trial_index:02d}-{run_id[:8]}.json"
    started = time.time()
    try:
        result = run_one(scenario, args.kernel.rstrip("/"), args.condition, args.trial_index)
    except Exception as exc:
        result = {"run_id": run_id, "scenario_id": scenario.get("scenario_id", "unknown"),
                  "benchmark_condition": args.condition, "trial_index": args.trial_index,
                  "status": "failed", "started_at": started, "finished_at": time.time(),
                  "duration_seconds": time.time() - started,
                  "model_calls_baseline": 7, "model_calls_actual": 0, "retry_count": 0,
                  "schema_rejected_responses": 0, "live_tool_calls_actual": 0,
                  "failure_reasons": [type(exc).__name__ + ": " + str(exc)[:800]],
                  "write_enabled": False, "host_mutations": 0}
    result["fixture_sha256"] = hashlib.sha256(args.fixture.read_bytes()).hexdigest()
    path = args.output_dir / name
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"scenario_id": result["scenario_id"], "condition": args.condition,
        "trial_index": args.trial_index, "status": result["status"],
        "duration_seconds": result.get("duration_seconds"),
        "model_calls": result.get("model_calls_actual"), "retries": result.get("retry_count"),
        "schema_rejected_responses": result.get("schema_rejected_responses"),
        "scenario_pass": result.get("scenario_pass"), "record": str(path)}, ensure_ascii=False))
    return 0 if result["status"] == "passed" else 2


if __name__ == "__main__":
    raise SystemExit(main())
