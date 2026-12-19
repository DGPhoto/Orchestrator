"""C39 – riuso del gate sul candidato invariato."""
from unittest.mock import patch

from helpers import Env


class ExistingGate(Env):
    def approved(self):
        self.set_scenario({
            'code': [{'write': {'src/a.txt': 'A'}, 'status': 'CANDIDATE'},
                     {'status': 'DONE', 'text': 'finale'}],
            'review': [{'verdict': 'APPROVED'}]})
        svc = self.service()
        self.run_ticks(svc, 3)
        svc.reap()
        state = self.tstate(svc, 'T1')
        self.assertEqual(state['verdict'], 'APPROVED')
        return svc, state

    def check_integration(self, svc, state):
        with patch('orchestrator.core.pipeline.run_validation') as validate:
            self.run_ticks(svc, 4)
            validate.assert_not_called()
        self.assertEqual(len(self.prompts('review')), 1)
        self.assertEqual(self.remote_sha('dev'), state['candidate'])
        current = self.tstate(svc, 'T1')
        self.assertEqual(current['gate_file'], state['gate_file'])
        self.assertEqual(current['coder_report']['sha'], state['candidate'])
        self.assertIn('finale', current['coder_report']['text'])
        self.assertNotIn('pending_coder_report', current)

    def test_done(self):
        self.check_integration(*self.approved())

    def test_restart_after_approval(self):
        svc, state = self.approved()
        state.pop('coder_report', None)
        svc.save_task(state)
        svc.release()
        self.check_integration(self.service(), state)

    def test_restart_with_legacy_regate_queued(self):
        svc, state = self.approved()
        state.update(step='publish', regate=True, regate_sha=state['candidate'],
                     agent_status='DONE', pending_coder_report='finale')
        state['counters']['regates'] = 1
        svc.save_task(state)
        svc.release()
        self.check_integration(self.service(), state)

    def check_regate(self, **changes):
        svc, state = self.approved()
        state.update(changes)
        svc.pipeline.develop(svc.task('T1'), state, None)
        self.assertEqual(state['step'], 'publish')
        self.assertTrue(state['regate'])

    def test_changed_gate_mandate(self):
        self.check_regate(gate_mandate='old')

    def test_missing_validation_mandate(self):
        self.check_regate(validation_mandate=None)

    def test_failed_validation(self):
        self.check_regate(validation_ok=False)

    def test_pending_verification(self):
        self.check_regate(verdict='VERIFICATION_PENDING')
