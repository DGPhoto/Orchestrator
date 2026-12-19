"""C52 — ritorno allo sviluppo tramite il canale di controllo firmato."""
import json
from unittest.mock import patch

from helpers import Env
from orchestrator import cli
from orchestrator.core.state import new_task_state


class Redevelop(Env):
    def request(self, svc, who='op', reason='nuovo mandato'):
        return self.control(svc, 'task-redevelop', who=who, task='T1', reason=reason)

    def test_cli(self):
        with patch.object(cli, 'send') as send:
            cli.main(['--instance', str(self.instance), 'task', 'redevelop', 'T1',
                      '--as', 'op', '--reason', 'nuovo mandato'])
        send.assert_called_once_with(self.instance, 'task-redevelop', 'op',
                                     {'task': 'T1', 'reason': 'nuovo mandato'})

    def test_operator_only_reason_audit_and_legacy_replay(self):
        svc = self.service()
        svc.config.data['governance']['humans']['op']['roles'] = ['operator']
        old = new_task_state('T1')
        old.update(step='review', candidate='abc', expected_head='abc', verdict='APPROVED',
                   validation_ok=True, validation=[{'ok': True}], last_review='abc')
        svc.store.save_task(old)
        self.assertFalse(self.request(svc, who='po')['ok'])
        self.assertFalse(self.request(svc, reason='  ')['ok'])
        self.assertEqual(self.tstate(svc, 'T1'), old)
        self.assertTrue(self.request(svc)['ok'])
        state = self.tstate(svc, 'T1')
        self.assertEqual(state['step'], 'develop')
        self.assertEqual(state['expected_head'], 'abc')
        for field in ('candidate', 'verdict', 'last_review', 'validation', 'validation_ok'):
            self.assertFalse(state[field])
        self.assertTrue(self.request(svc)['ok'])
        self.assertEqual(self.tstate(svc, 'T1'), state)
        events = (self.instance / 'logs' / 'events.jsonl').read_text(encoding='utf-8')
        audit = [line for line in events.splitlines() if json.loads(line).get('event') == 'operator_command']
        self.assertTrue(any(all(v in line for v in ('task-redevelop', 'op', 'T1', 'nuovo mandato'))
                            for line in audit))
        self.assertTrue(any('po' in line and 'non autorizzato' in line for line in audit))

    def test_publish_deferred_then_develop_before_validation(self):
        svc = self.service()
        svc.tick()
        self.assertTrue(self.request(svc)['deferred'])
        self.assertIn('T1', svc._held)
        svc.tick()
        self.assertEqual(len(self.prompts('code')), 2)
        self.assertIn('nuovo mandato', self.prompts('code')[-1])
        self.assertFalse(self.tstate(svc, 'T1')['validation'])

    def test_review_skipped_and_committed_work_preserved(self):
        svc = self.service()
        self.run_ticks(svc, 2)
        svc.reap()
        before = self.tstate(svc, 'T1')
        self.assertEqual(before['step'], 'review')
        self.assertTrue(self.request(svc)['ok'])
        svc.tick()
        self.assertFalse(self.prompts('review'))
        self.assertEqual(len(self.prompts('code')), 2)
        self.assertEqual(self.tstate(svc, 'T1')['expected_head'], before['candidate'])
        self.run_ticks(svc, 5)
        self.assertEqual(self.tstate(svc, 'T1')['integrated_sha'], before['candidate'])

    def test_done_and_integration_unchanged(self):
        svc = self.service()
        for fields in (dict(status='DONE'), dict(status='INTEGRATING'), dict(step='integrate'),
                       dict(integration_journal={'candidate': 'abc'})):
            with self.subTest(fields=fields):
                state = new_task_state('T1')
                state.update(fields)
                svc.store.save_task(state)
                self.assertFalse(self.request(svc)['ok'])
                self.assertEqual(self.tstate(svc, 'T1'), state)

    def test_blocked_task_keeps_question_and_resumes_development(self):
        svc = self.service()
        state = new_task_state('T1')
        state.update(step='publish', status='BLOCKED_TECHNICAL',
                     blocked={'resume_step': 'publish', 'question': 'Q1'},
                     failed_test_retry={'step': 'old'}, protocol_recovery={'mode': 'review'})
        svc.store.save_task(state)
        self.assertTrue(self.request(svc)['ok'])
        after = self.tstate(svc, 'T1')
        self.assertEqual(after['status'], 'BLOCKED_TECHNICAL')
        self.assertEqual(after['blocked'], {'resume_step': 'develop', 'question': 'Q1'})
        self.assertNotIn('failed_test_retry', after)
        self.assertNotIn('protocol_recovery', after)

    def test_suspension_preserved_until_plan_reactivation(self):
        svc = self.service()
        state = new_task_state('T1')
        state.update(step='review')
        svc.store.save_task(state)
        self.assertTrue(self.control(svc, 'task-suspend', task='T1', reason='pausa')['ok'])
        self.assertTrue(self.request(svc)['ok'])
        svc.tick()
        self.assertFalse(self.prompts('code'))
        self.assertEqual(self.tstate(svc, 'T1')['step'], 'develop')
        self.assertEqual(svc.task('T1')['status'], 'suspended')
