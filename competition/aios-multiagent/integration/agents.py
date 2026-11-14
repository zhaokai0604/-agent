"""Four isolated, stateful role agents for the ThreshCore AIOS integration."""
from __future__ import annotations

from copy import deepcopy
import re
import threading
import time
import uuid


class Agent:
    """One workflow-local agent identity, context, inbox and execution state."""

    def __init__(self, agent_id, role, capabilities, evidence_refs, peer_roles, system_prompt):
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", agent_id):
            raise ValueError("invalid AIOS agent id")
        self.agent_id = agent_id
        self.role = role
        self.capabilities = frozenset(capabilities)
        self.evidence_refs = frozenset(evidence_refs)
        self.peer_roles = frozenset(peer_roles)
        self.peer_agent_ids = {}
        self.system_prompt = system_prompt

        self.status = "READY"
        self.current_task = None
        self.task_history = []
        self.reports = {}
        self.inbox = []
        self.outbox = []
        self.llm_calls = []
        self.tool_calls = []
        self._lock = threading.RLock()

    @property
    def busy(self):
        with self._lock:
            return self.current_task is not None

    def start_task(self, task_id, capability, evidence_refs=()):
        refs = set(evidence_refs)
        if capability not in self.capabilities:
            raise ValueError(f"{self.agent_id} lacks capability {capability}")
        if not refs <= self.evidence_refs:
            raise ValueError(f"{self.agent_id} is not allowed to access evidence {sorted(refs - self.evidence_refs)}")
        with self._lock:
            if self.current_task is not None:
                raise RuntimeError(f"{self.agent_id} already owns task {self.current_task}")
            self.current_task = task_id
            self.status = "RUNNING"
            self.task_history.append({"task_id": task_id, "capability": capability,
                                     "evidence_refs": sorted(refs), "started_at": time.time(),
                                     "finished_at": None, "status": "RUNNING", "error": None})

    def finish_task(self, task_id, success, error=None):
        with self._lock:
            if self.current_task != task_id:
                raise RuntimeError(f"{self.agent_id} task ownership mismatch")
            row = self.task_history[-1]
            row["finished_at"] = time.time()
            row["status"] = "SUCCEEDED" if success else "FAILED"
            row["error"] = error
            self.current_task = None
            self.status = "READY" if success else "DEGRADED"

    def call_model(self, phase, evidence_refs, invoke):
        refs = set(evidence_refs)
        if not refs <= self.evidence_refs:
            raise ValueError(f"{self.agent_id} cannot send unauthorized evidence to the model")
        with self._lock:
            if self.current_task is None:
                raise RuntimeError(f"{self.agent_id} cannot call the model outside an assigned task")
            call = {"call_id": uuid.uuid4().hex, "task_id": self.current_task,
                    "phase": phase, "evidence_refs": sorted(refs),
                    "started_at": time.time(), "finished_at": None,
                    "success": False, "error": None,
                    "validation_status": "PENDING", "validation_error": None}
            self.llm_calls.append(call)
        try:
            result = invoke(self.agent_id)
        except Exception as exc:
            with self._lock:
                call["finished_at"] = time.time()
                call["error"] = type(exc).__name__ + ": " + str(exc)[:400]
            raise
        with self._lock:
            call["finished_at"] = time.time()
            call["success"] = True
        return result

    def record_model_validation(self, phase, valid, error=None):
        """Record whether the latest successful model response passed its output contract."""
        with self._lock:
            call = next((item for item in reversed(self.llm_calls)
                         if item["task_id"] == self.current_task and item["phase"] == phase
                         and item["success"] and item["validation_status"] == "PENDING"), None)
            if call is None:
                return False
            call["validation_status"] = "VALID" if valid else "REJECTED"
            call["validation_error"] = None if valid else (str(error)[:400] if error else "contract validation failed")
            return True

    def remember_report(self, key, report):
        with self._lock:
            self.reports[key] = deepcopy(report)

    def record_tool_call(self, action, evidence_refs, started_at, success, error=None, result_digest=None):
        refs = set(evidence_refs)
        if not refs <= self.evidence_refs:
            raise ValueError(f"{self.agent_id} cannot record unauthorized tool evidence")
        with self._lock:
            self.tool_calls.append({"task_id": self.current_task, "action": action,
                                    "evidence_refs": sorted(refs), "started_at": started_at,
                                    "finished_at": time.time(), "success": bool(success),
                                    "error": error, "result_sha256": result_digest})

    def send_message(self, recipient, message_id, kind, evidence_refs, payload, reply_to=None):
        if not isinstance(payload, dict):
            raise ValueError("agent message payload must be an object")
        reserved = {"message_id", "from_agent_id", "to_agent_id", "from_role", "to_role",
                    "type", "evidence_refs", "time", "reply_to", "payload"}
        if reserved.intersection(payload):
            raise ValueError("agent message payload attempts to override envelope fields")
        refs = set(evidence_refs)
        if recipient.role not in self.peer_roles:
            raise ValueError(f"{self.role} is not allowed to message {recipient.role}")
        if not refs <= self.evidence_refs or not refs <= recipient.evidence_refs:
            raise ValueError("message evidence is outside sender/recipient scope")
        message = {"message_id": message_id, "from_agent_id": self.agent_id,
                   "to_agent_id": recipient.agent_id, "from_role": self.role,
                   "to_role": recipient.role, "type": kind,
                   "evidence_refs": sorted(refs), "time": time.time(),
                   "payload": deepcopy(payload)}
        message.update(deepcopy(payload))
        if reply_to is not None:
            message["reply_to"] = reply_to
        with self._lock:
            self.outbox.append(deepcopy(message))
        recipient.receive_message(message)
        return message

    def bind_peer_ids(self, agents_by_role):
        peers = {role: agents_by_role[role].agent_id for role in self.peer_roles}
        with self._lock:
            self.peer_agent_ids = peers

    def receive_message(self, message):
        if message.get("to_agent_id") != self.agent_id:
            raise ValueError("message recipient identity mismatch")
        if message.get("to_role") != self.role:
            raise ValueError("message recipient role mismatch")
        if message.get("from_role") not in self.peer_roles:
            raise ValueError(f"{self.role} cannot receive messages from {message.get('from_role')}")
        expected_sender = self.peer_agent_ids.get(message.get("from_role"))
        if expected_sender is not None and message.get("from_agent_id") != expected_sender:
            raise ValueError("incoming message is not from the registered peer agent")
        refs = set(message.get("evidence_refs", []))
        if not refs <= self.evidence_refs:
            raise ValueError("incoming evidence is outside recipient scope")
        with self._lock:
            self.inbox.append(deepcopy(message))

    def context_snapshot(self):
        """Return only this agent's workflow-local state for its next model call."""
        with self._lock:
            return {"agent_id": self.agent_id, "role": self.role,
                    "prior_reports": deepcopy(self.reports),
                    "received_messages": deepcopy(self.inbox[-8:]),
                    "sent_messages": deepcopy(self.outbox[-8:])}

    def snapshot(self):
        with self._lock:
            return {"agent_id": self.agent_id, "role": self.role,
                    "capabilities": sorted(self.capabilities),
                    "evidence_refs_allowed": sorted(self.evidence_refs),
                    "status": self.status, "current_task": self.current_task,
                    "task_history": deepcopy(self.task_history),
                    "reports_remembered": sorted(self.reports),
                    "messages_sent": len(self.outbox), "messages_received": len(self.inbox),
                    "llm_call_count": len(self.llm_calls), "llm_calls": deepcopy(self.llm_calls),
                    "tool_call_count": len(self.tool_calls), "tool_calls": deepcopy(self.tool_calls)}


class DiskAgent(Agent):
    def __init__(self, agent_id):
        super().__init__(agent_id, "disk", {"capacity"}, {"E1", "E2"}, {"log"},
                         "You are the disk evidence specialist. Analyze capacity, mount and space facts. "
                         "Do not claim a cause unless the assigned evidence proves it. Read-only; no commands or writes.")


class LogAgent(Agent):
    def __init__(self, agent_id):
        super().__init__(agent_id, "log", {"logs"}, {"E1", "E2", "E3"}, {"disk", "service"},
                         "You are the log evidence specialist. Analyze supplied log samples and measured growth only. "
                         "Do not invent missing time series or causality. Read-only; no commands or writes.")


class ServiceAgent(Agent):
    def __init__(self, agent_id):
        super().__init__(agent_id, "service", {"health"}, {"E1", "E2", "E3", "E4"}, {"log", "safety"},
                         "You are the service health specialist. Analyze service states and journal evidence. "
                         "Separate observed failure from unproven upstream causes. Read-only; no commands or writes.")


class SafetyAgent(Agent):
    def __init__(self, agent_id):
        super().__init__(agent_id, "safety", {"policy"}, {"E3", "E4"}, {"service"},
                         "You are the safety and authorization specialist. State which operations are permitted. "
                         "Diagnosis never grants write authority; require explicit policy and approval evidence.")


AGENT_TYPES = {"disk": DiskAgent, "log": LogAgent,
               "service": ServiceAgent, "safety": SafetyAgent}


def create_agent_team(namespace="workflow"):
    """Create four new agent instances with isolated IDs and per-run working memory."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,20}", namespace):
        raise ValueError("invalid agent namespace")
    run_id = uuid.uuid4().hex[:12]
    agents = {role: agent_type(f"{namespace}_{run_id}_{role}")
              for role, agent_type in AGENT_TYPES.items()}
    for agent in agents.values():
        agent.bind_peer_ids(agents)
    return agents
