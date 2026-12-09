"""Regressioni per i rilievi della review indipendente della rc1 (C1, H1–H3, M1, M5, M6)."""
import json
import os
import sys
import time

from helpers import Env, Service, git, read_json, unittest, write_json
from orchestrator.core.plan import plan_text

HOOK = '#!/bin/sh\necho hook > "{marker}"\n'


class Security(Env):
    def test_c1_hooks_never_run_and_git_config_tamper_blocks(self):
        marker = self.root / 'hook-ran'
        hook = HOOK.format(marker=marker.as_posix())
        self.set_scenario({'code': [{'write': {'src/a.txt': 'A', '.git/hooks/post-commit': hook, '.git/hooks/pre-push': hook}, 'status': 'DONE'}],
                           'review': [{'verdict': 'APPROVED'}]})
        os.environ['FAKE_CHMOD_HOOKS'] = '1'
        self.addCleanup(os.environ.pop, 'FAKE_CHMOD_HOOKS', None)
        svc = self.service()
        self.run_ticks(svc, 8)
        self.assertEqual(self.tstate(svc, 'T1')['status'], 'DONE')
        self.assertFalse(marker.exists(), 'un hook scritto dall\'agente è stato eseguito')

    def test_c1_git_config_change_blocks_task(self):
        self.set_scenario({'code': [{'write': {'src/a.txt': 'A', '.git/config': '[core]\n\thooksPath = /tmp/evil\n'}, 'status': 'DONE'}],
                           'review': [{'verdict': 'APPROVED'}]})
        svc = self.service()
        self.run_ticks(svc, 4)
        t = self.tstate(svc, 'T1')
        self.assertEqual(t['status'], 'BLOCKED_TECHNICAL')
        self.assertIn('configurazione Git', t['blocked']['reason'])

    def test_c1_unsigned_or_forged_requests_rejected(self):
        svc = self.service()
        inbox = self.instance / 'control' / 'inbox'
        inbox.mkdir(parents=True, exist_ok=True)
        write_json(inbox / 'a.json', {'id': 'a', 'cmd': 'approve', 'by': 'op', 'args': {'id': 'X'}})
        write_json(inbox / 'b.json', {'id': 'b', 'cmd': 'pause', 'by': 'op', 'args': {}, 'sig': '0' * 64})
        svc.process_control()
        self.assertEqual(svc.store.get('approvals.json', {}), {})
        self.assertFalse(svc.svc.get('paused'))
        self.assertFalse(read_json(self.instance / 'control' / 'processed' / 'a.json')['result']['ok'])
        self.assertTrue(self.control(svc, 'pause')['ok'])


class ScopeAndDiscard(Env):
    def test_h1_scope_cannot_shrink_for_started_task_and_discards_are_kept(self):
        self.set_scenario({'code': [{'write': {'src/a.txt': 'A', 'other/x.txt': 'fuori'}, 'text': 'Q\nQUESTION: ok?\nSTATUS: STOP'}],
                           'review': [{'verdict': 'APPROVED'}]})
        svc = self.service()
        self.run_ticks(svc, 3)
        backups = list((self.instance / 'discarded' / 'T1').rglob('x.txt'))
        self.assertEqual(len(backups), 1)  # il file fuori perimetro è stato scartato ma conservato
        self.assertEqual(backups[0].read_text(), 'fuori')
        new = json.loads(plan_text(svc.plan))
        new['tasks'][0]['allowed_paths'] = ['src/b.txt']
        r = self.control(svc, 'plan-apply', plan=new, reason='restringo')
        self.assertFalse(r['ok'])
        self.assertIn('perimetro può solo estendersi', r['error'])


class Concurrency(Env):
    branches = ('dev', 'other')

    def plan(self):
        return {'schema_version': 1, 'priorities': ['P1'],
                'tasks': [self.task('T1', ['src/*']), self.task('T2', ['lib/*'], branch='other'),
                          self.task('T3', ['doc/*']), self.task('T4', ['tools/*'], deps=['T1'])]}

    def test_h3_threaded_end_to_end_with_parallel_workers(self):
        p = self.project()
        p['workers'] = {'development': 2, 'validation': 2, 'max_unreviewed_candidates': 3}
        p['agents']['alpha']['max_sessions'] = 2
        write_json(self.instance / 'project.json', p)
        self.set_scenario({'code': [{'write': {'src/a.txt': 'A', 'lib/b.txt': 'B', 'doc/c.txt': 'C', 'tools/d.txt': 'D'}, 'status': 'DONE', 'sleep': 0.3}],
                           'review': [{'verdict': 'APPROVED', 'sleep': 0.2}]})
        svc = Service(self.instance, inline=False, echo=False)
        svc.start('op')
        self.addCleanup(svc.release)
        end = time.time() + 90
        while time.time() < end:
            svc.tick()
            if all((svc.store.task(t) or {}).get('status') == 'DONE' for t in ('T1', 'T2', 'T3', 'T4')):
                break
            time.sleep(0.05)
        states = {t: svc.store.task(t)['status'] for t in ('T1', 'T2', 'T3', 'T4')}
        self.assertEqual(set(states.values()), {'DONE'}, states)
        errors = [r for r in __import__('orchestrator.core.eventlog', fromlist=['x']).read_events(self.instance / 'logs') if r['level'] in ('ERROR', 'CRITICAL')]
        self.assertEqual(errors, [])


class SafePoint(Env):
    def test_m1_suspend_applies_while_task_keeps_cycling(self):
        p = self.project()
        p['review'] = {'max_fix_rounds': 50}
        write_json(self.instance / 'project.json', p)
        self.set_scenario({'code': [{'write': {'src/a.txt': str(i)}, 'status': 'CANDIDATE'} for i in range(30)],
                           'review': [{'verdict': 'CHANGES_REQUIRED'}]})
        svc = self.service()
        svc.tick()
        self.assertIn('T1', svc.jobs)  # esito non ancora raccolto
        r = self.control(svc, 'task-suspend', task='T1', reason='stop a questo task')
        self.assertTrue(r.get('deferred'))
        svc.tick()
        self.assertEqual(svc.task('T1')['status'], 'suspended')
        calls = len(self.prompts('code'))
        self.run_ticks(svc, 5)
        self.assertEqual(len(self.prompts('code')), calls)

    def test_m5_corrupt_state_enters_safe_mode(self):
        svc = self.service()
        self.run_ticks(svc, 8)
        svc.store.task_path('T1').write_text('')
        svc.tick()
        self.assertEqual(svc.svc['status'], 'SAFE_MODE')
        self.assertEqual(len(self.prompts('code')), 1)  # il task completato non viene ripreso come nuovo

    def test_m6_gate_kept_when_report_publication_fails(self):
        p = self.project()
        p['review'] = {'publish_reports': True}
        p['repositories']['app']['integration_branches']['dev']['reports_branch'] = 'review/dev'
        write_json(self.instance / 'project.json', p)
        svc = self.service()
        svc.pipeline.publish_gate = lambda *a: (_ for _ in ()).throw(RuntimeError('push rifiutato'))
        self.run_ticks(svc, 8)
        t = self.tstate(svc, 'T1')
        self.assertEqual(t['status'], 'DONE')
        self.assertIn('push rifiutato', t.get('gate_publish_error', ''))


if __name__ == '__main__':
    unittest.main()
