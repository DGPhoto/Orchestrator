"""Regressioni per i rilievi della review indipendente della rc1 (C1, H1–H3, M1, M5, M6)."""
import json
import os
import queue
import sys
import time

from helpers import Env, Service, git, read_json, unittest, write_json
from orchestrator.core.plan import plan_text

HOOK = '#!/bin/sh\necho hook > "{marker}"\n'

# V46: tells a real block from a slow computer. It is not a target: the wait ends as soon as the tasks are done.
LIMIT_SECONDS = 600
PULSE_SECONDS = 0.05  # the coordinator keeps ticking while the workers run, as in the service loop
# The fake agent counts its calls in a file next to the scenario. Two agents at the same time can read it half
# written, so each process gets its own copy (here every call does the same action: no count is needed).
OWN_SCENARIO = '''import os, runpy, shutil, sys
shared = os.environ['FAKE_SCENARIO']
own = shared + '.' + str(os.getpid())
shutil.copyfile(shared, own)
os.environ['FAKE_SCENARIO'] = own
del sys.argv[0]
runpy.run_path(sys.argv[0], run_name='__main__')
'''


def describe(svc, tids):
    lines = [f"service: {svc.svc.get('status')} {svc.svc.get('status_reason') or ''}".rstrip()]
    for tid in tids:
        t = svc.store.task(tid) or {}
        job = svc.jobs.get(tid)
        why = t.get('waiting_reason') or (t.get('blocked') or {}).get('reason')
        lines.append(f"{tid}: {t.get('status', 'not started')}, step {t.get('step')}, "
                     + (f'running {job.step}' if job else 'no running job') + (f', {why}' if why else ''))
    return '\n'.join(lines)


def run_until_done(case, svc, tids):
    """Tick until every task is DONE, at once when a job ends. Fail on a blocked task or at LIMIT_SECONDS."""
    finished = queue.SimpleQueue()
    run_job = svc._run_job

    def observed(job):
        try:
            run_job(job)
        finally:
            finished.put(job)

    svc._run_job = observed
    end = time.monotonic() + LIMIT_SECONDS
    while True:
        svc.tick()
        states = [(svc.store.task(t) or {}).get('status') for t in tids]
        if all(s == 'DONE' for s in states):
            return
        if any(str(s).startswith('BLOCKED') for s in states):
            case.fail('a task is blocked and nobody will answer:\n' + describe(svc, tids))
        if time.monotonic() >= end:
            case.fail(f'tasks not completed in {LIMIT_SECONDS} seconds:\n' + describe(svc, tids))
        try:
            job = finished.get(timeout=PULSE_SECONDS)
        except queue.Empty:
            continue
        job.thread.join()  # the result is there and the thread is ending: the next tick collects it


def stop_jobs(svc):
    """After a failure no worker may go on in a folder that is being removed."""
    svc.cancel_all.set()
    jobs = list(svc.jobs.values())
    for job in jobs:
        job.cancel.set()
    for job in jobs:
        job.thread.join(30)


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
        self.assertIn('changed the git settings', t['blocked']['reason'])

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
        self.assertIn('allowed paths can only grow', r['error'])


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
        for a in p['agents'].values():
            a['timeout_seconds'] = LIMIT_SECONDS  # a slow fake agent is not a failed one
            for command in (a['command'], *a['commands'].values()):
                command[1:1] = ['-c', OWN_SCENARIO]
        write_json(self.instance / 'project.json', p)
        self.set_scenario({'code': [{'write': {'src/a.txt': 'A', 'lib/b.txt': 'B', 'doc/c.txt': 'C', 'tools/d.txt': 'D'}, 'status': 'DONE', 'sleep': 0.3}],
                           'review': [{'verdict': 'APPROVED', 'sleep': 0.2}]})
        svc = Service(self.instance, inline=False, echo=False)
        svc.start('op')
        self.addCleanup(svc.release)
        self.addCleanup(stop_jobs, svc)
        tids = ('T1', 'T2', 'T3', 'T4')
        run_until_done(self, svc, tids)
        states = {t: svc.store.task(t)['status'] for t in tids}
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
