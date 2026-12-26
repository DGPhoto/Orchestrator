"""Independent rc2 review findings, converted to positive regression tests.
All repositories and agents are disposable; no external service is contacted.
"""
import copy
import os
import signal
import subprocess
import sys
import threading
import time
from unittest.mock import patch

from helpers import Env, ROOT, Service, git, read_json, unittest, write_json
from orchestrator.core.plan import validate_plan
from orchestrator.core.procs import ProcResult
from orchestrator.core.service import StartupRefused
from orchestrator.core.state import new_task_state
from orchestrator.core.validation import run_pre_steps, run_validation, validation_ok
from orchestrator.migrate_v2 import migrate
import test_migration


class ReviewRegressions(Env):
    def approved(self, svc):
        self.run_ticks(svc, 3)
        svc.reap()
        self.assertEqual(svc.store.task('T1')['step'], 'integrate')

    def test_h01_changed_mandate_requires_new_gate(self):
        svc = self.service()
        self.approved(svc)
        new = copy.deepcopy(svc.plan)
        new['tasks'][0]['acceptance_criteria'] = ['new requirement']
        self.assertTrue(self.control(svc, 'plan-apply', plan=new, reason='new requirement')['ok'])
        self.assertEqual(svc.store.task('T1')['step'], 'develop')
        self.run_ticks(svc, 1)
        self.assertEqual(self.remote_sha('dev'), self.base)
        self.run_ticks(svc, 8)
        self.assertEqual(svc.store.task('T1')['status'], 'DONE')
        self.assertEqual(len(self.prompts('review')), 2)
        self.assertIn('new requirement', self.prompts('review')[-1])

    def test_h01_new_dependency_blocks_started_task(self):
        svc = self.service()
        self.approved(svc)
        new = copy.deepcopy(svc.plan)
        new['tasks'].append(self.task('T2', ['other/*'], status='manual'))
        new['tasks'][0]['depends_on'] = ['T2']
        self.assertTrue(self.control(svc, 'plan-apply', plan=new, reason='new dependency')['ok'])
        self.run_ticks(svc, 4)
        self.assertEqual(self.remote_sha('dev'), self.base)
        self.assertNotEqual(svc.store.task('T1')['status'], 'DONE')
        self.assertTrue(self.control(svc, 'task-complete-manual', task='T2')['ok'])
        self.run_ticks(svc, 8)
        self.assertEqual(svc.store.task('T1')['status'], 'DONE')

    def test_h01_operational_priority_change_preserves_gate(self):
        svc = self.service()
        self.approved(svc)
        self.assertTrue(self.control(svc, 'priority-set', task='T1', priority='P0', reason='operational')['ok'])
        self.run_ticks(svc, 3)
        self.assertEqual(svc.store.task('T1')['status'], 'DONE')
        self.assertEqual(len(self.prompts('review')), 1)

    @unittest.skipUnless(os.name == 'nt' or sys.platform.startswith('linux'), 'Linux/Windows process containment')
    def test_h02_real_crash_during_validation(self):
        marker = self.root / 'validator.pid'
        cfg = self.project()
        cfg['monitoring']['loop_seconds'] = 0.05
        cfg['validation']['steps'] = [{'name': 'sleep', 'command': [sys.executable, '-c',
            f'import os,time,pathlib;pathlib.Path({str(marker)!r}).write_text(str(os.getpid()));time.sleep(60)']}]
        write_json(self.instance / 'project.json', cfg)
        proc = subprocess.Popen([sys.executable, '-m', 'orchestrator', '--instance', str(self.instance),
                                 'start', '--approve-plan', '--as', 'op'], cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        pid = None
        try:
            deadline = time.monotonic() + 90
            while not marker.exists() and time.monotonic() < deadline:
                self.assertIsNone(proc.poll(), 'coordinator died before validation')
                time.sleep(.05)
            self.assertTrue(marker.exists(), 'validation was not reached')
            deadline = time.monotonic() + 5
            while not marker.read_text().strip() and time.monotonic() < deadline:
                time.sleep(.025)
            pid = int(marker.read_text())
            proc.kill()
            proc.wait(timeout=10)
            svc = self.service(approve=False)
            self.assertFalse(svc.svc.get('process_holds'))
            self.assertFalse(svc.svc.get('safe_mode'))
            self.assertEqual(svc.store.task('T1')['step'], 'publish')
            self.assertEqual(svc.store.task('T1')['status'], 'READY')
            self.assertFalse(svc.store.task('T1')['validation_ok'])
            from orchestrator.core.procs import linux_group_live
            from orchestrator.core.util import pid_alive
            self.assertFalse(pid_alive(pid) if os.name == 'nt' else linux_group_live(pid))
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=10)
            if pid and os.name != 'nt':
                from orchestrator.core.procs import linux_group_live
                if linux_group_live(pid):
                    try:
                        os.killpg(pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass

    def test_h02_pending_spawn_marker_fails_closed(self):
        # Legacy pending records did not use a launch gate: they cannot be
        # discarded automatically. Hold the task, not the whole service.
        svc = self.service()
        svc.release()
        write_json(svc.process_registry/'pending.json', {'owner': 'T1', 'pid': None})
        svc = self.service(approve=False)
        self.assertIn('T1', svc._process_holds)
        self.assertFalse(svc.svc.get('safe_mode'))
        self.run_ticks(svc, 2)
        self.assertFalse(self.prompts('code'))
        result = self.control(svc, 'processes-reconcile', marker='pending.json', reason='test: no payload spawned')
        self.assertTrue(result['ok'], result)
        self.assertFalse(svc._process_holds)
        self.assertTrue(list((svc.store.state_dir / 'processes-reconciled').glob('*.json')))

    def test_h02_residual_marker_not_hidden_by_unrelated_active_job(self):
        from orchestrator.core.procs import residual_processes
        svc = self.service()
        write_json(svc.process_registry/'old.json', {'owner': 'T1', 'pid': None})
        write_json(svc.process_registry/'active.json', {'owner': 'T2', 'pid': None})
        unresolved = residual_processes(svc.process_registry, {'T2'})
        self.assertEqual(len(unresolved), 1)
        self.assertIn('T1', unresolved[0])

    def test_h02_worker_marker_removed_during_scan_is_not_residual(self):
        from orchestrator.core.procs import residual_processes
        svc = self.service()
        marker = svc.process_registry/'finishing.json'
        write_json(marker, {'owner': 'T1', 'pid': None})
        def finish(path):
            path.unlink()
            return read_json(path)
        with patch('orchestrator.core.procs.read_json', side_effect=finish):
            self.assertEqual(residual_processes(svc.process_registry, {'T1'}), [])

    def dispatch_with_held_workers(self, overlap, budget):
        cfg = self.project()
        cfg['workers']['development'] = 2
        cfg['agents']['alpha']['max_sessions'] = 2
        cfg['limits'] = {'agent_sessions': budget}
        write_json(self.instance / 'project.json', cfg)
        plan = self.plan()
        plan['tasks'].append(self.task('T2', ['src/*'] if overlap else ['other/*']))
        write_json(self.instance / 'plan.json', plan)
        svc = self.service()
        svc.inline = False
        event = threading.Event()
        def fake(job):
            event.wait(5)
            job.outcome = ('ok', None)
        with patch.object(svc, '_run_job', fake):
            try:
                svc.dispatch()
                return set(svc.jobs)
            finally:
                event.set()
                for job in svc.jobs.values():
                    job.thread.join()

    def test_h03_reserve_scope_before_worker_initialization(self):
        self.assertEqual(self.dispatch_with_held_workers(True, None), {'T1'})

    def test_m01_reserve_budget_for_independent_workers(self):
        self.assertEqual(self.dispatch_with_held_workers(False, 1), {'T1'})

    def test_h03_independent_workers_still_parallel(self):
        self.assertEqual(self.dispatch_with_held_workers(False, None), {'T1', 'T2'})

    def test_h04_answer_replayed_after_crash(self):
        self.set_scenario({'code': [{'write': {'src/a.txt': 'partial'}, 'text': 'QUESTION: choice?', 'status': 'STOP'}]})
        svc = self.service()
        self.run_ticks(svc, 2)
        q = svc.questions.items('open')[0]
        with patch('orchestrator.core.service.resume_checks', side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.control(svc, 'answer', question=q['id'], text='A')
        svc.release()
        svc = self.service(approve=False)
        task = svc.store.task('T1')
        self.assertEqual(task['status'], 'READY')
        self.assertEqual(sum(d['id'] == q['id'] for d in task['decisions']), 1)
        self.assertEqual(svc.questions.get(q['id'])['status'], 'answered')
        self.assertFalse((svc.store.state_dir / 'answer-journal.json').exists())

    def test_h05_modified_current_plan_refuses_start(self):
        svc = self.service()
        svc.release()
        new = copy.deepcopy(svc.plan)
        new['tasks'][0]['title'] = 'edited directly'
        write_json(svc.store.state_dir / 'plan/current.json', new)
        with self.assertRaisesRegex(StartupRefused, 'does not match its recorded revision'):
            self.service(approve=False)

    def test_h06_invalid_empty_validation_refused(self):
        svc = self.service()
        for names in (['typo'], [], ['check', 'typo'], 'typo'):
            with self.subTest(names=names):
                plan = self.plan()
                plan['tasks'][0]['validation'] = names
                self.assertTrue(validate_plan(plan, svc.config)[0])
                results, steps = run_validation(self.project()['validation'], self.seed, self.root/'logs', {}, names)
                self.assertFalse(validation_ok(results, steps))
        self.assertFalse(validation_ok([], []))
        results, steps = run_validation(self.project()['validation'], self.seed, self.root/'logs', {}, ['check'])
        self.assertTrue(validation_ok(results, steps))

    def test_h07_malformed_responses_block_and_preserve_partial(self):
        self.set_scenario({'code': [{'write': {'src/a.txt': 'partial'}, 'text': 'No status'}]*6})
        svc = self.service()
        self.run_ticks(svc, 6)
        t = svc.store.task('T1')
        self.assertEqual(t['status'], 'BLOCKED_TECHNICAL')
        self.assertEqual(t['counters']['protocol_errors'], 3)
        self.assertEqual(t['counters']['agent_errors'], 0)
        self.assertEqual(len(self.prompts('code')), 1)
        self.assertEqual(len(self.prompts('recover_code')), 2)
        self.assertEqual((svc.pipeline.repo_dir('T1')/'src/a.txt').read_text(), 'partial')

    def test_h08_local_only_two_tasks_with_refresh(self):
        cfg = self.project()
        cfg['repositories']['app']['push'] = False
        cfg['review'] = {'publish_reports': True}
        # Queue both tasks on the original base before either integrates.
        cfg['scheduling'] = {'step_order': ['develop', 'publish', 'review', 'integrate']}
        write_json(self.instance / 'project.json', cfg)
        plan = self.plan()
        plan['tasks'].append(self.task('T2', ['other/*']))
        write_json(self.instance / 'plan.json', plan)
        self.set_scenario({'code': [{'write': {'src/a.txt': 'A'}, 'status': 'DONE'}, {'write': {'other/b.txt': 'B'}, 'status': 'DONE'}],
                           'review': [{'verdict': 'APPROVED'}]})
        before = git(self.root, '--git-dir', str(self.remote), 'show-ref')
        svc = self.service()
        self.run_ticks(svc, 20)
        self.assertEqual(svc.store.task('T1')['status'], 'DONE')
        self.assertEqual(svc.store.task('T2')['status'], 'DONE')
        self.assertEqual(git(self.root, '--git-dir', str(self.remote), 'show-ref'), before)
        integration = svc.pipeline.integration_dir('app', 'dev')
        self.assertEqual(git(integration, 'show', 'HEAD:src/a.txt'), 'A')
        self.assertEqual(git(integration, 'show', 'HEAD:other/b.txt'), 'B')
        from orchestrator.core.eventlog import read_events
        self.assertTrue(any(e.get('event') == 'refresh' for e in read_events(self.instance/'logs')))

    def test_m02_disable_survives_late_success(self):
        svc = self.service()
        svc.tick()
        self.assertTrue(self.control(svc, 'service-disable', service='alpha')['ok'])
        svc.reap()
        self.assertEqual(svc.services.status('alpha'), 'DISABLED')

    def test_m02_late_success_does_not_clear_new_quota_even_after_reset(self):
        svc = self.service()
        old = svc.services.get('alpha').get('generation', 0)
        from orchestrator.core.services import WAITING_QUOTA
        svc.services.temporary('alpha', WAITING_QUOTA, 'quota', None, [10])
        self.clock.advance(20)
        svc.services.success('alpha', old)
        self.assertEqual(svc.services.status('alpha'), WAITING_QUOTA)
        svc.services.success('alpha', svc.services.get('alpha')['generation'])
        self.assertEqual(svc.services.status('alpha'), 'AVAILABLE')

    def test_m03_unstarted_task_waiting_budget_visible(self):
        cfg = self.project()
        cfg['limits'] = {'agent_sessions': 0}
        write_json(self.instance / 'project.json', cfg)
        svc = self.service()
        svc.tick()
        self.assertEqual(svc.svc['status'], 'WAITING_BUDGET')
        self.assertEqual(svc.display()[1]['T1'][0], 'WAITING_BUDGET')

    def test_m05_duplicate_development_branch_refused(self):
        plan = self.plan()
        plan['tasks'].append(self.task('T2', ['other/*'], development_branch='work/t1'))
        svc = self.service()
        self.assertTrue(validate_plan(plan, svc.config)[0])

    def test_m06_pre_step_timeout_zero_rc_is_failure(self):
        cfg = {'pre_steps': [{'name': 'pre', 'when_changed': ['x'], 'command': ['fake']}]}
        r = ProcResult(0, self.root/'stdout', self.root/'stderr', 1, timed_out=True)
        with patch('orchestrator.core.validation.run_process', return_value=r):
            got = run_pre_steps(cfg, self.seed, ['x'], self.root, {})
        self.assertNotEqual(got[0]['exit'], 0)

    def test_m06_stop_during_real_pre_step(self):
        marker = self.root/'pre.started'
        cfg = {'pre_steps': [{'name': 'pre', 'when_changed': ['x'], 'command': [sys.executable, '-c',
               f'import pathlib,time;pathlib.Path({str(marker)!r}).touch();time.sleep(60)']}]}
        cancel = threading.Event()
        output = []
        worker = threading.Thread(target=lambda: output.extend(run_pre_steps(cfg, self.seed, ['x'], self.root, {}, cancel)))
        worker.start()
        try:
            deadline = time.monotonic()+10
            while not marker.exists() and time.monotonic() < deadline:
                time.sleep(.05)
            self.assertTrue(marker.exists())
        finally:
            cancel.set()
            worker.join(10)
        self.assertFalse(worker.is_alive())
        self.assertNotEqual(output[0]['exit'], 0)

    def test_m07_safe_mode_blocks_integration(self):
        svc = self.service()
        self.approved(svc)
        t = svc.store.task('T1')
        svc.svc['safe_mode'] = {'reason': 'test'}
        from orchestrator.core.pipeline import Interrupted
        with self.assertRaises(Interrupted):
            svc.pipeline.integrate(svc.task('T1'), t, threading.Event())
        self.assertEqual(self.remote_sha('dev'), self.base)

    def test_m08_stop_is_persisted_before_ack(self):
        svc = self.service()
        svc.request_stop('op', now=True)
        self.assertTrue(read_json(svc.store.state_dir/'service.json')['stop_requested'])


class MigrationRegressions(Env):
    plan = test_migration.Migration.plan
    make_v2 = test_migration.Migration.make_v2
    def test_m04_scope_and_quota(self):
        v2, _ = self.make_v2()
        p = v2/'tasks/T2/state.json'
        t = read_json(p)
        t.update(phase='develop', quota_until=time.time()+3600)
        write_json(p, t)
        new = self.plan()
        new['tasks'][1]['allowed_paths'] = ['lib/c.txt']
        write_json(self.instance/'plan.json', new)
        self.assertEqual(migrate(self.instance, v2, None, True, True, 'op'), 2)
        self.assertEqual(migrate(self.instance, v2, None, True, True, 'op', confirm_scope_change=True), 2)
        new['tasks'][1]['allowed_paths'] = ['lib/*', 'other/*']
        write_json(self.instance/'plan.json', new)
        self.assertEqual(migrate(self.instance, v2, None, True, True, 'op', confirm_scope_change=True), 0)
        svc = self.service(approve=False)
        self.assertEqual(svc.services.status('alpha'), 'WAITING_QUOTA')
        self.assertEqual((svc.pipeline.repo_dir('T2')/'lib/b.txt').read_text(), 'parziale v2')
