import importlib.util
import tempfile
import unittest
from pathlib import Path

MODULE = Path(__file__).with_name("score_t3_runs.py")
spec = importlib.util.spec_from_file_location("score_t3_runs", MODULE)
score = importlib.util.module_from_spec(spec)
spec.loader.exec_module(score)


class T3RunScoring(unittest.TestCase):
    def test_failure_retry_schema_and_root_chain_are_separate(self):
        value = {
            "status": "failed", "started_at": 10, "finished_at": 14,
            "kernel_identity": {"code_sha256": "abc"},
            "agents": {"log": {"llm_calls": [
                {"task_id": "analysis", "validation_status": "REJECTED", "validation_error": "JSON schema mismatch"},
                {"task_id": "analysis", "validation_status": "VALID", "validation_error": None},
            ]}},
            "events": [{"event": "FAILED", "error": "retry exhausted"}],
            "final": {"fixture_root_cause_chain": {"status": "supported", "checks": {"mount": True, "enospc": True}}},
        }
        row = score.summarize(Path("live-workflow-test.json"), value)
        self.assertEqual(row["status"], "failed")
        self.assertEqual(row["model_calls"], 2)
        self.assertEqual(row["retry_count"], 1)
        self.assertEqual(row["schema_rejected_responses"], 1)
        self.assertEqual(row["duration_seconds"], 4)
        self.assertEqual(row["root_chain_status"], "supported")
        self.assertEqual(row["failure_reasons"], ["retry exhausted"])


if __name__ == "__main__":
    unittest.main()
