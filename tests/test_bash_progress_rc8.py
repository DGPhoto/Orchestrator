"""C30: complete Bash suite summaries are diagnostic progress, never a gate."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from helpers import Env, probe_bash, write_json
from orchestrator.core.validation import run_validation, validation_ok
from orchestrator.core.validation_progress import diagnostics, observe, record_failure, script_profile


class BashEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.profile = script_profile(['bash', 'tests/run.sh'], '.')
        self.task = {'base': 'base', 'counters': {'validation_failures': 0}}

    def fail(self, stdout, stderr='', *, complete=True):
        evidence = observe(self.profile, stdout, stderr, complete=complete)
        return record_failure(self.task, [{'name': 'suite', 'command': 'bash tests/run.sh',
                                           'exit': 1, 'progress': evidence}], 'mandate')

    def test_strict_progress_beyond_eight_failures(self):
        for n in range(10, 0, -1):
            summary = f'== {50-n} OK, {n} FAIL\n'
            result = self.fail('', summary)
            self.assertEqual(result[0], 1 if n == 10 else 0)
        self.assertEqual(self.task['validation_progress']['attempts'], 10)
        self.assertEqual(self.task['counters']['validation_failure_total'], 10)

    def test_high_water_survives_restart_and_oscillation(self):
        self.fail('== 40 OK, 10 FAIL')
        self.assertEqual(self.fail('== 44 OK, 6 FAIL')[0], 0)
        self.task = json.loads(json.dumps(self.task))
        for count, failed in enumerate((7, 6, 8), 1):
            self.assertEqual(self.fail(f'== {50-failed} OK, {failed} FAIL')[0], count)

    def test_summary_requires_unambiguous_complete_evidence(self):
        summary = '\x1b[31m== 48 OK, 2 FAIL ==\x1b[0m\r\n'
        self.assertEqual(diagnostics('bash_summary', summary, summary),
                         {'kind': 'bash_summary', 'passed': 48, 'failed': 2, 'total': 50})
        for stdout, stderr in ((summary*2, ''), (summary, '== 49 OK, 1 FAIL'),
                               ('== 49 OK,', '1 FAIL'), ('== 50 OK, 0 FAIL', ''),
                               ('not a suite: == 49 OK, 1 FAIL', ''), ('== 49 OK, 1 FAIL extra', '')):
            with self.subTest(stdout=stdout, stderr=stderr):
                self.assertIsNone(diagnostics('bash_summary', stdout, stderr))
        self.assertNotIn('metric', observe(self.profile, summary, '', complete=False))
        self.assertIsNone(observe(script_profile(['python', 'other.py'], '.'), summary, '')['metric'])

    def test_dropping_tests_does_not_count_as_progress(self):
        self.fail('== 40 OK, 10 FAIL')
        self.assertEqual(self.fail('== 40 OK, 9 FAIL')[0], 2)
        self.assertEqual(self.fail('== 41 OK, 8 FAIL')[0], 3)

    def test_failed_validation_stays_failed_and_timeout_earns_no_metric(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            cfg = {'steps': [{'name': 'suite', 'command': ['bash', 'tests/run.sh']}]}
            r = SimpleNamespace(stdout='', stderr='== 48 OK, 2 FAIL', returncode=1,
                                timed_out=False, cancelled=False, stdout_path=root/'suite.log')
            with patch('orchestrator.core.validation.run_process', return_value=r):
                results, steps = run_validation(cfg, root, root/'logs', {})
                self.assertFalse(validation_ok(results, steps))
                self.assertEqual(results[0]['progress']['metric']['failed'], 2)
                r.timed_out = True
                results, steps = run_validation(cfg, root, root/'logs', {})
                self.assertFalse(validation_ok(results, steps))
                self.assertNotIn('metric', results[0]['progress'])


@unittest.skipUnless(probe_bash(), 'Bash assente o sonda fallita (espansione $(...) e file relativo alla cwd)')
class BashPipelineTests(Env):
    def test_more_than_eight_progressive_failures_then_all_gates(self):
        cfg = self.project()
        cfg['validation']['steps'] = [{'name': 'suite', 'command': ['bash', '-c',
            'n=$(cat src/a.txt); printf "== %s OK, %s FAIL\\n" "$((10-n))" "$n" >&2; test "$n" = 0']}]
        write_json(self.instance / 'project.json', cfg)
        self.set_scenario({'code': [{'write': {'src/a.txt': str(n)}, 'status': 'DONE'} for n in range(10, -1, -1)],
                           'review': [{'verdict': 'APPROVED'}]})
        svc = self.service()
        self.run_ticks(svc, 12)
        svc.release()
        svc = self.service(approve=False)
        self.run_ticks(svc, 40)
        t = self.tstate(svc, 'T1')
        self.assertEqual(t['status'], 'DONE', t)
        self.assertEqual(t['counters']['validation_failure_total'], 10)
        self.assertEqual(t['counters']['validation_failures'], 0)
        self.assertEqual(len(self.prompts('code')), 11)
        self.assertEqual(len(self.prompts('review')), 1)


if __name__ == '__main__':
    unittest.main()
