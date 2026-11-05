import unittest
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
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


if __name__ == "__main__":
    unittest.main()
