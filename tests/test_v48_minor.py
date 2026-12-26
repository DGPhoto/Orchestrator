"""V48: the MINOR items of the pre-audit of the installation, and the name of git in doctor with a project."""
import json
import unittest
import unittest.mock

from test_v04_menu import Keys, MenuCase, Terminal  # noqa: I001  (sets up the test environment first)
from test_v06_wizard import WizardCase
from test_v07_support import V07Case
from orchestrator.core.storage import GIT_EMAIL
from orchestrator.ui import home, menu, wizard
from orchestrator.ui.activity import CATALOG, NOTIFIED

STAMP = '2026-12-25 18:27:31 +00:00  '


class Case(MenuCase):
    def settings(self, change):
        path = self.instance / 'project.json'
        data = json.loads(path.read_text(encoding='utf-8'))
        change(data)
        path.write_text(json.dumps(data), encoding='utf-8')

    def approval(self, *given):
        """One finished task. Without ``given`` its approval is the one of the autonomy level."""
        self.settings(lambda d: d.update(autonomy='balanced'))
        plan = self.example_plan()
        plan['tasks'] = plan['tasks'][:1]
        plan['tasks'][0].pop('approval_required', None)
        if given:
            plan['tasks'][0]['approval_required'] = list(given)
        self.install_plan(plan)
        self.write_state('tasks/A1.json', {'id': 'A1', 'status': 'READY', 'step': 'integrate'})


class Answers(Case):
    def test_an_unclear_answer_is_asked_again(self):  # 1
        self.approval()
        self.session('4', '1', 'yes please', 'y', '', '0')
        self.assertIn('Type y for yes or n for no.', self.text)
        self.assertNotIn('Nothing was changed.', self.text)
        self.assertEqual([r['cmd'] for r in self.inbox()], ['approve'])

    def test_enter_and_no_still_mean_no(self):  # 1
        self.approval()
        self.session('4', '1', '', '1', 'n', '', '0')
        self.assertEqual(self.text.count('Nothing was changed.'), 2)
        self.assertEqual(self.inbox(), [])

    def test_unclear_answer_about_the_old_logs(self):  # 1, the same question in doctor
        log = self.instance / 'logs' / 'git' / '20200101T000000Z-1.log'
        log.parent.mkdir(parents=True)
        log.write_text('x', encoding='utf-8')
        self.out = Terminal()
        self.ork('doctor', stdin=Terminal('sure\n\n'), stdout=self.out)
        self.assertIn('Type y for yes or n for no.', self.text)
        self.assertIn('Nothing was changed.', self.text)
        self.assertTrue(log.exists())

    def test_a_list_of_one(self):  # 2
        self.approval()
        self.session('4', '7', '', '0')
        self.assertIn('"7" is not in the list. Type 1.', self.text)
        self.assertNotIn('from 1 to 1', self.text)

    def test_number_of_the_question(self):  # 6
        for typed in ('q-3', 'Q-003', 'Q3', '3', 'q-0003'):
            with self.subTest(typed):
                self.write_questions({'id': 'Q-003', 'status': 'open', 'problem': 'x'},
                                     {'id': 'Q-030', 'status': 'open', 'problem': 'y'})
                self.assertEqual(self.ork('answer', typed, 'go ahead'), 0, self.text)
                self.assertEqual(self.inbox()[-1]['args']['question'], 'Q-003')
        self.assertEqual(self.ork('answer', 'q-4', 'go ahead'), 1)
        self.assertIn('Question q-4 was not found', self.text)


class PlainWords(Case):
    def test_approval_of_the_autonomy_level(self):  # 3
        self.approval()
        self.session('4', '1', 'n', '', '0')
        self.assertIn('1) Approval for task A1', self.text)
        self.assertIn('permission to put the finished work into the project', self.text)
        for word in ('INTEGRATE', 'operator', 'role'):
            self.assertNotIn(word, self.text)

    def test_approval_in_the_list_of_questions(self):  # 3
        self.approval()
        self.assertEqual(self.ork('questions'), 0)
        self.assertIn('Approval for task A1', self.text)
        self.assertNotIn('INTEGRATE', self.text)
        self.approval({'id': 'LEGAL', 'role': 'operator', 'stage': 'integrate'})
        self.ork('questions')
        self.assertIn('Approval LEGAL for task A1', self.text)  # a name chosen by a person is shown

    def test_paths_of_a_new_task(self):  # 4
        for typed, shown in (('hello.py', 'hello.py'), ('docs\\guide.md, src/', 'docs/guide.md, src'),
                             ('src/*, *.md', 'src/*, *.md'), ('docs/*, docs', 'docs'), ('', 'the whole project')):
            with self.subTest(typed):
                self.assertEqual(menu.shown_paths(menu.clean_paths(typed)[0]), shown)

    def test_role_that_the_person_does_not_have(self):  # 3
        self.approval({'id': 'LEGAL', 'role': 'lawyer', 'stage': 'integrate'})
        self.session('4', '', '0')
        self.assertIn('1) Approval LEGAL for task A1', self.text)  # a name chosen by a person is shown
        self.assertIn('You cannot give it yourself: this project asks for a person with the role "lawyer"', self.text)

    def test_project_settings(self):  # 5
        def change(data):
            agent = next(iter(data['agents'].values()))
            data['agents'] = {'claude-coder': {**agent, 'command': [r'C:\Tools\claude.CMD', '-p']},
                              'second': {**agent, 'command': ['/usr/bin/codex', 'exec']}}
            data['roles'] = {'coder': 'claude-coder', 'reviewer': 'second'}
            data['validation'] = {'steps': [{'name': 'checks', 'command': ['python3', '-m', 'unittest']},
                                            {'name': 'basic', 'command': ['python3', '-c', wizard.SYNTAX_CHECK]}]}
        self.settings(change)
        self.session('7', 'x', '', '0')
        self.assertIn('writes the code: Claude (Claude Code)\n', self.text)
        self.assertIn('checks the code: ChatGPT (Codex), named "second"\n', self.text)
        self.assertIn('Automatic checks: python3 -m unittest; basic (only that Python files have no syntax errors)\n',
                      self.text)
        self.assertIn('"x" is not a choice here.', self.text)
        self.assertEqual(self.text.count('Type 1 to change how much'), 2)

    def test_settings_file_that_is_not_valid(self):  # 14
        path = self.instance / 'project.json'
        path.write_text('{"a": ', encoding='utf-8')
        self.assertEqual(self.ork('doctor'), 1)
        self.assertIn('The project settings (project.json) are not a valid settings file', self.text)


class LogAndStatus(Case):
    NOISE = STAMP + 'INFO      ' + NOTIFIED
    ERROR = STAMP + 'ERROR     Task A1 "Example" — This step failed.'

    def test_notifications_are_left_out(self):  # 9
        self.assertEqual(CATALOG['notify'][1], NOTIFIED)  # the line the engine writes
        lines = [STAMP + f'INFO      Line {n}.' for n in range(3)]
        self.write_activity(lines[0], self.NOISE, lines[1], self.NOISE, lines[2], self.NOISE)
        self.ork('log', '--lines', '2', '--no-follow')
        self.assertEqual(self.out.getvalue().splitlines(), lines[1:])  # as many lines as asked

        def stop():
            raise KeyboardInterrupt
        steps = iter([lambda: self.write_activity(self.NOISE, STAMP + 'INFO      Another line.'), lambda: None, stop])
        self.clock.hooks.append(lambda: next(steps)())
        self.ork('log')
        self.assertIn('Another line.', self.text)
        self.assertNotIn(NOTIFIED, self.text)

    def last(self, status):
        self.write_state('tasks/A1.json', {'id': 'A1', 'status': status})
        self.ork('status')
        return next(x for x in self.out.getvalue().splitlines() if x.startswith('Last error'))

    def test_error_of_a_finished_task_is_over(self):  # 10
        self.write_activity(self.ERROR)
        self.assertEqual(self.last('READY'), 'Last error: ' + self.ERROR)
        self.assertEqual(self.last('DONE'), 'Last error: none')

    def test_an_older_error_of_something_else_is_found(self):  # 10
        other = STAMP + 'ERROR     Invalid settings. The previous settings remain in use.'
        self.write_activity(other, self.ERROR)
        self.assertEqual(self.last('DONE'), 'Last error: ' + other)


class DoctorWithProject(Case):
    def setUp(self):
        super().setUp()
        self.which_map = {'git': '/bin/git'}

    def nobody(self, argv, **kw):
        self.run_calls.append((list(argv), kw))
        return type('R', (), {'returncode': 128 if 'var' in argv else 0, 'stdout': '', 'stderr': ''})()

    def test_git_does_not_know_the_person(self):  # D1
        self.ork('doctor', run=self.nobody)
        self.assertIn('git does not know your name and email address', self.text)
        self.assertIn('git config --global user.email', self.text)

    def test_not_asked_when_every_assistant_has_a_name(self):  # D1
        def change(data):
            for agent in data['agents'].values():
                agent['git_identity'] = {'name': 'Bot', 'email': GIT_EMAIL}
        self.settings(change)
        self.ork('doctor', run=self.nobody)
        self.assertNotIn('git does not know', self.text)

    def test_each_missing_program_has_its_own_fix(self):  # 8
        def change(data):
            agent = next(iter(data['agents'].values()))
            data['agents'] = {'claude-coder': {**agent, 'command': ['claude', '-p']},
                              'mine': {**agent, 'command': ['mytool']}}
            data['roles'] = {'coder': 'claude-coder', 'reviewer': 'mine'}
        self.settings(change)
        self.which_map['codex'] = '/bin/codex'
        self.assertEqual(self.ork('doctor'), 1)
        lines = self.text.splitlines()
        fixes = [lines[n + 1] for n, x in enumerate(lines) if 'needs the program' in x]
        self.assertIn('Fix: Install Claude Code (', fixes[0])
        self.assertNotIn('openai/codex', fixes[0])
        self.assertIn('Install that program', fixes[1])


class FirstProjectAfterInstall(V07Case):  # 12
    QUESTION = 'Create your first project now?'

    def again(self, *args):
        self.prompts.clear()
        self.ex.calls.clear()
        self.answers = ['n'] * 5
        self.assertEqual(self.install('--target', str(self.target), *args), 0, self.text)
        return any(self.QUESTION in p for p in self.prompts)

    def setUp(self):
        super().setUp()
        self.assertTrue(self.again())  # a new installation asks

    def test_not_asked_when_there_are_projects(self):
        self.make_project(self.target / 'instances' / 'library')
        for args in ((), ('--yes',)):
            with self.subTest(args):
                self.assertFalse(self.again(*args))
                self.assertNotIn('first project', self.text)
                self.assertIn('Your projects are still there.', self.text)
                self.assertEqual(self.ex.ran('new-project'), [])

    def test_not_asked_when_the_project_is_elsewhere(self):
        outside = self.make_project(self.root / 'elsewhere' / 'shop')
        home.set_default_instance(self.settings_file(), outside)
        self.assertFalse(self.again())

    def test_a_folder_without_a_project_does_not_count(self):
        (self.target / 'instances' / 'half-made').mkdir(parents=True)
        self.assertTrue(self.again())


class CtrlCInTheWizard(WizardCase):
    def test_it_says_that_nothing_was_created(self):  # 7
        for keys in ((), ('My app',), ('My app', '2')):
            with self.subTest(keys):
                self.assertEqual(self.orch_default('new-project', stdin=Keys(*keys, KeyboardInterrupt())), 130)
                self.assertEqual(self.text.count('Nothing was created.'), 1)
                self.assertFalse(self.engine_instances.exists())

    def test_from_the_menu(self):  # 7
        self.orch_default('menu', stdin=Keys('8', KeyboardInterrupt(), '0'))
        self.assertIn('Nothing was created.', self.text)
        self.assertIn('Cancelled. Back to the menu.', self.text)

    def test_after_the_creation_it_is_not_said(self):  # 7
        def interrupted(*a):
            raise KeyboardInterrupt
        with unittest.mock.patch.object(wizard.home, 'set_default_instance', interrupted):
            self.assertEqual(self.new('--name', 'My app', '--storage', 'local', '--yes'), 130)
        self.assertTrue(any(self.engine_instances.iterdir()))
        self.assertNotIn('Nothing was created', self.text)


if __name__ == '__main__':
    unittest.main()
