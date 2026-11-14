import importlib.util
import unittest
from pathlib import Path

MODULE=Path(__file__).with_name('t5_statistics.py')
spec=importlib.util.spec_from_file_location('t5_statistics',MODULE)
stats=importlib.util.module_from_spec(spec);spec.loader.exec_module(stats)


class T5StatisticsTest(unittest.TestCase):
    def test_failed_attempt_remains_in_pass_and_timing_denominators(self):
        rows=[{'status':'passed','scenario_pass':True,'duration_seconds':10,'model_calls_actual':8,
               'retry_count':1,'schema_rejected_responses':1,'live_tool_calls_actual':4,
               'live_tool_evidence':{r:{'status':'passed'} for r in ('disk','log','service','safety')}},
              {'status':'failed','scenario_pass':False,'duration_seconds':20,'model_calls_actual':7,
               'retry_count':0,'schema_rejected_responses':0,'live_tool_calls_actual':4,
               'live_tool_evidence':{r:{'status':'passed'} for r in ('disk','log','service','safety')}}]
        result=stats.group_stats(rows,10)
        self.assertEqual(result['attempts'],2)
        self.assertEqual(result['passed'],1)
        self.assertEqual(result['median_seconds'],15)
        self.assertEqual(result['live_tool_calls_successful'],8)
        self.assertEqual(result['schema_rejected_responses'],1)

    def test_paired_bootstrap_uses_same_trial_indices(self):
        left=[{'trial_index':i,'duration_seconds':10.0} for i in range(1,11)]
        right=[{'trial_index':i,'duration_seconds':8.0} for i in range(1,11)]
        result=stats.paired_bootstrap_r(left,right,100,seed=2)
        self.assertAlmostEqual(result['r'],.2)
        self.assertAlmostEqual(result['ci95'][0],.2)
        self.assertAlmostEqual(result['ci95'][1],.2)
        self.assertEqual(len(result['paired_trials']),10)


if __name__=='__main__':
    unittest.main()
