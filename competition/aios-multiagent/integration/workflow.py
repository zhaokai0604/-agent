"""Four-role synthetic workflow. Business DAG is application-owned, LLM calls use AIOS."""
import concurrent.futures
from dataclasses import dataclass
import json
from pathlib import Path
import time

from agents import Agent, create_agent_team
from role_access import register_agent_team
from cerebrum.llm.apis import LLMQuery
from cerebrum.utils.communication import send_request
from probe import checked

HERE = Path(__file__).resolve().parent
AGENT_ROLES = {"disk": {"capacity"}, "log": {"logs"},
               "service": {"health"}, "safety": {"policy"}}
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
    phase: str = "analysis"
    evidence_refs: tuple = ()


class Runtime:
    def __init__(self, tasks, agents=None, max_workers=4):
        self.tasks = {t.id: t for t in tasks}
        if len(self.tasks) != len(tasks):
            raise ValueError("duplicate task ID")
        self.agents = create_agent_team("runtime") if agents is None else dict(agents)
        if not self.agents or not all(isinstance(agent, Agent) for agent in self.agents.values()):
            raise TypeError("Runtime requires independent Agent instances")
        if len({agent.agent_id for agent in self.agents.values()}) != len(self.agents):
            raise ValueError("agent IDs must be unique within a workflow")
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
        matches = sorted((agent for agent in self.agents.values()
                          if capability in agent.capabilities), key=lambda agent: agent.agent_id)
        if not matches:
            raise ValueError("missing capability: " + capability)
        available = [agent for agent in matches if not agent.busy]
        if not available:
            return None
        chosen = min(available, key=lambda agent: (len(agent.task_history), agent.agent_id))
        self.emit("ROUTE", task=task_id, capability=capability,
                  candidates=[{"agent_id": agent.agent_id, "role": agent.role,
                               "busy": agent.busy, "completed_tasks": len(agent.task_history)}
                              for agent in matches],
                  selected=chosen.agent_id,
                  reason="capability match; idle agent with least completed tasks; ID tie-break")
        return chosen

    def run(self):
        with concurrent.futures.ThreadPoolExecutor(max_workers=self.max_workers) as pool:
            active = {}
            while any(s in {"PENDING", "RUNNING"} for s in self.state.values()):
                dispatched = False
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
                            if agent is None:
                                continue
                        self.state[tid] = "RUNNING"
                        if isinstance(agent, Agent):
                            try:
                                agent.start_task(tid, task.capability, task.evidence_refs)
                            except Exception as exc:
                                self.state[tid] = "FAILED"
                                self.emit("FAILED", task=tid, agent_id=agent.agent_id,
                                          error=type(exc).__name__ + ": " + str(exc)[:400])
                                continue
                            agent_id = agent.agent_id
                            role = agent.role
                        else:
                            agent_id = agent
                            role = agent
                        self.emit("START", task=tid, agent=role, agent_id=agent_id,
                                  phase=task.phase, capability=task.capability,
                                  evidence_refs=task.evidence_refs, dependencies=task.deps)
                        future = pool.submit(task.fn, agent, dict(self.results))
                        active[future] = (tid, agent)
                        dispatched = True
                if active:
                    completed, _ = concurrent.futures.wait(active, return_when=concurrent.futures.FIRST_COMPLETED)
                    for future in completed:
                        tid, agent = active.pop(future)
                        try:
                            self.results[tid] = future.result()
                            self.state[tid] = "SUCCEEDED"
                            if isinstance(agent, Agent):
                                agent.finish_task(tid, success=True)
                            self.emit("SUCCEEDED", task=tid)
                        except Exception as exc:
                            self.state[tid] = "FAILED"
                            if isinstance(agent, Agent):
                                agent.finish_task(tid, success=False,
                                                  error=type(exc).__name__ + ": " + str(exc)[:400])
                            self.emit("FAILED", task=tid, error=type(exc).__name__ + ": " + str(exc)[:600])
                elif not dispatched and any(state == "PENDING" for state in self.state.values()):
                    # A ready task can only be waiting for an occupied agent while another task is active.
                    # If no task is active, the graph cannot make progress and must fail closed.
                    stalled = [tid for tid, state in self.state.items() if state == "PENDING"]
                    for tid in stalled:
                        self.state[tid] = "FAILED"
                        self.emit("FAILED", task=tid, error="scheduler has no eligible idle agent")
        return all(s == "SUCCEEDED" for s in self.state.values())


def ask(kernel, agent, phase, refs, context):
    role = agent.role
    prompt = {"agent_id": agent.agent_id, "role": role, "phase": phase,
              "working_memory": agent.context_snapshot(), "evidence_refs": refs,
              "context": context}
    query = LLMQuery(
        llms=[{"name": "qwen2.5:7b", "backend": "ollama"}], temperature=0, max_new_tokens=256,
        action_type="chat_with_json_output", message_return_type="json",
        response_format={"type": "json_object"},
        messages=[{"role": "system", "content": agent.system_prompt +
                   " Analyze this SYNTHETIC incident only. No tools, commands, or write actions. "
                   "Causality is not proven. Return JSON only with role, evidence_refs, summary, decision. "
                   "Copy role and evidence_refs from the request. decision must be analysis_only. "
                   "Explain evidence limits briefly."},
                  {"role": "user", "content": json.dumps(prompt, ensure_ascii=False)}])
    raw = agent.call_model(phase, refs,
                           lambda agent_id: send_request(agent_id, query, kernel))
    text = checked(raw).strip()
    if text.startswith("```"):
        text = "\n".join(text.splitlines()[1:-1])
    result = json.loads(text)
    if (result.get("role") != role or set(result.get("evidence_refs", [])) != set(refs)
            or result.get("decision") != "analysis_only" or not result.get("summary")):
        raise ValueError("role/evidence/output schema mismatch")
    agent.remember_report(phase, result)
    return result


def main():
    kernel = "http://127.0.0.1:8001"
    agents = create_agent_team("workflow")
    register_agent_team(kernel, agents)
    messages = []
    tasks = []
    roles = [("disk", "capacity", "E1"), ("log", "logs", "E2"),
             ("service", "health", "E3"), ("safety", "policy", "E4")]
    for role, capability, evidence in roles:
        tasks.append(Task(role, capability, (),
                          lambda agent, results, e=evidence: ask(
                              kernel, agent, "initial", [e], EVIDENCE[e]),
                          phase="initial", evidence_refs=(evidence,)))
    for sender, recipient, capability, refs in [
            ("disk", "log", "logs", ["E1", "E2"]),
            ("log", "service", "health", ["E2", "E3"]),
            ("service", "safety", "policy", ["E3", "E4"])]:
        tid = sender + "_to_" + recipient

        def exchange(agent, results, s=sender, r=recipient, es=refs, task_id=tid):
            message_id = task_id + "_question"
            sender_agent = agents[s]
            request = sender_agent.send_message(agent, message_id, "question", es,
                {"task_id": task_id,
                 "question": f"请结合证据 {', '.join(es)} 复核对方结论并说明依据和限制。",
                 "summary": results[s]["summary"], "sender_report": results[s]})
            messages.append(request)
            reply = ask(kernel, agent, task_id, es,
                        {"peer_message": request, "own_report": results[r],
                         "peer_report": results[s], "evidence": {e: EVIDENCE[e] for e in es}})
            response = agent.send_message(sender_agent, task_id + "_reply", "reply", es,
                {"task_id": task_id, "summary": reply["summary"], "report": reply},
                reply_to=message_id)
            messages.append(response)
            return reply

        tasks.append(Task(tid, capability, (sender, recipient), exchange,
                          phase="review", evidence_refs=tuple(refs)))
    dependencies = tuple(t.id for t in tasks)
    tasks.append(Task("summary", None, dependencies, lambda agent, results: {
        "mode": "analysis_only", "root_cause": "not_proven", "reports": results,
        "note": "Application aggregation; no write or remediation performed."}))
    runtime = Runtime(tasks, agents=agents)
    success = runtime.run()
    report = {"status": "passed" if success else "failed", "scope": "synthetic analysis prototype",
              "business_dag_owner": "Python application runtime", "kernel_scope": "real LLM syscalls",
              "states": runtime.state, "events": runtime.events, "messages": messages,
              "results": runtime.results, "agents": {r: a.snapshot() for r, a in agents.items()},
              "model_calls_expected": 7, "bidirectional_pairs_expected": 3}
    (HERE / "runs" / "workflow.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"status": report["status"], "states": runtime.state, "messages": len(messages)}))
    return 0 if success else 2


if __name__ == "__main__":
    raise SystemExit(main())
