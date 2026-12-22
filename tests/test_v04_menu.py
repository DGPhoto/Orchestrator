"""V04: numbered menu. Whole sessions are scripted through injected input and output."""
import io
import json
import unittest
from pathlib import Path
from unittest.mock import patch

from test_v03_support import ROOT, V03Case  # noqa: I001  (sets up the test environment first)
from helpers import Env
from orchestrator import cli
from orchestrator.core import controlauth
from orchestrator.core.config import load_config
from orchestrator.core.plan import plan_hash, validate_plan
from orchestrator.core.util import ProcessLock, write_json
from orchestrator.ui import commands, menu

BLUE = '\033[34m'


class Terminal(io.StringIO):
    """A stream that says it is a terminal, as when a person double-clicks the icon."""

    def isatty(self):
        return True


class Keys:
    """Scripted keyboard: each item is a line, or an exception raised at that read."""

    def __init__(self, *items):
        self.items = list(items)

    def readline(self):
        if not self.items:
            return ''
        item = self.items.pop(0)
        if isinstance(item, BaseException):
            raise item
        if callable(item):
            item = item()
        return item + '\n'

    def isatty(self):
        return False


def interrupt():
    raise KeyboardInterrupt


class MenuCase(V03Case):
    def session(self, *lines, **over):
        over.setdefault('stdin', Keys(*lines))
        return self.ork('menu', **over)

    def inbox(self):
        return [json.loads(p.read_text(encoding='utf-8'))
                for p in sorted((self.instance / 'control' / 'inbox').glob('*.json'))]

    def menus_shown(self):
        return self.text.count('Choose a number and press Enter:')

    def write_questions(self, *items):
        path = self.instance / 'questions' / 'questions.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({'items': list(items)}), encoding='utf-8')

    def install_plan(self, plan, rev=3):
        self.write_state('plan/current.json', plan)
        self.write_state('service.json', {'project_name': 'Demo', 'plan': {'rev': rev, 'sha': plan_hash(plan)}})

    def engine_running(self, *hooks):
        """A running engine: each hook runs while the menu waits."""
        lock = ProcessLock(self.instance / 'instance.lock')
        self.assertTrue(lock.try_acquire())
        self.addCleanup(lock.release)
        self.clock.hooks.extend(hooks)

    def key(self, action, line):
        """A key press before which something else happens on the computer."""
        return lambda: (action(), line)[1]

    def example_plan(self):
        return json.loads((ROOT / 'examples' / 'generic' / 'plan.json').read_text(encoding='utf-8'))


class OpensTheMenu(MenuCase):
    def test_orch_alone_in_a_terminal_opens_the_menu(self):
        self.out = Terminal()
        self.assertEqual(self.orch_default(stdin=Terminal('0\n'), stdout=self.out), 0)
        self.assertIn('Orchestrator menu', self.text)
        self.assertIn('Goodbye', self.text)
        self.assertNotIn('Orchestrator commands:', self.text)

    def test_orch_alone_without_a_terminal_still_shows_the_help(self):
        # Scripts and pipes cannot answer a menu: they keep getting the command list.
        self.assertEqual(self.orch_default(stdin=Terminal('0\n')), 0)
        self.assertIn('Orchestrator commands:', self.text)
        self.assertNotIn('Orchestrator menu', self.text)

    def test_orch_menu_lists_the_choices_of_the_design(self):
        self.assertEqual(self.session('0'), 0)
        for line in ('1) Start', '2) Stop', '3) Status', '4) Questions and approvals (0)', '5) Show log',
                     '6) New task', '7) Project settings', '8) New project', '9) Check my computer (doctor)',
                     '0) Exit'):
            self.assertIn(line, self.text)
        self.assertIn('menu - project: instance', self.text)

    def test_launcher_entry_point_reaches_the_menu(self):
        self.out = Terminal()
        ctx = self.system(stdin=Terminal('0\n'), stdout=self.out)
        with patch('orchestrator.ui.commands.System', lambda: ctx):
            self.assertEqual(cli.main(['ork', '--instance', str(self.instance)]), 0)
        self.assertIn('Orchestrator menu', self.text)

    def test_help_names_the_menu(self):
        self.assertIn('ork menu', commands.HELP)
        [line] = [x for x in commands.HELP.splitlines() if 'ork menu' in x]
        self.assertNotIn('later version', line)


class InputHandling(MenuCase):
    def test_invalid_choices_show_a_message_and_the_menu_again(self):
        self.assertEqual(self.session('x', '', '12', '0'), 0)
        self.assertIn('"x" is not a choice. Type one of the numbers from 0 to 9', self.text)
        self.assertIn('You did not type a number. Type one of the numbers from 0 to 9', self.text)
        self.assertIn('"12" is not a choice', self.text)
        self.assertEqual(self.menus_shown(), 4)
        self.assertNotIn('Traceback', self.text)

    def test_end_of_input_exits_cleanly(self):
        self.assertEqual(self.session(), 0)
        self.assertEqual(self.menus_shown(), 1)
        self.assertNotIn('Traceback', self.text)

    def test_end_of_input_inside_a_choice_exits_cleanly(self):
        self.write_questions({'id': 'Q-001', 'status': 'open', 'problem': 'Go?', 'recipient': 'human'})
        self.assertEqual(self.session('4', '1'), 0)
        self.assertFalse((self.instance / 'control' / 'inbox').exists())
        self.assertNotIn('Traceback', self.text)

    def test_ctrl_c_at_the_menu_exits_cleanly(self):
        self.assertEqual(self.session(KeyboardInterrupt()), 0)
        self.assertIn('Goodbye', self.text)
        self.assertNotIn('Traceback', self.text)

    def test_ctrl_c_inside_a_choice_goes_back_to_the_menu(self):
        (self.instance / 'plan.json').write_text(json.dumps(self.example_plan()), encoding='utf-8')
        before = (self.instance / 'plan.json').read_text(encoding='utf-8')
        self.assertEqual(self.session('6', 'Title', KeyboardInterrupt(), '0'), 0)
        self.assertIn('Cancelled. Back to the menu.', self.text)
        self.assertEqual(self.menus_shown(), 2)
        self.assertEqual((self.instance / 'plan.json').read_text(encoding='utf-8'), before)

    def test_ctrl_c_after_sending_does_not_say_cancelled(self):
        self.write_questions({'id': 'Q-001', 'status': 'open', 'problem': 'Go?', 'recipient': 'human'})
        self.engine_running(interrupt)
        self.assertEqual(self.session('4', '1', 'Yes', 'y', '', '0'), 0)
        self.assertEqual([r['cmd'] for r in self.inbox()], ['answer'])
        self.assertIn('The request was already sent and cannot be taken back', self.text)
        self.assertNotIn('Cancelled', self.text)
        self.assertNotIn('Traceback', self.text)

    def test_ctrl_c_while_starting_says_that_it_was_launched(self):
        self.clock.hooks.append(interrupt)
        self.assertEqual(self.session('1', '0'), 0)
        self.assertEqual(len(self.popen_calls), 1)
        self.assertIn('Orchestrator was already launched (process 4242)', self.text)
        self.assertNotIn('Cancelled', self.text)
        self.assertEqual(self.menus_shown(), 2)

    def test_disk_errors_are_explained_and_the_menu_continues(self):
        self.write_questions({'id': 'Q-001', 'status': 'open', 'problem': 'Go?', 'recipient': 'human'})
        with patch('orchestrator.cli.post', side_effect=OSError(28, 'No space left on device')):
            self.assertEqual(self.session('4', '1', 'Yes', 'y', '0'), 0)
        self.assertIn('A file could not be read or written (OSError: [Errno 28] No space left on device)', self.text)
        self.assertEqual(self.menus_shown(), 2)

    def test_errors_are_red_with_a_hint_and_the_menu_continues(self):
        with patch('orchestrator.ui.term.supports_color', return_value=True):
            self.assertEqual(self.orch_default('menu', stdin=Keys('3', '0')), 0)
        self.assertIn('\033[31mNo project is selected. Create one with: ork new-project', self.text)
        self.assertIn('no project found: choose 8', self.text)
        self.assertEqual(self.menus_shown(), 2)


class ReusesTheSimpleCommands(MenuCase):
    def test_status_doctor_settings_and_new_project(self):
        self.assertEqual(self.session('3', '9', '7', '', '8', '0'), 0)
        self.assertIn('Status: Show what is happening right now.', self.text)
        self.assertIn('Orchestrator: stopped', self.text)
        self.assertIn('Python 3.12.1', self.text)
        self.assertIn('Project folder: ' + str(self.instance), self.text)
        self.assertIn('Automatic checks: test', self.text)
        self.assertIn(str(self.instance / 'project.json'), self.text)
        self.assertIn('No AI assistant was found', self.text)
        self.assertIn('No project was created', self.text)
        self.assertEqual(self.menus_shown(), 5)

    def test_start_uses_the_background_start(self):
        self.assertEqual(self.session('1', '0'), 0)
        [(argv, _)] = self.popen_calls
        self.assertEqual(argv[-2:], ['supervise', '--approve-plan'])
        self.assertEqual(len(self.window_calls), 1)

    def test_show_log_returns_to_the_menu_after_ctrl_c(self):
        self.write_activity('2026-12-21 15:04:05 +01:00  OK        Task T03 "Login page" finished and merged.')
        self.clock.hooks.append(interrupt)
        self.assertEqual(self.session('5', '0'), 0)
        self.assertIn('Login page', self.text)
        self.assertEqual(self.menus_shown(), 2)

    def test_stop_asks_before_stopping(self):
        self.assertEqual(self.session('2', '0'), 0)
        self.assertIn('Orchestrator is not running.', self.text)
        lock = ProcessLock(self.instance / 'instance.lock')
        self.assertTrue(lock.try_acquire())
        self.addCleanup(lock.release)
        self.assertEqual(self.session('2', 'n', '0'), 0)
        self.assertIn('Stop Orchestrator?', self.text)
        self.assertIn('Nothing was changed.', self.text)
        self.assertEqual(self.inbox(), [])
        self.clock.hooks.append(lock.release)  # the engine stops while the menu waits
        self.assertEqual(self.session('2', 'y', '0'), 0)
        self.assertEqual([r['cmd'] for r in self.inbox()], ['stop'])
        self.assertIn('Orchestrator stopped.', self.text)


class Questions(MenuCase):
    def setUp(self):
        super().setUp()
        self.write_questions(
            {'id': 'Q-007', 'status': 'open', 'task': 'T03', 'created': '2026-12-21T08:05:00Z',
             'problem': 'Which colour for the buttons?\nThe old one is hard to read.',
             'context': 'The page is used at night.', 'alternatives': ['Blue', 'Dark green'],
             'recommendation': 'Blue', 'recipient': 'human'},
            {'id': 'Q-008', 'status': 'open', 'problem': 'May the report be printed?', 'recipient': 'human'},
            {'id': 'Q-001', 'status': 'answered', 'problem': 'Old question', 'recipient': 'human'})

    def test_count_and_full_text_in_blue_with_options(self):
        with patch('orchestrator.ui.term.supports_color', return_value=True):
            self.out = Terminal()
            self.assertEqual(self.session('4', '', '0', stdout=self.out), 0)
        self.assertIn('4) Questions and approvals (2)', self.text)
        self.assertIn(BLUE + '1) Question Q-007 about task T03 (asked 2026-12-21 08:05:00 +00:00)', self.text)
        self.assertIn(BLUE + '   Which colour for the buttons?', self.text)
        self.assertIn(BLUE + '   The old one is hard to read.', self.text)
        self.assertIn('The page is used at night.', self.text)
        self.assertIn(BLUE + '     1. Blue', self.text)
        self.assertIn(BLUE + '     2. Dark green', self.text)
        self.assertIn('Suggested answer: Blue', self.text)
        self.assertIn('2) Question Q-008 about the whole project', self.text)
        self.assertNotIn('Old question', self.text)
        self.assertFalse((self.instance / 'control' / 'inbox').exists())

    def test_answer_by_option_number_after_confirmation(self):
        self.assertEqual(self.session('4', '1', '2', 'y', '', '0'), 0)
        [req] = self.inbox()
        self.assertEqual((req['cmd'], req['by'], req['args']['question'], req['args']['text']),
                         ('answer', 'human', 'Q-007', 'Dark green'))
        self.assertTrue(controlauth.verify(self.instance, req))
        self.assertIn('Your answer to Q-007: Dark green', self.text)
        self.assertIn('Send this answer?', self.text)
        self.assertIn('Your answer was saved.', self.text)

    def test_answer_in_words_and_wrong_option_number(self):
        self.assertEqual(self.session('4', '1', '7', 'Use the company colours', 'y', '', '0'), 0)
        self.assertIn('There is no option 7. Choose from 1 to 2, or write your answer in words.', self.text)
        [req] = self.inbox()
        self.assertEqual(req['args']['text'], 'Use the company colours')

    def test_a_number_is_a_plain_answer_when_there_are_no_options(self):
        self.assertEqual(self.session('4', '2', '3', 'y', '', '0'), 0)
        [req] = self.inbox()
        self.assertEqual((req['args']['question'], req['args']['text']), ('Q-008', '3'))

    def test_nothing_is_sent_without_confirmation(self):
        self.assertEqual(self.session('4', '1', '1', 'n', '9', '', '0'), 0)
        self.assertIn('Nothing was changed.', self.text)
        self.assertIn('"9" is not in the list. Type a number from 1 to 2.', self.text)
        self.assertFalse((self.instance / 'control' / 'inbox').exists())


class Approvals(MenuCase):
    def setUp(self):
        super().setUp()
        plan = self.example_plan()
        plan['tasks'][0]['approval_required'] = [{'id': 'OK-START', 'role': 'operator', 'stage': 'start'},
                                                 {'id': 'OK-MERGE', 'role': 'operator', 'stage': 'integrate'},
                                                 {'id': 'LEGAL', 'role': 'lawyer'}]
        self.install_plan(plan)
        given = json.dumps([3, 'A1', 'LEGAL', 'start'], separators=(',', ':'))
        self.write_state('approvals.json', {given: {'by': 'human'}})
        self.write_state('tasks/A1.json', {'status': 'READY', 'step': 'integrate'})

    def test_approval_to_integrate_waits_until_the_work_is_ready(self):
        path = self.instance / 'state' / 'tasks' / 'A1.json'
        for state in (None, {'status': 'READY', 'step': 'develop'}, {'status': 'REVIEWING', 'step': 'review'}):
            path.unlink(missing_ok=True)
            if state:
                self.write_state('tasks/A1.json', state)
            self.assertEqual(self.session('4', '', '0'), 0)
            self.assertIn('4) Questions and approvals (1)', self.text)
            self.assertNotIn('OK-MERGE', self.text)
            self.assertNotIn('finished work', self.text)
        self.write_state('tasks/A1.json', {'status': 'BLOCKED_HUMAN', 'step': 'integrate'})
        self.assertEqual([ap['id'] for ap in menu.pending_approvals(self.instance)], ['OK-START', 'OK-MERGE'])

    def test_no_approval_while_a_plan_change_is_waiting(self):
        cli.post(self.instance, 'priority-set', 'human', {'task': 'A1', 'priority': 'P1'})
        self.assertEqual(self.session('4', '1', '0'), 0)
        self.assertIn('would count for a plan you have not seen', self.text)
        self.assertEqual([r['cmd'] for r in self.inbox()], ['priority-set'])

    def test_plan_change_arriving_during_the_confirmation_stops_the_approval(self):
        change = self.key(lambda: cli.post(self.instance, 'task-suspend', 'human', {'task': 'A1'}), 'y')
        self.assertEqual(self.session('4', '1', change, '0'), 0)
        self.assertIn('would count for a plan you have not seen', self.text)
        self.assertEqual([r['cmd'] for r in self.inbox()], ['task-suspend'])

    def test_plan_revision_installed_during_the_confirmation_stops_the_approval(self):
        plan = json.loads((self.instance / 'state' / 'plan' / 'current.json').read_text(encoding='utf-8'))
        self.assertEqual(self.session('4', '1', self.key(lambda: self.install_plan(plan, rev=4), 'y'), '0'), 0)
        self.assertIn('The plan or the task changed in the meantime, so nothing was sent.', self.text)
        self.assertFalse((self.instance / 'control' / 'inbox').exists())

    def test_pending_approvals_are_counted_and_explained(self):
        self.assertEqual(self.session('4', '', '0'), 0)
        self.assertIn('4) Questions and approvals (2)', self.text)
        self.assertIn('1) Approval OK-START for task A1 "Esempio"', self.text)
        self.assertIn('You are asked for permission to start the work on this task.', self.text)
        self.assertIn('2) Approval OK-MERGE for task A1', self.text)
        self.assertIn('You are asked for permission to put the finished work into the project.', self.text)
        self.assertNotIn('LEGAL', self.text)

    def test_approve_after_confirmation_uses_the_approve_command(self):
        self.assertEqual(self.session('4', '2', 'n', '2', 'y', '', '0'), 0)
        [req] = self.inbox()
        self.assertEqual((req['cmd'], req['by']), ('approve', 'human'))
        self.assertEqual(req['args'], {'id': 'OK-MERGE', 'note': '', 'task': 'A1', 'stage': 'integrate'})
        self.assertTrue(controlauth.verify(self.instance, req))
        self.assertIn('Your approval was saved.', self.text)

    def test_approval_without_the_role_is_explained(self):
        plan = self.example_plan()
        plan['tasks'][0]['approval_required'] = [{'id': 'LEGAL', 'role': 'lawyer'}]
        self.install_plan(plan, rev=4)
        self.assertEqual(self.session('4', '1', '', '0'), 0)
        self.assertIn('does not have the role "lawyer"', self.text)
        self.assertFalse((self.instance / 'control' / 'inbox').exists())

    def test_finished_tasks_and_older_revisions(self):
        self.write_state('tasks/A1.json', {'status': 'DONE'})
        self.assertEqual(menu.pending_approvals(self.instance), [])
        self.write_state('tasks/A1.json', {'status': 'READY', 'step': 'integrate'})
        self.install_plan(json.loads((self.instance / 'state' / 'plan' / 'current.json').read_text()), rev=4)
        self.assertEqual(len(menu.pending_approvals(self.instance)), 3)  # approvals belong to a revision

    def test_approval_confirmed_by_running_engine(self):
        lock = ProcessLock(self.instance / 'instance.lock')
        self.assertTrue(lock.try_acquire())
        self.addCleanup(lock.release)

        def accept():
            for path in (self.instance / 'control' / 'inbox').glob('*.json'):
                out = self.instance / 'control' / 'processed' / path.name
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text(json.dumps({'result': {'ok': True}}), encoding='utf-8')
        self.clock.hooks.append(accept)
        self.assertEqual(self.session('4', '1', 'y', '', '0'), 0)
        self.assertIn('Your approval was saved.', self.text)


class NewTask(MenuCase):
    ANSWERS = ('Monthly report', 'Print the visits of the month', 'The report opens', 'Totals are right', '',
               r'reports\monthly, src/print.py', '')

    def setUp(self):
        super().setUp()
        self.plan_path = self.instance / 'plan.json'
        self.plan_path.write_text(json.dumps(self.example_plan()), encoding='utf-8')

    def plan_on_disk(self):
        return json.loads(self.plan_path.read_text(encoding='utf-8'))

    def check_new_task(self, plan):
        self.assertEqual([t['id'] for t in plan['tasks']], ['A1', 'T02'])
        task = plan['tasks'][1]
        self.assertEqual(task['title'], 'Monthly report')
        self.assertEqual(task['description'], 'Print the visits of the month')
        self.assertEqual(task['acceptance_criteria'], ['The report opens', 'Totals are right'])
        self.assertEqual(task['allowed_paths'], ['reports/monthly', 'reports/monthly/*', 'src/print.py', 'src/print.py/*'])
        self.assertEqual((task['priority'], task['repository'], task['integration_branch']), ('P2', 'app', 'develop'))
        self.assertNotIn('approval_required', task)
        cfg = load_config(self.instance)
        self.assertEqual(validate_plan(plan, cfg, cfg.data['workers']['development'])[0], [])

    def test_before_the_first_start_the_task_goes_into_plan_json(self):
        self.assertEqual(self.session('6', *self.ANSWERS, 'y', '0'), 0)
        self.check_new_task(self.plan_on_disk())
        self.assertIn('Task T02 was added to the plan. It will be approved when you start', self.text)
        self.assertIn('May change: reports/monthly, reports/monthly/*', self.text)
        self.assertFalse((self.instance / 'control' / 'inbox').exists())

    def test_with_an_installed_plan_a_plan_revision_is_applied(self):
        self.install_plan(self.example_plan())
        sha = plan_hash(self.example_plan())
        self.assertEqual(self.session('6', *self.ANSWERS, 'y', '0'), 0)
        [req] = self.inbox()
        self.assertEqual((req['cmd'], req['by']), ('plan-apply', 'human'))
        self.assertEqual((req['args']['reason'], req['args']['expected_sha']), (menu.NEW_TASK_REASON, sha))
        self.check_new_task(req['args']['plan'])
        self.assertTrue(controlauth.verify(self.instance, req))
        self.assertEqual(self.plan_on_disk(), req['args']['plan'])  # plan.json stays equal to the plan
        self.assertIn('Task T02 will be added to the plan when Orchestrator starts.', self.text)

    def test_refused_revision_leaves_plan_json_alone(self):
        self.install_plan(self.example_plan())
        lock = ProcessLock(self.instance / 'instance.lock')
        self.assertTrue(lock.try_acquire())
        self.addCleanup(lock.release)

        def refuse():
            for path in (self.instance / 'control' / 'inbox').glob('*.json'):
                out = self.instance / 'control' / 'processed' / path.name
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text(json.dumps({'result': {'ok': False, 'error': 'plan changed'}}), encoding='utf-8')
        self.clock.hooks.append(refuse)
        self.assertEqual(self.session('6', *self.ANSWERS, 'y', '0'), 0)
        self.assertIn('The request was refused: plan changed', self.text)
        self.assertEqual(self.plan_on_disk(), self.example_plan())

    def test_plan_json_sent_and_refused_later_is_aligned_again(self):
        self.install_plan(self.example_plan())
        self.assertEqual(self.session('6', *self.ANSWERS, 'y', '0'), 0)
        [path] = (self.instance / 'control' / 'inbox').glob('*.json')
        refused = json.loads(path.read_text(encoding='utf-8'))
        write_json(self.instance / 'control' / 'processed' / path.name,
                   {'request': refused, 'result': {'ok': False, 'error': 'refused at start'}})
        path.unlink()
        self.assertNotEqual(self.plan_on_disk(), self.example_plan())
        self.assertEqual(self.session('6', 'Second try', *self.ANSWERS[1:], 'y', '0'), 0)
        [req] = self.inbox()
        self.assertEqual(self.plan_on_disk(), req['args']['plan'])
        self.assertEqual(self.plan_on_disk()['tasks'][1]['title'], 'Second try')

    def with_approvals(self, given=()):
        plan = self.example_plan()
        plan['tasks'][0]['approval_required'] = [{'id': 'OK-START', 'role': 'operator'},
                                                 {'id': 'OK-MERGE', 'role': 'operator', 'stage': 'integrate'}]
        self.install_plan(plan)
        self.give(*given)

    def give(self, *names):
        stages = {'OK-START': 'start', 'OK-MERGE': 'integrate'}
        self.write_state('approvals.json', {json.dumps([3, 'A1', x, stages[x]], separators=(',', ':')): {'by': 'human'}
                                            for x in names})

    def test_an_approval_not_yet_read_is_not_lost_by_a_new_task(self):
        self.with_approvals()
        self.assertEqual(self.session('4', '1', 'y', '6', '0'), 0)
        self.assertIn('An approval you gave has not been read by Orchestrator yet', self.text)
        self.assertNotIn('Title (a few words', self.text)
        self.assertEqual([r['cmd'] for r in self.inbox()], ['approve'])

    def test_an_approval_sent_during_the_wizard_stops_the_new_task(self):
        self.with_approvals()
        approve = self.key(lambda: cli.post(self.instance, 'approve', 'human', {'id': 'OK-START', 'task': 'A1'}), 'y')
        self.assertEqual(self.session('6', *self.ANSWERS, approve, '0'), 0)
        self.assertIn('An approval you gave has not been read by Orchestrator yet', self.text)
        self.assertEqual([r['cmd'] for r in self.inbox()], ['approve'])

    def test_approvals_to_give_again_are_named_before_the_confirmation(self):
        self.with_approvals(given=['OK-START'])
        self.assertEqual(self.session('6', *self.ANSWERS, 'n', '0'), 0)
        note = 'you will be asked again for: OK-START for task A1.'
        self.assertLess(self.text.index(note), self.text.index('Add this task to the plan?'))
        self.assertNotIn('OK-MERGE', self.text)
        self.assertNotIn('Remember to give', self.text)
        self.assertEqual(self.session('6', *self.ANSWERS, 'y', '0'), 0)
        self.assertIn('Remember to give these approvals again when menu choice 4 shows them: OK-START for task A1.',
                      self.text)
        self.assertEqual([r['cmd'] for r in self.inbox()], ['plan-apply'])

    def test_no_note_without_approvals_or_for_finished_tasks(self):
        self.with_approvals(given=['OK-START'])
        self.write_state('tasks/A1.json', {'status': 'DONE'})
        self.assertEqual(self.session('6', *self.ANSWERS, 'y', '0'), 0)
        self.assertNotIn('asked again', self.text)
        self.assertNotIn('Remember to give', self.text)

    def test_approval_registered_during_the_confirmation_is_shown_and_asked_again(self):
        self.with_approvals()
        self.assertEqual(self.session('6', *self.ANSWERS, self.key(lambda: self.give('OK-START'), 'y'), 'n', '0'), 0)
        self.assertIn('The approvals changed while you were answering.', self.text)
        self.assertIn('asked again for: OK-START for task A1.', self.text)
        self.assertEqual(self.text.count('Add this task to the plan?'), 2)
        self.assertFalse((self.instance / 'control' / 'inbox').exists())

    def test_plan_changed_during_the_wizard_is_explained(self):
        self.install_plan(self.example_plan())
        other = self.example_plan()
        other['tasks'][0]['title'] = 'Changed elsewhere'
        self.assertEqual(self.session('6', *self.ANSWERS, self.key(lambda: self.install_plan(other, 4), 'y'), '0'), 0)
        self.assertIn('The plan changed while you were answering, so the task was not added.', self.text)
        self.assertFalse((self.instance / 'control' / 'inbox').exists())
        self.assertEqual(self.plan_on_disk(), self.example_plan())

    def test_ctrl_c_after_sending_the_new_task(self):
        self.install_plan(self.example_plan())
        self.engine_running(interrupt)
        self.assertEqual(self.session('6', *self.ANSWERS, 'y', '0'), 0)
        [req] = self.inbox()
        self.assertEqual(self.plan_on_disk(), req['args']['plan'])
        self.assertIn('The request was already sent', self.text)
        self.assertNotIn('Cancelled', self.text)

    def test_hand_edited_plan_json_is_not_overwritten(self):
        self.install_plan(self.example_plan())
        edited = self.example_plan()
        edited['tasks'][0]['title'] = 'Edited by hand'
        self.plan_path.write_text(json.dumps(edited), encoding='utf-8')
        self.assertEqual(self.session('6', *self.ANSWERS, 'y', '0'), 0)
        self.assertEqual(self.plan_on_disk(), edited)
        [req] = self.inbox()
        self.assertEqual(req['args']['plan']['tasks'][0]['title'], 'Esempio')  # based on the installed plan

    def test_while_the_engine_starts_the_first_plan_also_gets_the_request(self):
        self.write_state('launcher.json', {'pid': 4242, 'epoch': self.clock.now()})
        self.assertEqual(self.session('6', *self.ANSWERS, 'y', '0', pid_alive=lambda pid: True), 0)
        [req] = self.inbox()
        self.assertEqual((req['cmd'], req['args']['expected_sha']), ('plan-apply', None))
        self.assertEqual(req['args']['plan'], self.plan_on_disk())

    def test_invalid_input_is_explained_and_asked_again(self):
        answers = ['', 'Monthly report', '', 'Print the visits', '', 'Opens', '',
                   '/outside/x', r'C:\outside\x', '../other', '.env', 'src/a:b', '', '9', '1', 'n', '0']
        self.assertEqual(self.session('6', *answers), 0)
        for message in ('The title cannot be empty.', 'The description cannot be empty.',
                        'Write at least one point',
                        '"/outside/x" is outside the project', r'"C:\outside\x" is outside the project',
                        '"../other" is outside the project', '"src/a:b" contains ":"',
                        '"9" is not in the list. Type a number from 1 to 2.',
                        'May change: the whole project', 'Urgency: P1', 'Nothing was changed.'):
            self.assertIn(message, self.text)
        self.assertIn('starts with a dot', self.text)
        self.assertEqual(self.plan_on_disk(), self.example_plan())

    def test_default_paths_mean_the_whole_project(self):
        self.assertEqual(menu.clean_paths(''), (['*'], None))
        self.assertEqual(menu.clean_paths('./docs/, src/*.py; src'),
                         (['docs', 'docs/*', 'src/*.py', 'src', 'src/*'], None))

    def test_identity_without_plan_rights_is_told_before_the_questions(self):
        project = json.loads((self.instance / 'project.json').read_text(encoding='utf-8'))
        project['governance'] = {'humans': {'human': {'roles': ['viewer']}}}
        (self.instance / 'project.json').write_text(json.dumps(project), encoding='utf-8')
        self.assertEqual(self.session('6', '0'), 0)
        self.assertIn('is not authorized', self.text)
        self.assertNotIn('Title (a few words', self.text)

    def test_autonomy_level_hook_adds_approvals(self):
        extra = [{'id': 'LEVEL', 'role': 'operator', 'stage': 'integrate'}]
        with patch.object(menu, 'autonomy_approvals', return_value=extra) as hook:
            self.assertEqual(self.session('6', *self.ANSWERS, 'y', '0'), 0)
        self.assertEqual(hook.call_args[0][1]['id'], 'T02')
        self.assertEqual(self.plan_on_disk()['tasks'][1]['approval_required'], extra)


class AgreesWithTheEngine(Env):
    """The menu and the real engine code must agree on which approvals are given or missing."""

    def test_given_and_pending_follow_the_engine(self):
        plan = self.plan()
        plan['tasks'][0]['approval_required'] = [{'id': 'GO', 'role': 'technical_lead', 'stage': 'start'},
                                                 {'id': 'MERGE', 'role': 'technical_lead', 'stage': 'integrate'}]
        write_json(self.instance / 'plan.json', plan)
        svc = self.service()

        def ids():
            return tuple([ap['id'] for ap in group] for group in menu.plan_approvals(self.instance))
        self.assertEqual(ids(), ([], ['GO']))
        self.assertTrue(self.control(svc, 'approve', id='GO', task='T1', stage='start')['ok'])
        self.assertEqual(svc.missing_approvals(svc.task('T1'), 'start'), [])
        self.assertEqual(ids(), (['GO'], []))
        changed = json.loads(json.dumps(svc.plan))
        changed['tasks'].append(self.task('T2', ['other/*']))
        self.assertTrue(self.control(svc, 'plan-apply', plan=changed, reason=menu.NEW_TASK_REASON)['ok'])
        self.assertEqual(svc.missing_approvals(svc.task('T1'), 'start'), ['GO'])
        self.assertEqual(ids(), ([], ['GO']))


class Wording(unittest.TestCase):
    def test_menu_text_has_no_internal_jargon(self):
        text = ' '.join(' '.join(map(str, item)) for item in menu.ITEMS) + ' '.join(menu.STAGES.values())
        text += Path(menu.__file__).read_text(encoding='utf-8').split('class Menu')[1]
        for word in ('gate', 'SHA', 'worktree', 'quarantine', 'supervise', 'git '):
            self.assertNotIn(word, text)


if __name__ == '__main__':
    unittest.main()
