"""Mandato §28.3 e §28.4: funzionamento permanente, limiti, integrità, persistenza, protezioni."""
import json
import subprocess
import sys
import threading

from helpers import ROOT, Env, Service, git, read_json, unittest, write_json
from orchestrator.core.plan import plan_hash, plan_text
from orchestrator.core.util import iso


class Permanent(Env):
    def test_20_21_plan_complete_then_new_task_without_restart(self):
        self.set_scenario({'code': [{'write': {'src/a.txt': 'A'}, 'status': 'DONE'}, {'write': {'lib/b.txt': 'B'}, 'status': 'DONE'}],
                           'review': [{'verdict': 'APPROVED'}]})
        svc = self.service()
        self.run_ticks(svc, 8)
        self.assertEqual(svc.svc['status'], 'WAITING_TASKS')
        self.run_ticks(svc, 5, advance=3600)
        self.assertEqual(svc.svc['status'], 'WAITING_TASKS')
        new = json.loads(plan_text(svc.plan))
        new['tasks'].append(self.task('T2', ['lib/*'], deps=['T1']))
        r = self.control(svc, 'plan-apply', plan=new, reason='nuova attività approvata', expected_sha=svc.svc['plan']['sha'])
        self.assertTrue(r['ok'], r)
        self.run_ticks(svc, 10)
        self.assertEqual(self.tstate(svc, 'T2')['status'], 'DONE')
        self.assertEqual(svc.svc['plan']['rev'], 2)
        rev = read_json(self.instance / 'state' / 'plan' / 'revisions' / '0002.json')
        self.assertEqual(rev['delta']['added'], ['T2'])
        self.assertEqual(rev['by'], 'op')

    def test_22_all_blocked_waits_passively(self):
        self.set_scenario({'code': [{'text': 'Domanda\nQUESTION: x?\nSTATUS: STOP'}], 'review': [{'verdict': 'APPROVED'}]})
        svc = self.service()
        self.run_ticks(svc, 10, advance=600)
        self.assertEqual(svc.svc['status'], 'WAITING_HUMAN')
        self.assertEqual(len(self.prompts('code')), 1)
        self.assertGreater(svc.svc['counters']['wait_human_seconds'], 0)

    def test_23_24_limits_suspend_without_terminating_and_resume_after_budget_change(self):
        p = self.project()
        p['limits'] = {'agent_sessions': 1}
        write_json(self.instance / 'project.json', p)
        self.set_scenario({'code': [{'write': {'src/a.txt': 'A'}, 'status': 'DONE'}], 'review': [{'verdict': 'APPROVED'}]})
        svc = self.service()
        self.run_ticks(svc, 6)
        self.assertEqual(svc.svc['status'], 'WAITING_BUDGET')
        self.assertEqual(self.tstate(svc, 'T1')['status'], 'WAITING_BUDGET')
        with open(self.instance / 'notifications.jsonl', encoding='utf-8') as f:
            self.assertTrue(any(json.loads(l)['event'] == 'budget' for l in f))
        r = self.control(svc, 'budget-set', key='agent_sessions', value=None)
        self.assertTrue(r['ok'])
        self.run_ticks(svc, 6)
        self.assertEqual(self.tstate(svc, 'T1')['status'], 'DONE')
        # limite di spesa
        svc.svc['counters']['cost_usd'] = 5.0
        svc.svc['budget_overrides']['cost_usd'] = 4.0
        self.assertIn('spending limit', svc.budget_reason('develop'))

    def test_25_recoverable_agent_error_continues(self):
        self.set_scenario({'code': [{'exit': 3, 'stderr': 'boom imprevisto'}, {'write': {'src/a.txt': 'A'}, 'status': 'DONE'}],
                           'review': [{'raw': '{"sha":"__SHA__","verdict":"APPROVED","report":"Review simulata.","extra":true}'}],
                           'recover_review': [{'verdict': 'APPROVED'}]})
        svc = self.service()
        self.run_ticks(svc, 12)
        self.assertEqual(self.tstate(svc, 'T1')['status'], 'DONE')

    def test_28_pause_resume(self):
        svc = self.service()
        self.assertTrue(self.control(svc, 'pause')['ok'])
        self.run_ticks(svc, 4)
        self.assertEqual(svc.svc['status'], 'PAUSED')
        self.assertEqual(self.prompts('code'), [])
        self.assertFalse(self.control(svc, 'resume', who='po')['ok'])
        self.assertTrue(self.control(svc, 'resume')['ok'])
        self.run_ticks(svc, 8)
        self.assertEqual(self.tstate(svc, 'T1')['status'], 'DONE')

    def test_29_explicit_stop_terminates_loop(self):
        svc = self.service()
        self.run_ticks(svc, 8)
        from orchestrator.core import controlauth
        write_json(self.instance / 'control' / 'inbox' / 'zz-stop.json', controlauth.sign(self.instance, {'id': 'zz', 'cmd': 'stop', 'by': 'op', 'args': {}}))
        rc = svc.run_forever()
        self.assertEqual(rc, 0)
        s = read_json(self.instance / 'state' / 'service.json')
        self.assertEqual(s['status'], 'STOPPED')
        self.assertTrue(s['stopped_by_operator'])
        self.assertFalse((self.instance / 'RUNNING.lock').exists())

    def test_30_supervisor_does_not_restart_after_voluntary_stop(self):
        p = self.project()
        p['monitoring'] = {'loop_seconds': 0.2, 'report_every_seconds': 1}
        write_json(self.instance / 'project.json', p)
        from orchestrator.core import controlauth
        write_json(self.instance / 'control' / 'inbox' / 'zz-stop.json', controlauth.sign(self.instance, {'id': 'zz', 'cmd': 'stop', 'by': 'op', 'args': {}}))
        r = subprocess.run([sys.executable, '-m', 'orchestrator', '--instance', str(self.instance), 'supervise', '--approve-plan', '--as', 'op'],
                           cwd=ROOT, capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('it is not started again', r.stdout)
        self.assertEqual(r.stdout.count('service start: '), 1)


class Integrity(Env):
    def test_26_27_external_change_quarantines_branch_then_accept_resumes(self):
        svc = self.service()
        svc.tick()  # sviluppo T1
        other = self.root / 'other'
        git(self.root, 'clone', '-q', str(self.remote), str(other))
        git(other, 'switch', '-q', 'dev')
        (other / 'ext.txt').write_text('esterno')
        git(other, 'add', '.')
        git(other, 'commit', '-qm', 'esterno')
        git(other, 'push', '-q', 'origin', 'dev')
        self.run_ticks(svc, 6)
        self.assertIn('app:dev', svc.svc.get('quarantined', {}))
        self.assertNotEqual(self.tstate(svc, 'T1')['status'], 'DONE')
        self.assertTrue(svc.svc['degraded'])
        self.assertTrue(any(q.get('quarantine') == 'app:dev' for q in svc.questions.items('open')))
        self.assertFalse(self.control(svc, 'integration-accept', who='po', repo='app', branch='dev')['ok'])
        self.assertTrue(self.control(svc, 'integration-accept', repo='app', branch='dev')['ok'])
        self.run_ticks(svc, 14)
        t = self.tstate(svc, 'T1')
        self.assertEqual(t['status'], 'DONE')
        self.assertEqual(git(self.root / 'other', 'ls-remote', str(self.remote), 'refs/heads/dev').split()[0], t['integrated_sha'])
        self.assertTrue(any('with a merge; new checks and a new review' in r for r in (self.instance / 'logs' / 'orchestrator.log').read_text().splitlines()))

    def test_safe_mode_when_audit_log_unavailable(self):
        from unittest.mock import patch
        from orchestrator.core import eventlog
        svc = self.service()

        def broken(lock, fn):
            raise OSError('disco non scrivibile')
        with patch.object(eventlog, '_locked', broken):
            for _ in range(6):
                svc.log.info('X', 'evento che non si può registrare')
            svc.tick()
            self.assertEqual(svc.svc['status'], 'SAFE_MODE')
            self.assertEqual(self.prompts('code'), [])
        svc.log.info('X', 'registro di nuovo scrivibile')
        svc.tick()
        self.assertNotEqual(svc.svc['status'], 'SAFE_MODE')
        self.assertTrue((self.instance / 'logs' / 'diagnostic-fallback.log').exists())


class Persistence(Env):
    def test_31_partial_work_preserved_after_timeout(self):
        p = self.project()
        p['agents']['alpha']['timeout_seconds'] = 2
        write_json(self.instance / 'project.json', p)
        self.set_scenario({'code': [{'write': {'src/a.txt': 'parziale'}, 'sleep': 10}, {'write': {'src/b.txt': 'B'}, 'status': 'DONE'}],
                           'review': [{'verdict': 'APPROVED'}]})
        svc = self.service()
        self.run_ticks(svc, 2)
        t = self.tstate(svc, 'T1')
        self.assertEqual(t['counters']['stalls'], 0)
        self.run_ticks(svc, 8)
        self.assertIn('RIPRESA', self.prompts('code')[1])
        self.assertIn('src/a.txt', self.prompts('code')[1])
        t = self.tstate(svc, 'T1')
        self.assertEqual(t['status'], 'DONE')
        self.assertEqual(git(svc.pipeline.repo_dir('T1'), 'show', 'HEAD:src/a.txt'), 'parziale')

    def test_32_restart_does_not_repeat_completed_tasks(self):
        svc = self.service()
        self.run_ticks(svc, 8)
        svc.release()
        svc2 = Service(self.instance, clock=self.clock, inline=True, echo=False)
        svc2.start()
        self.addCleanup(svc2.release)
        self.run_ticks(svc2, 5)
        self.assertEqual(len(self.prompts('code')), 1)
        self.assertEqual(len(self.prompts('review')), 1)
        self.assertEqual(svc2.svc['counters']['reviews'], 1)  # 38: contatori cumulativi conservati

    def test_33_34_authorized_scope_change_and_refusals(self):
        self.set_scenario({'code': [{'write': {'src/a.txt': 'A', 'lib/x.txt': 'fuori'}, 'text': 'Serve lib\nQUESTION: posso scrivere lib/x.txt?\nSTATUS: STOP'},
                                    {'write': {'lib/x.txt': 'ora sì'}, 'status': 'DONE'}],
                           'review': [{'verdict': 'APPROVED'}]})
        svc = self.service()
        self.run_ticks(svc, 3)
        self.assertEqual(self.tstate(svc, 'T1')['status'], 'BLOCKED_HUMAN')
        r = self.control(svc, 'scope-add', who='po', task='T1', paths=['lib/x.txt'], reason='serve')
        self.assertFalse(r['ok'])
        r = self.control(svc, 'scope-add', task='T1', paths=['lib/x.txt'], reason='decisione registrata')
        self.assertTrue(r['ok'], r)
        self.assertIn('lib/x.txt', svc.task('T1')['allowed_paths'])
        q = svc.questions.items('open')[0]
        self.assertTrue(self.control(svc, 'answer', question=q['id'], text='perimetro esteso')['ok'])
        self.run_ticks(svc, 10)
        t = self.tstate(svc, 'T1')
        self.assertEqual(t['status'], 'DONE')
        self.assertEqual(git(svc.pipeline.repo_dir('T1'), 'show', 'HEAD:lib/x.txt'), 'ora sì')
        # 34: un task completato non cambia significato
        new = json.loads(plan_text(svc.plan))
        new['tasks'][0]['description'] = 'altro'
        r = self.control(svc, 'plan-apply', plan=new, reason='x')
        self.assertFalse(r['ok'])
        self.assertIn('is completed', r['error'])
        r = self.control(svc, 'plan-apply', who='guest', plan=new, reason='x')
        self.assertFalse(r['ok'])

    def test_35_interrupted_plan_update_is_completed(self):
        svc = self.service()
        new = json.loads(plan_text(svc.plan))
        new['tasks'].append(self.task('T2', ['lib/*']))
        old_sha = svc.svc['plan']['sha']
        svc.store.put('plan/journal.json', {'old_rev': 1, 'new_rev': 2, 'old_sha': old_sha, 'new_sha': plan_hash(new), 'by': 'op',
                                            'reason': 'test', 'utc': iso(), 'delta': {'added': ['T2'], 'removed': [], 'changed': {}, 'top_level': []},
                                            'text': plan_text(new)})
        svc.release()
        svc2 = Service(self.instance, clock=self.clock, inline=True, echo=False)
        svc2.start()
        self.addCleanup(svc2.release)
        self.assertEqual(svc2.svc['plan']['rev'], 2)
        self.assertIsNotNone(svc2.task('T2'))
        self.assertFalse((self.instance / 'state' / 'plan' / 'journal.json').exists())

    def test_36_negative_review_never_integrates(self):
        self.set_scenario({'code': [{'write': {'src/a.txt': 'A'}, 'status': 'DONE'}, {'write': {'src/a.txt': 'A2'}, 'status': 'DONE'}],
                           'review': [{'verdict': 'CHANGES_REQUIRED', 'report': 'manca il test'}, {'verdict': 'APPROVED'}]})
        svc = self.service()
        self.run_ticks(svc, 3)
        svc.reap()
        t = self.tstate(svc, 'T1')
        self.assertEqual(t['verdict'], 'CHANGES_REQUIRED')
        self.assertEqual(self.remote_sha('dev'), self.base)
        self.assertEqual(svc.display()[1]['T1'][0], 'FIXING')
        self.run_ticks(svc, 10)
        self.assertIn('manca il test', self.prompts('code')[1])
        self.assertEqual(self.tstate(svc, 'T1')['status'], 'DONE')

    def test_37_interrupted_integration_is_recognised(self):
        svc = self.service()
        self.run_ticks(svc, 3)  # sviluppo, validazione, review: passo integrate in coda
        svc.reap()
        t = self.tstate(svc, 'T1')
        self.assertEqual(t['step'], 'integrate')
        d = svc.pipeline.integration_dir('app', 'dev')
        git(d, 'fetch', '-q', 'origin')
        git(d, 'merge', '-q', '--ff-only', t['candidate'])
        git(d, 'push', '-q', 'origin', 'dev')  # crash simulato dopo il push, prima dello stato
        t['integration_journal'] = {'branch': 'dev', 'base': t['base'], 'candidate': t['candidate'], 'started': iso()}
        svc.store.save_task(t)
        self.run_ticks(svc, 3)
        t = self.tstate(svc, 'T1')
        self.assertEqual(t['status'], 'DONE')
        self.assertEqual(self.remote_sha('dev'), t['candidate'])
        self.assertEqual(int(git(d, 'rev-list', '--count', 'HEAD')), 2)

    def test_39_git_protections(self):
        self.set_scenario({'code': [{'write': {'src/a.txt': 'A', '.github/ci.yml': 'x', 'src/.env': 's', 'docs/reviews/r.md': 'r'}, 'status': 'DONE'}],
                           'review': [{'verdict': 'APPROVED'}]})
        svc = self.service()
        self.run_ticks(svc, 8)
        t = self.tstate(svc, 'T1')
        self.assertEqual(t['status'], 'DONE')
        files = git(svc.pipeline.repo_dir('T1'), 'ls-files')
        self.assertNotIn('.github', files)
        self.assertNotIn('.env', files)
        self.assertNotIn('docs/reviews', files)
        self.assertEqual(self.remote_sha('main'), self.base)  # branch protetto mai toccato

    def test_rogue_commit_blocks_only_that_task(self):
        self.set_scenario({'code': [{'write': {'src/a.txt': 'A'}, 'commit': True, 'status': 'DONE'}], 'review': [{'verdict': 'APPROVED'}]})
        svc = self.service()
        self.run_ticks(svc, 4)
        t = self.tstate(svc, 'T1')
        self.assertEqual(t['status'], 'BLOCKED_TECHNICAL')
        self.assertIn('commit or checkout not allowed', t['blocked']['reason'])
        self.assertNotEqual(svc.svc['status'], 'STOPPED')

    def test_stop_now_interrupts_running_agent_and_keeps_work(self):
        p = self.project()
        write_json(self.instance / 'project.json', p)
        self.set_scenario({'code': [{'write': {'src/a.txt': 'parziale'}, 'sleep': 30}], 'review': [{'verdict': 'APPROVED'}]})
        svc = Service(self.instance, clock=self.clock, inline=False, echo=False)
        svc.start('op')
        self.addCleanup(svc.release)
        svc.tick()
        self.assertIn('T1', svc.jobs)
        import time
        partial = svc.pipeline.repo_dir('T1') / 'src/a.txt'
        deadline = time.monotonic() + 15
        while not partial.exists() and time.monotonic() < deadline:
            time.sleep(.05)
        self.assertTrue(partial.exists(), 'agent did not produce partial work before STOP')
        svc.request_stop('op', now=True)
        svc.jobs['T1'].thread.join(20)
        svc.tick()
        t = self.tstate(svc, 'T1')
        self.assertEqual(t['status'], 'READY')
        self.assertEqual(t['counters']['interrupted'], 1)
        self.assertEqual((svc.pipeline.repo_dir('T1') / 'src/a.txt').read_text(), 'parziale')


if __name__ == '__main__':
    unittest.main()
