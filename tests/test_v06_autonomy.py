"""V06: autonomy level (project.json `autonomy`) applied with the approvals of the tasks.

autonomous: no approval; balanced: approval before the work goes into the project (integrate);
supervised: also before the task starts (start). An explicit `approval_required` in the plan wins;
the level in force when a task starts stays with that task; no `autonomy` = 3.x behavior.
"""
import json
import unittest

from helpers import Env
from test_v03_support import ROOT, V03Case  # noqa: I001
from test_v04_menu import Keys
from orchestrator.core.config import ConfigError, ProjectConfig, load_config
from orchestrator.core.plan import level_approvals, task_approvals
from orchestrator.core.state import DONE, STEP_INTEGRATE
from orchestrator.core.util import read_json, write_json
from orchestrator.ui import menu


class Levels(unittest.TestCase):
    def test_each_level_gives_its_approvals(self):
        self.assertEqual(level_approvals('autonomous'), [])
        self.assertEqual(level_approvals('balanced'), [{'id': 'INTEGRATE', 'role': 'operator', 'stage': 'integrate'}])
        self.assertEqual([ap['stage'] for ap in level_approvals('supervised')], ['start', 'integrate'])
        self.assertEqual(level_approvals(None), [])  # field absent: 3.x behavior

    def test_explicit_approvals_win_even_when_empty(self):
        explicit = [{'id': 'GO', 'role': 'lead', 'stage': 'start'}]
        self.assertEqual(task_approvals({'approval_required': explicit}, 'supervised'), explicit)
        self.assertEqual(task_approvals({'approval_required': []}, 'supervised'), [])
        self.assertEqual(len(task_approvals({}, 'supervised')), 2)

    def test_level_fixed_when_the_task_started(self):
        self.assertEqual(task_approvals({}, 'autonomous', state={'started': True, 'autonomy': 'balanced'}),
                         level_approvals('balanced'))
        # Started before V06: no level was fixed, so no new approval appears.
        self.assertEqual(task_approvals({}, 'supervised', state={'started': True}), [])
        self.assertEqual(task_approvals({}, 'supervised', state={'started': False}), level_approvals('supervised'))

    def test_start_of_the_level_is_not_asked_again_once_started(self):
        # "Before starting": a started task never needs the level's START again (a new plan revision
        # changes the approval keys, it must not stop a task that is already under way).
        self.assertEqual(task_approvals({}, 'balanced', state={'started': True, 'autonomy': 'supervised'}),
                         level_approvals('balanced'))
        # An explicit START written in the plan is not touched.
        explicit = [{'id': 'GO', 'role': 'lead', 'stage': 'start'}]
        self.assertEqual(task_approvals({'approval_required': explicit}, 'supervised',
                                        state={'started': True, 'autonomy': 'supervised'}), explicit)


class Settings(unittest.TestCase):
    def data(self, **over):
        d = json.loads((ROOT / 'examples' / 'generic' / 'project.json').read_text(encoding='utf-8'))
        d.update(over)
        return d

    def test_valid_levels_and_absent_field(self):
        for level in ('autonomous', 'balanced', 'supervised'):
            self.assertEqual(ProjectConfig(self.data(autonomy=level), '.').data['autonomy'], level)
        self.assertNotIn('autonomy', ProjectConfig(self.data(), '.').data)

    def test_unknown_level_is_rejected(self):
        with self.assertRaises(ConfigError) as ctx:
            ProjectConfig(self.data(autonomy='always'), '.')
        self.assertIn('autonomy', str(ctx.exception))

    def test_level_can_change_while_running(self):
        old = ProjectConfig(self.data(autonomy='balanced'), '.')
        self.assertEqual(old.reload_changes(ProjectConfig(self.data(autonomy='supervised'), '.')),
                         ['autonomy: balanced -> supervised'])

    def test_schema_documents_the_field(self):
        schema = json.loads((ROOT / 'schemas' / 'project.schema.json').read_text(encoding='utf-8'))
        self.assertEqual(schema['properties']['autonomy']['enum'], ['autonomous', 'balanced', 'supervised'])


class Engine(Env):
    def setUp(self):
        super().setUp()
        project = read_json(self.instance / 'project.json')
        # The approvals of the level need the first operator role: give it to the operator identity.
        self.assertIn('operator', project['governance']['humans']['op']['roles'])

    def use(self, level=None, plan=None):
        project = self.project() if level is None else self.project(autonomy=level)
        write_json(self.instance / 'project.json', project)
        if plan is not None:
            write_json(self.instance / 'plan.json', plan)

    def activity(self):
        path = self.instance / 'logs' / 'activity.log'
        return path.read_text(encoding='utf-8') if path.exists() else ''

    def questions_in_log(self):
        return [line for line in self.activity().splitlines() if ' QUESTION ' in line]

    def test_absent_level_keeps_the_3x_behavior(self):
        self.use(None)
        svc = self.service()
        self.run_ticks(svc)
        self.assertEqual(self.tstate(svc, 'T1')['status'], DONE)
        self.assertEqual(self.questions_in_log(), [])

    def test_autonomous_asks_nothing(self):
        self.use('autonomous')
        svc = self.service()
        self.run_ticks(svc)
        self.assertEqual(self.tstate(svc, 'T1')['status'], DONE)
        self.assertEqual(self.questions_in_log(), [])

    def test_balanced_asks_before_the_work_goes_into_the_project(self):
        self.use('balanced')
        svc = self.service()
        self.run_ticks(svc)
        state = self.tstate(svc, 'T1')
        self.assertEqual(state['step'], STEP_INTEGRATE)
        self.assertNotEqual(state['status'], DONE)
        self.assertEqual(svc.missing_approvals(svc.task('T1'), 'integrate'), ['INTEGRATE'])
        self.assertEqual(self.remote_sha('dev'), self.base)  # nothing went into the project
        [line] = self.questions_in_log()
        self.assertIn('Task T1 "Task T1"', line)
        self.assertIn('option 4', line)
        # The menu shows the same pending approval and the engine accepts it.
        self.assertEqual([(ap['id'], ap['stage']) for ap in menu.pending_approvals(self.instance)],
                         [('INTEGRATE', 'integrate')])
        self.assertTrue(self.control(svc, 'approve', id='INTEGRATE', task='T1', stage='integrate')['ok'])
        self.run_ticks(svc)
        self.assertEqual(self.tstate(svc, 'T1')['status'], DONE)
        self.assertNotEqual(self.remote_sha('dev'), self.base)
        self.assertEqual(len(self.questions_in_log()), 1)  # announced once

    def test_supervised_asks_before_starting(self):
        self.use('supervised')
        svc = self.service()
        self.run_ticks(svc)
        self.assertFalse((self.tstate(svc, 'T1') or {}).get('started'))
        self.assertEqual(svc.missing_approvals(svc.task('T1'), 'start'), ['START'])
        self.assertEqual([(ap['id'], ap['stage']) for ap in menu.pending_approvals(self.instance)],
                         [('START', 'start')])
        self.assertEqual(len(self.questions_in_log()), 1)
        self.assertTrue(self.control(svc, 'approve', id='START', task='T1', stage='start')['ok'])
        self.run_ticks(svc)
        self.assertEqual(self.tstate(svc, 'T1')['step'], STEP_INTEGRATE)
        self.assertEqual(svc.missing_approvals(svc.task('T1'), 'integrate'), ['INTEGRATE'])
        self.assertEqual(len(self.questions_in_log()), 2)
        self.assertTrue(self.control(svc, 'approve', id='INTEGRATE', task='T1', stage='integrate')['ok'])
        self.run_ticks(svc)
        self.assertEqual(self.tstate(svc, 'T1')['status'], DONE)

    def test_supervised_new_plan_revision_does_not_stop_a_started_task(self):
        self.use('supervised')
        svc = self.service()
        self.run_ticks(svc, 2)
        self.assertTrue(self.control(svc, 'approve', id='START', task='T1', stage='start')['ok'])
        self.run_ticks(svc, 1)
        self.assertTrue(self.tstate(svc, 'T1')['started'])
        self.assertNotEqual(self.tstate(svc, 'T1')['step'], STEP_INTEGRATE)
        # The normal flow: a task added from the menu installs a new plan revision.
        new = json.loads(json.dumps(svc.plan))
        new['tasks'].append(self.task('T2', ['other/*']))
        self.assertTrue(self.control(svc, 'plan-apply', plan=new, reason='new task')['ok'])
        self.assertEqual(svc.missing_approvals(svc.task('T1'), 'start'), [])
        self.assertEqual(svc.missing_approvals(svc.task('T2'), 'start'), ['START'])  # T2 has not started
        pending = [(ap['task'], ap['id']) for ap in menu.pending_approvals(self.instance)]
        self.assertNotIn(('T1', 'START'), pending)
        self.assertIn(('T2', 'START'), pending)
        self.run_ticks(svc)
        state = self.tstate(svc, 'T1')
        self.assertEqual(state['step'], STEP_INTEGRATE)  # T1 went on, it did not stop for START again
        self.assertEqual(svc.missing_approvals(svc.task('T1'), 'integrate'), ['INTEGRATE'])
        # T1 was asked twice in all: START before it started, then INTEGRATE (never START again).
        t1 = [line for line in self.questions_in_log() if 'Task T1 ' in line]
        self.assertEqual(len(t1), 2, self.questions_in_log())
        self.assertTrue(self.control(svc, 'approve', id='INTEGRATE', task='T1', stage='integrate')['ok'])
        self.run_ticks(svc)
        self.assertEqual(self.tstate(svc, 'T1')['status'], DONE)

    def test_explicit_approvals_in_the_plan_win(self):
        plan = self.plan()
        plan['tasks'][0]['approval_required'] = []
        self.use('supervised', plan)
        svc = self.service()
        self.run_ticks(svc)
        self.assertEqual(self.tstate(svc, 'T1')['status'], DONE)

    def test_a_change_applies_to_tasks_not_started_yet(self):
        plan = self.plan()
        plan['tasks'].append(self.task('T2', ['other/*'], deps=['T1']))
        self.use('balanced', plan)
        svc = self.service()
        self.run_ticks(svc)
        self.assertEqual(self.tstate(svc, 'T1')['step'], STEP_INTEGRATE)
        self.assertEqual(self.tstate(svc, 'T1')['autonomy'], 'balanced')
        # Changed while T1 is running and T2 has not started yet.
        self.use('autonomous')
        self.run_ticks(svc, 2)
        self.assertEqual(svc.config.data['autonomy'], 'autonomous')
        self.assertEqual(svc.missing_approvals(svc.task('T1'), 'integrate'), ['INTEGRATE'])  # still asked
        self.assertTrue(self.control(svc, 'approve', id='INTEGRATE', task='T1', stage='integrate')['ok'])
        self.set_scenario({'code': [{'write': {'other/b.txt': 'B'}, 'status': 'DONE'}],
                           'review': [{'verdict': 'APPROVED'}]})
        self.run_ticks(svc, 24)
        self.assertEqual(self.tstate(svc, 'T1')['status'], DONE)
        self.assertEqual(self.tstate(svc, 'T2')['status'], DONE)  # no approval under the new level
        self.assertEqual(self.tstate(svc, 'T2')['autonomy'], 'autonomous')


class MenuAndCommands(V03Case):
    """The menu (New task, Project settings) and ork questions with the autonomy level."""

    def set_level(self, level):
        project = json.loads((self.instance / 'project.json').read_text(encoding='utf-8'))
        project['autonomy'] = level
        (self.instance / 'project.json').write_text(json.dumps(project), encoding='utf-8')

    def install(self, plan, rev=1):
        from orchestrator.core.plan import plan_hash
        self.write_state('plan/current.json', plan)
        self.write_state('service.json', {'project_name': 'Demo', 'plan': {'rev': rev, 'sha': plan_hash(plan)}})

    def example_plan(self):
        return json.loads((ROOT / 'examples' / 'generic' / 'plan.json').read_text(encoding='utf-8'))

    def test_new_task_gets_the_approvals_of_the_level(self):
        self.set_level('supervised')
        (self.instance / 'plan.json').write_text(json.dumps(self.example_plan()), encoding='utf-8')
        answers = ('Report', 'Print the report', 'It prints', '', '', '', '')
        self.assertEqual(self.ork('menu', stdin=Keys('6', *answers, 'y', '0')), 0)
        self.assertIn('Your approval is asked before it starts and before it goes into your project', self.text)
        plan = json.loads((self.instance / 'plan.json').read_text(encoding='utf-8'))
        new = plan['tasks'][-1]
        # Not written in the task: the level applies until the task starts, also after a change.
        self.assertNotIn('approval_required', new)
        self.install(plan)
        pending = [(ap['task'], ap['id']) for ap in menu.pending_approvals(self.instance)]
        self.assertIn((new['id'], 'START'), pending)
        self.set_level('balanced')
        self.assertNotIn((new['id'], 'START'), [(ap['task'], ap['id']) for ap in menu.pending_approvals(self.instance)])

    def test_project_settings_change_the_level(self):
        self.set_level('balanced')
        self.assertEqual(self.ork('menu', stdin=Keys('7', '1', '3', 'y', '0')), 0)
        self.assertIn('How much Orchestrator asks you: balanced.', self.text)
        self.assertIn('Saved: "supervised". It applies to the tasks that have not started yet', self.text)
        self.assertEqual(load_config(self.instance).data['autonomy'], 'supervised')

    def test_project_settings_without_change(self):
        before = (self.instance / 'project.json').read_bytes()
        self.assertEqual(self.ork('menu', stdin=Keys('7', '', '0')), 0)
        self.assertIn('How much Orchestrator asks you: not set', self.text)
        self.assertEqual(self.ork('menu', stdin=Keys('7', '1', '2', 'n', '0')), 0)
        self.assertEqual((self.instance / 'project.json').read_bytes(), before)

    def test_questions_command_lists_waiting_approvals(self):
        self.set_level('supervised')
        plan = self.example_plan()
        self.install(plan)
        self.assertEqual(self.ork('questions'), 0)
        self.assertIn('approval(s) waiting for you', self.text)
        self.assertIn(f"Approval for task {plan['tasks'][0]['id']}", self.text)
        self.assertIn('Give it with: ork menu, then choice 4', self.text)

    def test_questions_command_without_level_is_unchanged(self):
        self.install(self.example_plan())
        self.assertEqual(self.ork('questions'), 0)
        self.assertNotIn('approval(s)', self.text)
        self.assertIn('No questions are waiting', self.text)


if __name__ == '__main__':
    unittest.main()
