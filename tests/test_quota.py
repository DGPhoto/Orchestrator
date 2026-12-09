"""Mandato §28.2: quote e crediti, con orologio simulato (nessuna attesa reale)."""
from helpers import Env, Service, unittest


class Quota(Env):
    def plan(self):
        return {'schema_version': 1, 'priorities': ['P1', 'P2'],
                'tasks': [self.task('T1', ['src/*']), self.task('T2', ['lib/*'], prio='P2')]}

    def test_10_13_14_18_coder_quota_waits_until_declared_reset_then_resumes(self):
        self.set_scenario({'code': [{'exit': 1, 'stderr': 'Error: usage limit reached. Try again in 30 minutes.'},
                                    {'write': {'src/a.txt': 'A'}, 'status': 'DONE'},
                                    {'write': {'lib/b.txt': 'B'}, 'status': 'DONE'}],
                           'review': [{'verdict': 'APPROVED'}]})
        svc = self.service()
        t0 = self.clock.now()
        self.run_ticks(svc, 3)
        alpha = svc.services.get('alpha')
        self.assertEqual(alpha['status'], 'WAITING_QUOTA')
        self.assertAlmostEqual(alpha['next_attempt'], t0 + 1800 + 30, delta=5)
        self.assertEqual(self.tstate(svc, 'T1')['status'], 'WAITING_SERVICE')
        self.assertEqual(self.tstate(svc, 'T1')['counters']['stalls'], 0)
        calls = len(self.prompts('code'))
        self.run_ticks(svc, 20, advance=60)  # 20 minuti: nessuna chiamata durante l'attesa
        self.assertEqual(len(self.prompts('code')), calls)
        self.assertEqual(svc.svc['status'], 'WAITING_QUOTA')
        self.clock.advance(15 * 60)
        self.run_ticks(svc, 14)
        self.assertEqual(svc.services.get('alpha')['status'], 'AVAILABLE')
        self.assertEqual(self.tstate(svc, 'T1')['status'], 'DONE')
        self.assertEqual(self.tstate(svc, 'T2')['status'], 'DONE')
        self.assertGreater(svc.svc['counters'].get('wait_quota_seconds', 0), 0)
        events = [r['event'] for r in __import__('orchestrator.core.eventlog', fromlist=['x']).read_events(self.instance / 'logs')]
        self.assertIn('service_wait', events)
        self.assertIn('service_available', events)

    def test_15_16_unknown_reset_uses_backoff_and_recomputes(self):
        self.set_scenario({'code': [{'exit': 1, 'stderr': 'usage limit'}, {'exit': 1, 'stderr': 'usage limit'},
                                    {'write': {'src/a.txt': 'A'}, 'status': 'DONE'}], 'review': [{'verdict': 'APPROVED'}]})
        svc = self.service()
        t0 = self.clock.now()
        self.run_ticks(svc, 2)
        self.assertEqual(svc.services.get('alpha')['next_attempt'], t0 + 600)
        self.clock.advance(601)
        self.run_ticks(svc, 2)
        s = svc.services.get('alpha')
        self.assertEqual(s['attempts'], 2)
        self.assertAlmostEqual(s['next_attempt'], self.clock.now() + 1200, delta=1)

    def test_11_12_reviewer_quota_coder_continues_independent_work(self):
        self.set_scenario({'code': [{'write': {'src/a.txt': 'A'}, 'status': 'DONE'}, {'write': {'lib/b.txt': 'B'}, 'status': 'DONE'}],
                           'review': [{'exit': 1, 'stderr': 'HTTP 429 rate limit'}, {'verdict': 'APPROVED'}]})
        svc = self.service()
        self.run_ticks(svc, 10)
        self.assertEqual(svc.services.get('beta')['status'], 'WAITING_RATE_LIMIT')
        self.assertEqual(self.tstate(svc, 'T2')['step'], 'review')  # sviluppato mentre il reviewer attende
        self.assertEqual(len(self.prompts('code')), 2)
        self.clock.advance(700)
        self.run_ticks(svc, 12)
        self.assertEqual(self.tstate(svc, 'T1')['status'], 'DONE')
        self.assertEqual(self.tstate(svc, 'T2')['status'], 'DONE')

    def test_17_quota_state_survives_restart(self):
        self.set_scenario({'code': [{'exit': 1, 'stderr': 'usage limit, try again in 2 hours'}, {'write': {'src/a.txt': 'A'}, 'status': 'DONE'}],
                           'review': [{'verdict': 'APPROVED'}]})
        svc = self.service()
        self.run_ticks(svc, 2)
        svc.release()
        svc2 = Service(self.instance, clock=self.clock, inline=True, echo=False)
        svc2.start()
        self.addCleanup(svc2.release)
        self.run_ticks(svc2, 5, advance=60)
        self.assertEqual(len(self.prompts('code')), 1)  # nessuna ripresa prematura
        self.assertEqual(svc2.services.get('alpha')['status'], 'WAITING_QUOTA')
        self.clock.advance(2 * 3600)
        self.run_ticks(svc2, 10)
        self.assertEqual(self.tstate(svc2, 'T1')['status'], 'DONE')

    def test_19_credit_exhausted_requires_human_without_terminating(self):
        self.set_scenario({'code': [{'exit': 1, 'stderr': 'Your credit balance is too low'}, {'write': {'src/a.txt': 'A'}, 'status': 'DONE'},
                                    {'write': {'lib/b.txt': 'B'}, 'status': 'DONE'}],
                           'review': [{'verdict': 'APPROVED'}]})
        svc = self.service()
        self.run_ticks(svc, 6, advance=3600)
        self.assertEqual(svc.services.get('alpha')['status'], 'REQUIRES_HUMAN')
        self.assertEqual(len(self.prompts('code')), 1)  # nessun nuovo tentativo automatico
        q = [x for x in svc.questions.items('open') if x.get('service') == 'alpha']
        self.assertEqual(len(q), 1)
        self.assertTrue(svc.svc['degraded'])
        r = self.control(svc, 'answer', question=q[0]['id'], text='credito ripristinato')
        self.assertTrue(r['ok'])
        self.run_ticks(svc, 14)
        self.assertEqual(self.tstate(svc, 'T1')['status'], 'DONE')
        self.assertEqual(self.tstate(svc, 'T2')['status'], 'DONE')


if __name__ == '__main__':
    unittest.main()
