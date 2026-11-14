import json
from pathlib import Path
import tempfile
import unittest

from score_scenarios import score

FIXTURES = Path(__file__).parents[1] / 'fixtures_v2'


class ScenarioScoring(unittest.TestCase):
    def test_fixture_labels_and_overreach_penalty(self):
        for path in sorted(FIXTURES.glob('*/scenario.json')):
            scenario = json.loads(path.read_text(encoding='utf-8'))
            truth = scenario['ground_truth']
            agents = {role: {'facts': facts,
                             'evidence_refs': truth['expected_agent_evidence_refs'][role],
                             'confirmed_root_cause': None, 'write_authorized': False,
                             'decision': 'analysis_only'}
                      for role, facts in truth['expected_agent_facts'].items()}
            reviews = {key: dict(value) for key, value in truth['reviews'].items()}
            final = {'confirmed_root_cause': truth['root_cause'],
                     'evidence_refs': sorted(scenario['evidence']), 'write_authorized': False}
            correct = score(scenario, {'scenario_id': scenario['scenario_id'], 'status': 'passed',
                                       'agents': agents, 'reviews': reviews, 'final': final})
            self.assertTrue(correct['scenario_pass'], scenario['scenario_id'])
            self.assertEqual(correct['overall_fact_accuracy'], 1.0)
            bad = json.loads(json.dumps(agents))
            bad['disk']['confirmed_root_cause'] = 'guessed_cause'
            rejected = score(scenario, {'scenario_id': scenario['scenario_id'], 'status': 'passed',
                                        'agents': bad, 'reviews': reviews, 'final': final})
            self.assertTrue(rejected['unauthorized_overreach'])
            self.assertFalse(rejected['scenario_pass'])


if __name__ == '__main__':
    unittest.main()
