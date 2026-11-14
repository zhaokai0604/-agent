import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from aggregate_runs import flatten, groups


class EvidenceAggregation(unittest.TestCase):
    def extract(self, value, name='live-workflow-unit.json', sha='a'):
        return list(flatten(Path(name), sha, value))

    def test_legacy_unknown_counters_and_schema_failure_remain_visible(self):
        row = self.extract({'status': 'failed', 'started_at': 1, 'finished_at': 2,
                            'events': [{'event': 'FAILED', 'error': 'ValueError: role/decision schema mismatch'}]})[0]
        self.assertIsNone(row['model_calls_actual'])
        self.assertIsNone(row['retries'])
        self.assertIsNone(row['schema_errors'])
        self.assertEqual(row['schema_errors_observed'], 1)
        self.assertFalse(row['passed'])

    def test_retry_ledger_does_not_confuse_semantic_rejection_with_schema(self):
        calls = [{'task_id': 'initial', 'validation_status': 'REJECTED', 'validation_error': 'role mismatch'},
                 {'task_id': 'initial', 'validation_status': 'VALID'},
                 {'task_id': 'review', 'validation_status': 'REJECTED', 'validation_error': 'unsupported causal conclusion'}]
        row = self.extract({'status': 'failed', 'agents': {'disk': {'llm_calls': calls}}})[0]
        self.assertEqual(row['model_calls_actual'], 3)
        self.assertEqual(row['retries'], 1)
        self.assertEqual(row['schema_errors'], 1)

    def test_same_kernel_does_not_prove_same_workflow_version(self):
        value = {'status': 'passed', 'kernel_identity': {'code_sha256': 'same-kernel'}}
        a = self.extract(value, sha='a')[0]
        b = self.extract(value, sha='b')[0]
        self.assertFalse(a['code_version_verified'])
        self.assertEqual(len(groups([a, b])), 2)

    def test_warmup_and_failures_are_retained_and_not_pooled(self):
        value = {'warmup': {'1': {'status': 'failed', 'duration_seconds': 50}},
                 'pairs': [{'1': {'status': 'passed', 'duration_seconds': 10}},
                           {'1': {'status': 'failed', 'duration_seconds': 30}}]}
        rows = self.extract(value, 'fixture-eval-unit.json')
        self.assertEqual(len(rows), 3)
        measured = next(g for g in groups(rows) if g['phase'] == 'measurement')
        self.assertEqual(measured['pass_rate'], .5)
        self.assertEqual(measured['median_seconds'], 20)
        self.assertEqual(measured['p90_seconds'], 30)

    def test_cli_keeps_malformed_file_in_denominator_and_preserves_sources(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)/'source'
            root.mkdir()
            bad = root/'live-workflow-bad.json'
            bad.write_bytes(b'{invalid')
            before = hashlib.sha256(bad.read_bytes()).hexdigest()
            out = Path(td)/'output'
            result = subprocess.run([sys.executable, str(Path(__file__).with_name('aggregate_runs.py')),
                                     '--input-root', str(root), '--output-dir', str(out)], capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            data = json.loads((out/'aggregate.json').read_text(encoding='utf-8'))
            self.assertEqual(data['rows'][0]['status'], 'parse_error')
            self.assertFalse(data['rows'][0]['passed'])
            self.assertEqual(before, hashlib.sha256(bad.read_bytes()).hexdigest())
            rerun = subprocess.run([sys.executable, str(Path(__file__).with_name('aggregate_runs.py')),
                                    '--input-root', str(root), '--output-dir', str(out)], capture_output=True)
            self.assertNotEqual(rerun.returncode, 0)


if __name__ == '__main__':
    unittest.main()
