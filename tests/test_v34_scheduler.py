"""V34: a suspended task does not hold the others; status and progress say what waits for what."""
import contextlib
import io
import threading
from unittest.mock import patch

from helpers import Env, unittest, write_json
from orchestrator.core.eventlog import read_events
from orchestrator.core.plan import conflict_text, tasks_by_id, validate_plan
from orchestrator.core.reports import dashboard_html, progress_md
from orchestrator.core.service import Hold, Job
from orchestrator.core.state import new_task_state


class SchedulerCase(Env):
    def started(self, svc, tid, **fields):
        state = new_task_state(tid)
        state.update(started=True, **fields)
        svc.store.save_task(state)
        return state

    def suspend(self, svc, tid):
        result = self.control(svc, 'task-suspend', task=tid, reason='not now')
        self.assertTrue(result['ok'], result)

    def progress(self):
        return (self.instance / 'PROGRESS.md').read_text(encoding='utf-8')

    def dashboard(self):
        return (self.instance / 'dashboard.html').read_text(encoding='utf-8')

    def status_text(self):
        from orchestrator.cli import cmd_status
        out = io.StringIO()
        with contextlib.redirect_stdout(out), \
                patch('orchestrator.adapters.provider_limits.read_limits', return_value={}):
            cmd_status(self.instance)
        return out.getvalue()


class Suspended(SchedulerCase):
    def plan(self):
        return {'schema_version': 1, 'priorities': ['P1', 'P2'],
                'tasks': [self.task('T1', ['src/*']), self.task('T2', ['src/lib/*'], prio='P2')]}

    def test_suspended_started_task_does_not_reserve_its_scope(self):
        self.set_scenario({'code': [{'write': {'src/lib/b.txt': 'B'}, 'status': 'DONE'}],
                           'review': [{'verdict': 'APPROVED'}]})
        svc = self.service()
        before = self.started(svc, 'T1', status='READY', step='review')
        self.suspend(svc, 'T1')
        self.run_ticks(svc, 8)
        self.assertEqual(self.tstate(svc, 'T2')['status'], 'DONE')
        self.assertEqual(self.tstate(svc, 'T1'), before)      # its work is kept as it was

    def test_without_suspension_the_scope_is_still_reserved(self):
        svc = self.service()
        self.started(svc, 'T1', status='BLOCKED_TECHNICAL')
        self.run_ticks(svc, 3)
        self.assertIsNone(self.tstate(svc, 'T2'))
        self.assertEqual(svc.waiting_tasks(), {'T2': 'waits for T1: both change src/lib/*'})

    def test_status_suspended_saved_in_the_task_counts_too(self):
        svc = self.service()
        self.started(svc, 'T1', status='SUSPENDED')
        svc.tick()
        self.assertIn('T2', svc.jobs)

    def test_running_step_of_a_suspended_task_reserves_until_it_ends(self):
        svc = self.service()
        state = self.started(svc, 'T1', status='REVIEWING', step='review')
        self.suspend(svc, 'T1')
        svc.jobs['T1'] = Job('T1', 'review', svc.task('T1'), state, 0.0, threading.Event())
        self.assertEqual(svc.waiting_tasks(), {'T2': 'waits for T1: both change src/lib/*'})
        svc.dispatch()
        self.assertEqual(list(svc.jobs), ['T1'])
        del svc.jobs['T1']
        svc.dispatch()
        self.assertEqual(list(svc.jobs), ['T2'])

    def test_leftover_process_of_a_suspended_task_reserves(self):
        svc = self.service()
        self.started(svc, 'T1', status='READY')
        self.suspend(svc, 'T1')
        svc._process_holds = {'T1': [{'marker': 'm', 'cwd': str(svc.pipeline.task_dir('T1'))}]}
        self.assertEqual(svc.waiting_tasks(), {'T2': 'waits: a process left by T1 has not ended yet'})
        svc._process_holds = {}

    def test_suspended_request_during_a_step_applies_when_the_step_ends(self):
        self.set_scenario({'code': [{'write': {'src/a.txt': 'part'}, 'status': 'CANDIDATE'},
                                    {'write': {'src/lib/b.txt': 'B'}, 'status': 'DONE'}],
                           'review': [{'verdict': 'APPROVED'}]})
        svc = self.service()
        svc.tick()
        self.assertEqual(list(svc.jobs), ['T1'])
        self.assertTrue(self.control(svc, 'task-suspend', task='T1', reason='not now').get('deferred'))
        self.run_ticks(svc, 8)
        self.assertEqual(svc.task('T1')['status'], 'suspended')
        self.assertEqual(self.tstate(svc, 'T2')['status'], 'DONE')

    def test_suspended_task_waiting_for_review_does_not_use_the_review_limit(self):
        project = self.project()
        project['workers']['max_unreviewed_candidates'] = 1
        write_json(self.instance / 'project.json', project)
        svc = self.service()
        self.started(svc, 'T1', status='READY', step='review')
        svc.services.temporary('beta', 'TEMPORARILY_UNAVAILABLE', 'offline', None, [600], 'T1')
        svc.tick()
        self.assertEqual(svc.waiting_tasks()['T2'], 'waits: T1 must be reviewed first and beta is not available')
        self.suspend(svc, 'T1')
        svc.tick()
        self.assertIn('T2', svc.jobs)


class Reasons(SchedulerCase):
    """T1 has started and waits for a manual task; T2 and T3 are ready but share files with T1."""

    def plan(self):
        tasks = [self.task('T0', ['doc/*'], status='manual'), self.task('T1', ['core/engine.py', 'lib/*'], deps=['T0']),
                 self.task('T2', ['core/*']), self.task('T3', ['lib/a.py', 'lib/b.py'], shared_resources=['db']),
                 self.task('T4', ['web/*'], deps=['T0'])]
        tasks[1]['shared_resources'] = ['db']
        return {'schema_version': 1, 'priorities': ['P1'], 'tasks': tasks}

    LINES = ['T2 waits for T1: both change core/engine.py',
             'T3 waits for T1: both change lib/a.py, lib/b.py and both use db']

    def idle(self):
        svc = self.service()
        self.started(svc, 'T1', status='READY')
        svc.tick()
        self.assertEqual(svc.svc['status'], 'IDLE')
        return svc

    def test_idle_says_which_task_waits_for_which_and_why(self):
        svc = self.idle()
        self.assertEqual(svc.svc['status_reason'].split('\n  '), ['no task can start now', *self.LINES])
        self.assertEqual(svc.store.service()['waiting_tasks'], self.LINES)

    def test_status_command_shows_one_line_per_task(self):
        self.idle()
        lines = [line.strip() for line in self.status_text().splitlines()]
        for expected in self.LINES:
            self.assertEqual(lines.count(expected), 1, lines)

    def test_progress_and_dashboard_show_the_same_lines(self):
        self.idle()
        lines = self.progress().splitlines()
        for expected in self.LINES:
            self.assertEqual(lines.count('- ' + expected), 1, lines)
            self.assertIn(f'<li>{expected}</li>', self.dashboard())
        row = next(line for line in lines if line.startswith('| T2 '))
        self.assertIn('| READY | waits for T1: both change core/engine.py |', row)
        self.assertNotIn('T4 waits', self.progress())   # not ready: a dependency is missing

    def test_activity_record_of_idle_names_the_blockers_on_one_line(self):
        def records():
            return [r['message'] for r in read_events(self.instance / 'logs') if r.get('event') == 'status']
        svc = self.idle()
        self.run_ticks(svc, 3)
        [message] = records()                     # once, not at every turn
        self.assertNotIn('\n', message)
        for expected in self.LINES:
            self.assertIn(expected, message)
        self.assertTrue(self.control(svc, 'task-suspend', task='T3', reason='later')['ok'])
        self.run_ticks(svc, 2)
        self.assertEqual(len(records()), 2)       # what waits has changed: said again
        self.assertNotIn('T3', records()[-1])

    def test_every_blocker_is_named(self):
        svc = self.idle()
        self.started(svc, 'T3', status='BLOCKED_TECHNICAL')
        svc.task('T2')['allowed_paths'].append('lib/a.py')
        self.assertEqual(svc.waiting_tasks()['T2'],
                         'waits for T1: both change core/engine.py, lib/a.py; and for T3: both change lib/a.py')

    def test_lines_disappear_when_paused_or_stopped(self):
        svc = self.idle()
        self.assertTrue(self.control(svc, 'pause')['ok'])
        svc.tick()
        self.assertNotIn('waiting_tasks', svc.svc)
        self.assertNotIn('waits for', self.progress())
        self.assertTrue(self.control(svc, 'resume')['ok'])
        svc.tick()
        self.assertEqual(svc.svc['waiting_tasks'], self.LINES)
        svc.shutdown()
        saved = svc.store.service()
        self.assertNotIn('waiting_tasks', saved)
        self.assertNotIn('waits for', saved['status_reason'] + self.progress())

    def test_reports_accept_a_state_saved_by_an_earlier_version(self):
        args = ({'status': 'IDLE', 'status_reason': 'x'}, {'tasks': []}, {}, {}, [], {})
        self.assertNotIn('cannot start yet', progress_md(*args, 0) + dashboard_html(*args, [], 0, set()))


class Limits(SchedulerCase):
    def plan(self):
        return {'schema_version': 1, 'priorities': ['P1', 'P2'],
                'tasks': [self.task('T0', ['doc/*']), self.task('T1', ['src/*']),
                          self.task('T2', ['lib/*'], deps=['T0'], prio='P2')]}

    def service(self, sessions=1, **limits):
        project = self.project(limits=limits)
        project['agents']['alpha']['max_sessions'] = sessions
        write_json(self.instance / 'project.json', project)
        svc = super().service()
        self.started(svc, 'T0', status='DONE', step=None, integrated_sha=self.base)
        return svc

    def test_busy_limits_are_told_without_a_git_check(self):
        for sessions, text in ((1, 'waits: alpha is busy with other tasks (limit: 1 at a time)'),
                               (2, 'waits for a free development slot (limit: 1)')):
            with self.subTest(sessions=sessions):
                svc = self.service(sessions)
                svc.store.task_path('T1').unlink(missing_ok=True)
                with patch.object(svc.pipeline, 'contains') as probe:
                    svc.tick()
                    probe.assert_not_called()
                self.assertEqual(list(svc.jobs), ['T1'])
                self.assertEqual(svc.svc['status_reason'], f'T1:develop\n  T2 {text}')
                self.assertIn(f'- T2 {text}', self.progress())
                svc.release()

    def test_budget_limit_is_told_and_notified_once(self):
        svc = self.service(agent_sessions=0)
        self.run_ticks(svc, 3)
        self.assertEqual(svc.svc['status'], 'WAITING_BUDGET')
        self.assertIn('T1 waits: the limit of 0 AI sessions is reached', self.progress())
        reached = [r for r in read_events(self.instance / 'logs') if r.get('event') == 'budget_reached']
        self.assertEqual(len(reached), 1)

    def test_unavailable_service_is_told(self):
        svc = self.service()
        svc.services.temporary('alpha', 'WAITING_QUOTA', 'limit', None, [600], 'T1')
        svc.tick()
        self.assertEqual(svc.waiting_tasks()['T1'], 'waits: alpha has reached its usage limit')


class OneSelection(SchedulerCase):
    """Dispatch, status and progress use the same function."""

    def plan(self):
        return {'schema_version': 1, 'priorities': ['P1'],
                'tasks': [self.task('T1', ['src/*']), self.task('T2', ['lib/*'])]}

    def test_one_decision_changes_dispatch_status_and_progress_together(self):
        svc = self.service()
        real = svc.selection

        def selection(states, probe=True):
            for tid, task, s, step, hold in real(states, probe):
                yield tid, task, s, step, Hold('conflict', 'x', 'waits for the test') if tid == 'T1' else hold
        with patch.object(svc, 'selection', selection):
            svc.tick()
            _, shown = svc.display()
        self.assertEqual(list(svc.jobs), ['T2'])
        self.assertEqual(svc.svc['waiting_tasks'], ['T1 waits for the test'])
        self.assertEqual(shown['T1'], ('READY', 'waits for the test'))
        self.assertIn('- T1 waits for the test', self.progress())

    def test_reading_the_decisions_changes_nothing(self):
        project = self.project()
        project['agents']['alpha']['quota']['min_remaining_percent'] = 10
        write_json(self.instance / 'project.json', project)
        svc = self.service()
        saved = svc.store.tasks()
        with patch.object(svc.pipeline, 'contains') as probe, \
                patch.object(svc.adapter('alpha'), 'development_wait') as ask, \
                patch.object(svc.store, 'save_task') as save:
            self.assertEqual(svc.waiting_tasks(), {})
            svc.display()
        for call in (probe, ask, save):
            call.assert_not_called()
        self.assertEqual(svc.store.tasks(), saved)
        self.assertEqual(svc.jobs, {})


class PlanWarnings(SchedulerCase):
    def plan(self):
        return {'schema_version': 1, 'priorities': ['P1'],
                'tasks': [self.task('T1', ['src/*']), self.task('T2', ['src/a.txt'])]}

    def pairs(self, warnings):
        return [w.split(' can be active')[0] for w in warnings]

    def test_only_new_pairs_are_reported(self):
        svc = self.service()
        new = self.plan()
        new['tasks'].append(self.task('T3', ['src/b.txt']))
        self.assertEqual(self.pairs(validate_plan(new, svc.config)[1]), ['T1 and T2', 'T1 and T3'])
        self.assertEqual(self.pairs(validate_plan(new, svc.config, previous=self.plan())[1]), ['T1 and T3'])
        result = self.control(svc, 'plan-apply', plan=new, reason='one more task')
        self.assertTrue(result['ok'], result)
        self.assertEqual(self.pairs(result['warnings']), ['T1 and T3'])
        result = self.control(svc, 'scope-add', task='T2', paths=['doc/x.txt'], reason='wider')
        self.assertEqual(result['warnings'], [])

    def test_first_installation_reports_every_pair(self):
        self.service()
        found = [r['message'] for r in read_events(self.instance / 'logs') if r.get('event') == 'plan_warning']
        self.assertEqual(self.pairs(found), ['T1 and T2'])

    def test_pair_no_longer_ordered_by_a_dependency_is_new(self):
        old = self.plan()
        old['tasks'][1]['depends_on'] = ['T1']
        self.assertEqual(self.pairs(validate_plan(self.plan(), previous=old)[1]), ['T1 and T2'])

    def test_conflict_text_names_the_precise_paths(self):
        tasks = tasks_by_id({'tasks': [self.task('A', ['core/service.py']), self.task('B', ['core/*', 'core/service.py']),
                                       self.task('C', [f'core/{n}.py' for n in range(5)]),
                                       self.task('D', ['core/*'], repository='other')]})
        self.assertEqual(conflict_text(tasks['A'], tasks['B']), 'both change core/service.py')
        self.assertEqual(conflict_text(tasks['B'], tasks['C']),
                         'both change core/0.py, core/1.py, core/2.py and 2 more')
        self.assertEqual(conflict_text(tasks['A'], tasks['D']), '')


if __name__ == '__main__':
    unittest.main()
