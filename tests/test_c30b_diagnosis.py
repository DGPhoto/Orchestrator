import sys
import unittest

from helpers import Env, write_json
from orchestrator.core.validation_progress import record_failure


class EvidenceTests(unittest.TestCase):
    def test_legacy_record_and_best_outside_recent_window(self):
        state = {'base': 'b', 'counters': {'validation_failures': 2}}
        result = {'command': 'check', 'exit': 1, 'log': 'old'}
        record_failure(state, [result], 'm')
        progress = state['validation_progress']
        self.assertEqual(progress['legacy_or_previous_count'], 2)
        del progress['best_log'], progress['recent_logs']
        self.assertEqual(record_failure(state, [result], 'm')[0], 2)
        for i in range(5):
            record_failure(state, [{'exit': 0}, dict(result, log=str(i))], 'm')
        self.assertEqual(progress['best_log']['log'], '0')
        self.assertEqual([x['log'] for x in progress['recent_logs']], ['2', '3', '4'])
        progress['diagnosis'] = 'old advice'
        record_failure(state, [result], 'new')
        self.assertNotIn('diagnosis', state['validation_progress'])


class DiagnosisTests(Env):
    def setup_failure(self, verdict):
        cfg = self.project()
        cfg['validation']['steps'] = [{'name': 'fail', 'command': [
            sys.executable, '-c', 'print("failure evidence"); raise SystemExit(1)']}]
        write_json(self.instance / 'project.json', cfg)
        self.set_scenario({'code': [{'write': {'src/a.txt': 'partial work'}, 'status': 'DONE'}],
                           'review': [{'verdict': verdict, 'report': 'reviewer feedback'}]})
        return self.service()

    def test_restart_pending_and_diagnosed_then_repeat(self):
        svc = self.setup_failure('CHANGES_REQUIRED')
        for _ in range(12):
            svc.tick()
            svc.reap()
            t = self.tstate(svc, 'T1')
            if t['step'] == 'review':
                break
        self.assertTrue(t['validation_progress']['diagnosis_pending'])
        self.assertFalse(svc.questions.items('open'))
        svc.release()
        svc = self.service(approve=False)
        svc.tick()
        t = self.tstate(svc, 'T1')
        self.assertEqual(t['counters']['validation_failures'], 0, t)
        self.assertIsNone(t['verdict'])
        self.assertFalse(svc.questions.items('open'))
        prompt, = self.prompts('review')
        self.assertIn('partial work', prompt)
        self.assertIn('failure evidence', prompt)
        for log in t['validation_progress']['recent_logs']:
            self.assertIn(log['log'].replace('\\', '\\\\'), prompt)
        svc.release()
        svc = self.service(approve=False)
        self.run_ticks(svc, 12)
        self.assertIn('reviewer feedback', self.prompts('code')[3])
        self.assertEqual(len(self.prompts('review')), 1)
        self.assertEqual(self.tstate(svc, 'T1')['counters']['validation_failure_total'], 6)
        self.assertEqual(len(svc.questions.open_for('T1')), 1)

        events = (self.instance / 'logs' / 'events.jsonl').read_text(encoding='utf-8')
        for event in ('validation_diagnosis_requested', 'validation_diagnosed', 'validation_stagnation'):
            self.assertEqual(events.count(event), 1)

    def test_fix_requires_fresh_gate(self):
        cfg = self.project()
        cfg['validation']['steps'] = [{'name': 'check', 'command': [
            sys.executable, '-c', 'from pathlib import Path; raise SystemExit(Path("src/a.txt").read_text() != "fixed")']}]
        write_json(self.instance / 'project.json', cfg)
        partial = {'write': {'src/a.txt': 'broken'}, 'status': 'DONE'}
        self.set_scenario({
            'code': [partial] * 3 + [{'write': {'src/a.txt': 'fixed'}, 'status': 'DONE'}],
            'review': [{'verdict': 'CHANGES_REQUIRED', 'report': 'repair the value'},
                       {'verdict': 'APPROVED'}]})
        svc = self.service()
        self.run_ticks(svc, 16)
        t = self.tstate(svc, 'T1')
        self.assertEqual(t['status'], 'DONE', t)
        self.assertNotIn('validation_progress', t)
        self.assertFalse(svc.questions.items('open'))
        diagnosis, gate = self.prompts('review')
        self.assertIn('broken', diagnosis)
        self.assertIn(t['candidate'], gate)
        self.assertIn('repair the value', self.prompts('code')[-1])

    def test_undiagnosable(self):
        svc = self.setup_failure('STOP')
        self.run_ticks(svc, 12)
        self.assertEqual(len(self.prompts('review')), 1)
        self.assertEqual(len(self.prompts('code')), 3)
        self.assertIn('reviewer feedback', str(svc.questions.open_for('T1')))
