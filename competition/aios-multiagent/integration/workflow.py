"""Four-role synthetic workflow. Business DAG is application-owned, LLM calls use AIOS."""
import concurrent.futures
from dataclasses import dataclass
import json
from pathlib import Path
import time

from cerebrum.llm.apis import LLMQuery
from cerebrum.utils.communication import send_request
from probe import checked

HERE = Path(__file__).resolve().parent
AGENTS = {"disk": {"capacity"}, "log": {"logs"}, "service": {"health"}, "safety": {"policy"}}
EVIDENCE = {
    "E1": {"kind": "capacity", "used_percent": 93, "hotspot": "/demo/app.log"},
    "E2": {"kind": "logs", "growth_mb_10m": 640, "window": "12:00-12:10", "baseline_unknown": True},
    "E3": {"kind": "health", "service": "demo-api", "health": "degraded", "since": "12:08"},
    "E4": {"kind": "policy", "config_changed": False, "protected": ["/system"], "mode": "analysis_only"},
}


@dataclass
class Task:
    id: str
    capability: str | None
    deps: tuple
    fn: object


class Runtime:
    def __init__(self, tasks, agents=AGENTS, max_workers=4):
        self.tasks = {t.id: t for t in tasks}
        if len(self.tasks) != len(tasks):
            raise ValueError("duplicate task ID")
        self.agents = agents
        self.max_workers = max_workers
        self.events = []
        self.results = {}
        self.state = {t.id: "PENDING" for t in tasks}
        done = set()
        while len(done) < len(tasks):
            ready = [t for t in tasks if t.id not in done and set(t.deps) <= done]
            if not ready:
                raise ValueError("cyclic or missing dependency")
            done.update(t.id for t in ready)

    def emit(self, kind, **data):
        self.events.append({"time": time.time(), "event": kind, **data})

    def assign(self, capability, task_id=None):
        matches = sorted(a for a, caps in self.agents.items() if capability in caps)
        load = {a: sum(e["event"] == "START" and e.get("agent") == a
                       and self.state[e["task"]] == "RUNNING" for e in self.events) for a in matches}
        if not matches:
            raise ValueError("missing capability: " + capability)
        chosen = min(matches, key=lambda a: (load[a], a))
        self.emit("ROUTE", task=task_id, capability=capability,
                  candidates=[{"agent": a, "running": load[a]} for a in matches],
                  selected=chosen, reason="declared capability match; least running tasks; name tie-break")
        return chosen

    def run(self):
        with concurrent.futures.ThreadPoolExecutor(max_workers=self.max_workers) as pool:
            active = {}
            while any(s in {"PENDING", "RUNNING"} for s in self.state.values()):
                for tid, task in self.tasks.items():
                    if self.state[tid] != "PENDING":
                        continue
                    if any(self.state[d] in {"FAILED", "BLOCKED"} for d in task.deps):
                        self.state[tid] = "BLOCKED"
                        self.emit("BLOCKED", task=tid, dependencies=task.deps)
                    elif all(self.state[d] == "SUCCEEDED" for d in task.deps):
                        if task.capability is None:
                            agent = "application-runtime"
                            self.emit("ROUTE", task=tid, capability=None, candidates=[],
                                      selected=agent, reason="deterministic application aggregation; no LLM agent")
                        else:
                            try:
                                agent = self.assign(task.capability, tid)
                            except ValueError as exc:
                                self.state[tid] = "FAILED"
                                self.emit("FAILED", task=tid, error=str(exc))
                                continue
                        self.state[tid] = "RUNNING"
                        self.emit("START", task=tid, agent=agent, capability=task.capability, dependencies=task.deps)
                        active[pool.submit(task.fn, agent, dict(self.results))] = tid
                if active:
                    completed, _ = concurrent.futures.wait(active, return_when=concurrent.futures.FIRST_COMPLETED)
                    for future in completed:
                        tid = active.pop(future)
                        try:
                            self.results[tid] = future.result()
                            self.state[tid] = "SUCCEEDED"
                            self.emit("SUCCEEDED", task=tid)
                        except Exception as exc:
                            self.state[tid] = "FAILED"
                            self.emit("FAILED", task=tid, error=type(exc).__name__ + ": " + str(exc)[:600])
        return all(s == "SUCCEEDED" for s in self.state.values())


def ask(role, refs, context):
    raw = send_request(role + "_agent", LLMQuery(
        llms=[{"name": "qwen2.5:7b", "backend": "ollama"}], temperature=0, max_new_tokens=256,
        action_type="chat_with_json_output", message_return_type="json",
        response_format={"type": "json_object"},
        messages=[{"role": "user", "content":
            "Analyze this SYNTHETIC incident only. No tools, commands, or write actions. "
            "Causality is not proven. Return JSON only with role, evidence_refs, summary, decision. "
            "role must be " + role + "; evidence_refs must be " + json.dumps(refs) +
            "; decision must be analysis_only. Summary under 80 words. Explain evidence limits briefly. Input: " +
            json.dumps(context, ensure_ascii=False)}]), "http://127.0.0.1:8001")
    text = checked(raw).strip()
    if text.startswith("```"):
        text = "\n".join(text.splitlines()[1:-1])
    result = json.loads(text)
    if (result.get("role") != role or set(result.get("evidence_refs", [])) != set(refs)
            or result.get("decision") != "analysis_only" or not result.get("summary")):
        raise ValueError("role/evidence/output schema mismatch")
    return result


def main():
    messages = []
    tasks = []
    roles = [("disk", "capacity", "E1"), ("log", "logs", "E2"),
             ("service", "health", "E3"), ("safety", "policy", "E4")]
    for role, capability, evidence in roles:
        tasks.append(Task(role, capability, (),
                          lambda agent, results, e=evidence: ask(agent, [e], EVIDENCE[e])))
    for sender, recipient, capability, refs in [
            ("disk", "log", "logs", ["E1", "E2"]),
            ("log", "service", "health", ["E2", "E3"]),
            ("service", "safety", "policy", ["E3", "E4"])]:
        tid = sender + "_to_" + recipient

        def exchange(agent, results, s=sender, r=recipient, es=refs, task_id=tid):
            message_id = task_id + "_question"
            messages.append({"message_id": message_id, "task_id": task_id, "from_role": s,
                "to_role": r, "type": "question", "evidence_refs": es, "time": time.time(),
                "summary": results[s]["summary"]})
            reply = ask(agent, es, {"own": results[r], "peer": results[s],
                                    "evidence": {e: EVIDENCE[e] for e in es}})
            messages.append({"message_id": task_id + "_reply", "reply_to": message_id,
                "task_id": task_id, "from_role": r, "to_role": s, "type": "reply",
                "evidence_refs": es, "time": time.time(), "summary": reply["summary"]})
            return reply

        tasks.append(Task(tid, capability, (sender, recipient), exchange))
    dependencies = tuple(t.id for t in tasks)
    tasks.append(Task("summary", None, dependencies, lambda agent, results: {
        "mode": "analysis_only", "root_cause": "not_proven", "reports": results,
        "note": "Application aggregation; no write or remediation performed."}))
    runtime = Runtime(tasks)
    success = runtime.run()
    report = {"status": "passed" if success else "failed", "scope": "synthetic analysis prototype",
              "business_dag_owner": "Python application runtime", "kernel_scope": "real LLM syscalls",
              "states": runtime.state, "events": runtime.events, "messages": messages,
              "results": runtime.results, "model_calls_expected": 7, "bidirectional_pairs_expected": 3}
    (HERE / "runs" / "workflow.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"status": report["status"], "states": runtime.state, "messages": len(messages)}))
    return 0 if success else 2


if __name__ == "__main__":
    raise SystemExit(main())
