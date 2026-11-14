import unittest
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from agents import create_agent_team
from workflow import Runtime, Task
from adapter.client import AdapterConfig, AdapterError, ThreshCoreClient


class RuntimeContracts(unittest.TestCase):
    def test_failure_blocks_successor_and_keeps_independent_task(self):
        def fail(agent, results):
            raise RuntimeError("injected failure")
        runtime = Runtime([Task("a", "capacity", (), fail),
                           Task("b", "logs", ("a",), lambda a, r: self.fail("must not run")),
                           Task("c", "health", (), lambda a, r: "independent")])
        self.assertFalse(runtime.run())
        self.assertEqual(runtime.state, {"a": "FAILED", "b": "BLOCKED", "c": "SUCCEEDED"})

    def test_dependency_result_available_before_successor(self):
        runtime = Runtime([Task("a", "capacity", (), lambda a, r: 42),
                           Task("b", "logs", ("a",), lambda a, r: r["a"] + 1)])
        self.assertTrue(runtime.run())
        self.assertEqual(runtime.results["b"], 43)

    def test_cycle_and_unknown_dependency_rejected(self):
        for deps in [("a",), ("missing",)]:
            with self.assertRaises(ValueError):
                Runtime([Task("a", "capacity", deps, None)])

    def test_unknown_capability_fails(self):
        runtime = Runtime([Task("a", "shell", (), lambda a, r: None)])
        self.assertFalse(runtime.run())

    def test_write_permission_not_promoted_to_read(self):
        with self.assertRaises(AdapterError):
            ThreshCoreClient._require_permission({"operationPermissions": {"delete": "WRITE_REQUESTED"}},
                                                "delete", {"operation": "delete"}, "READ_ONLY")

    def test_remote_plaintext_is_rejected(self):
        with self.assertRaises(AdapterError):
            AdapterConfig("http://172.23.0.1:8088/award-log")

    def test_four_agent_instances_have_unique_ids_and_private_memory(self):
        agents = create_agent_team("unit")
        self.assertEqual(set(agents), {"disk", "log", "service", "safety"})
        self.assertEqual(len({agent.agent_id for agent in agents.values()}), 4)
        agents["disk"].remember_report("initial", {"summary": "disk-only evidence"})
        self.assertEqual(agents["disk"].context_snapshot()["prior_reports"]["initial"]["summary"],
                         "disk-only evidence")
        self.assertEqual(agents["log"].context_snapshot()["prior_reports"], {})

    def test_peer_question_and_reply_are_bound_to_agent_ids(self):
        agents = create_agent_team("unit")
        disk, log = agents["disk"], agents["log"]
        question = disk.send_message(log, "q-1", "question", ["E1", "E2"], {"question": "compare evidence"})
        reply = log.send_message(disk, "r-1", "reply", ["E1", "E2"], {"answer": "reviewed"}, reply_to="q-1")
        self.assertEqual(question["to_agent_id"], log.agent_id)
        self.assertEqual(reply["from_agent_id"], log.agent_id)
        self.assertEqual(reply["reply_to"], question["message_id"])
        self.assertEqual(len(disk.inbox), 1)
        self.assertEqual(len(log.inbox), 1)

    def test_agent_enforces_peer_and_evidence_boundaries(self):
        agents = create_agent_team("unit")
        with self.assertRaises(ValueError):
            agents["disk"].send_message(agents["service"], "bad-peer", "question", ["E1"], {})
        with self.assertRaises(ValueError):
            agents["safety"].receive_message({"to_agent_id": agents["safety"].agent_id,
                "from_role": "service", "evidence_refs": ["E1"]})

    def test_runtime_executes_task_on_agent_instance_and_records_identity(self):
        agents = create_agent_team("unit")
        runtime = Runtime([Task("disk", "capacity", (),
                                lambda agent, _results: {"agent_id": agent.agent_id},
                                phase="initial", evidence_refs=("E1",))], agents=agents)
        self.assertTrue(runtime.run())
        self.assertEqual(runtime.results["disk"]["agent_id"], agents["disk"].agent_id)
        start = next(event for event in runtime.events if event["event"] == "START")
        self.assertEqual(start["agent_id"], agents["disk"].agent_id)
        self.assertEqual(agents["disk"].snapshot()["task_history"][0]["status"], "SUCCEEDED")

    def test_agent_records_model_output_validation_separately_from_transport(self):
        agent = create_agent_team("unit")["disk"]
        agent.start_task("disk", "capacity", ["E1"])
        self.assertEqual(agent.call_model("initial", ["E1"], lambda agent_id: agent_id), agent.agent_id)
        self.assertTrue(agent.record_model_validation("initial", False, "role mismatch"))
        call = agent.snapshot()["llm_calls"][0]
        self.assertTrue(call["success"])
        self.assertEqual(call["validation_status"], "REJECTED")
        self.assertEqual(call["validation_error"], "role mismatch")
        agent.finish_task("disk", success=False, error="fixture test")


if __name__ == "__main__":
    unittest.main()
