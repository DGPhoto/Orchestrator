"""V48: name in the saved versions, trial of the check in the wizard, status, projects of version 3."""
import json
import subprocess
import sys
import unittest
from pathlib import Path

from test_v06_wizard import Result, WizardCase  # noqa: I001  (sets up the test environment first)
from test_v04_menu import Keys, MenuCase, Terminal
from orchestrator.core.config import load_config
from orchestrator.core.util import ProcessLock
from orchestrator.ui import activity, wizard


class Wizard(WizardCase):
    """Fake computer; the check is run by ``self.check(argv, kw) -> exit code``."""

    def setUp(self):
        super().setUp()
        self.known = True
        self.checks = []
        self.check = lambda argv, kw: 0
        self.which_map['python3'] = '/bin/python3'

    def fake_run(self, argv, **kw):
        if 'var' in argv:
            return Result(0 if self.known else 128)
        if Path(argv[0]).name == 'python3':
            self.checks.append((list(argv), Path(kw['cwd'])))
            return Result(self.check(argv, kw))
        return super().fake_run(argv, **kw)

    def local(self, *more, **over):
        return self.new('--name', 'My app', '--storage', 'local', '--yes', *more, **over)


class NameInTheVersions(Wizard):
    def test_doctor_gives_the_commands(self):
        self.known = False
        self.assertEqual(self.orch_default('doctor'), 0, self.text)
        self.assertIn('git does not know your name', self.text)
        self.assertIn('git config --global user.name', self.text)
        self.assertIn('git config --global user.email', self.text)
        self.known = True
        self.orch_default('doctor')
        self.assertNotIn('git does not know your name', self.text)


class TrialOfTheCheck(Wizard):
    def folder(self):
        folder = self.home / 'code'
        folder.mkdir()
        (folder / 'app.py').write_text('x = 1\n', encoding='utf-8')
        (folder / '.env').write_text('A=B\n', encoding='utf-8')
        return folder

    def test_runs_on_a_copy_without_the_excluded_files(self):
        folder, seen = self.folder(), []

        def check(argv, kw):
            cwd = Path(kw['cwd'])
            seen.extend(sorted(p.name for p in cwd.iterdir()))
            (cwd / 'left-behind').write_text('x', encoding='utf-8')
            return 0
        self.check = check
        self.assertEqual(self.local('--project-dir', str(folder)), 0, self.text)
        self.assertEqual(seen, ['app.py'])
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ['.env', 'app.py'])
        self.assertFalse(self.checks[0][1].exists())  # the copy is removed
        self.assertIn('The check works.', self.text)

    def test_no_tests_is_explained_and_does_not_stop_a_script(self):
        self.check = lambda argv, kw: 5
        self.assertEqual(self.local('--validation', 'python3 -m unittest'), 0, self.text)
        self.assertIn('no tests were found (exit code 5)', self.text)
        self.assertIn('this command always fails', self.text)
        self.assertEqual(self.project().data['validation']['steps'][0]['command'], ['python3', '-m', 'unittest'])

    def test_last_lines_and_code_of_another_failure(self):
        def check(argv, kw):
            kw['stdout'].write(b'one\ntwo\nthree\n-----\nImportError: no module x\n')
            return 2
        self.check = check
        self.local('--validation', 'python3 check.py')
        self.assertIn('exit code 2', self.text)
        self.assertIn('ImportError: no module x', self.text)
        self.assertNotIn('one\n', self.text)
        self.assertNotIn('-----', self.text)

    def test_missing_program_and_slow_check(self):
        self.local('--validation', 'nothere --all')
        self.assertIn('"nothere" was not found', self.text)

        def slow(argv, kw):
            raise subprocess.TimeoutExpired(argv, kw['timeout'])
        self.check = slow
        self.new('--name', 'Second', '--storage', 'local', '--yes', '--validation', 'python3 slow.py')
        self.assertIn('The check is slow', self.text)
        self.assertNotIn('does not pass', self.text)

    def session(self, *answers):
        """The sixth step alone, with the answers of a person."""
        ctx = self.system(stdin=Keys(*answers))
        w = wizard.Wizard(type('A', (), {'name': None})(), ctx)
        w.answers.update(storage='local', files=None)
        w.step_check()
        return w.answers['check']

    def test_the_person_can_change_a_check_that_fails(self):
        self.check = lambda argv, kw: 5 if 'unittest' in argv else 0
        # own command, "choose another check" (Enter), then the suggested one
        command = self.session('2', 'python3 -m unittest', '', '1')
        self.assertIn('ast', command[-1])
        self.assertIn('no tests were found', self.text)

    def test_a_missing_program_is_told_without_a_question(self):
        self.assertEqual(self.session('2', 'nothere --all'), ['nothere', '--all'])
        self.assertIn('Install the program before you start', self.text)

    def test_the_person_can_keep_it(self):
        self.check = lambda argv, kw: 5
        self.assertEqual(self.session('2', 'python3 -m unittest', '2'), ['python3', '-m', 'unittest'])

    def test_with_the_real_python(self):
        """The case of the pre-audit: unittest without tests (code 5 since Python 3.12)."""
        ctx = self.system(run=subprocess.run, env={k: v for k, v in __import__('os').environ.items()})
        result = wizard.try_check(ctx, [sys.executable, '-c', 'import sys; print("why"); sys.exit(4)'], None)
        self.assertEqual(result, ('failed', 'exit code 4', ['why']))
        self.assertEqual(wizard.try_check(ctx, [sys.executable, '-c', wizard.SYNTAX_CHECK], None)[0], 'passed')

    def test_online_files_are_not_tried(self):
        self.new('--name', 'My app', '--github-url', 'https://github.com/someone/my-app', '--yes')
        self.assertEqual(self.checks, [])
        self.assertIn('was not tried now', self.text)


class LogLines(unittest.TestCase):
    def line(self, event, message='', level='WARN', **data):
        return activity.describe({'event': event, 'level': level, 'message': message, 'task': None, 'data': data})[1]

    def test_failed_checks(self):
        text = self.line('validation_failed', check={
            'command': 'python3 -m unittest', 'exit': 5, 'tail': '\n[stderr]\nRan 0 tests in 0.000s\n\nNO TESTS RAN\n'})
        self.assertEqual(text, 'Checks failed: no tests were found (exit code 5). Command: "python3 -m unittest". '
                               'Last lines: Ran 0 tests in 0.000s | NO TESTS RAN')
        self.assertIn('did not finish in time', self.line('validation_failed', check={
            'command': 'make', 'exit': -1, 'tail': 'x\n[timeout]'}))
        self.assertEqual(self.line('validation_failed'), 'Checks failed.')  # records of an earlier version

    def test_long_command_and_lines_are_cut(self):
        text = self.line('validation_failed', check={'command': 'python3 -c import a\nb' + 'x' * 900, 'exit': 1,
                                                     'tail': 'y' * 900})
        self.assertLess(len(text), 400)

    def test_refused_request_gives_the_reason(self):
        text = self.line('operator_command', 'Comando plan-apply da op: rifiutato (hash del piano diverso da quello)',
                         cmd='plan-apply')
        self.assertIn('The plan changed in the meantime', text)
        text = self.line('operator_command', "Comando stop da x: rifiutato (non autorizzato) ('x' is not authorized. "
                         'Use --as with an identity in governance.humans that has one of these roles: operator.)', cmd='stop')
        self.assertIn('give "x" one of these roles: operator', text)
        self.assertIn('technical log', self.line('operator_command', 'altro', cmd='stop'))


class Status(MenuCase):
    def approvals(self, count=1):
        project = json.loads((self.instance / 'project.json').read_text(encoding='utf-8'))
        project['autonomy'] = 'balanced'
        (self.instance / 'project.json').write_text(json.dumps(project), encoding='utf-8')
        plan = self.example_plan()
        first = plan['tasks'][0]
        first.pop('approval_required', None)
        plan['tasks'] = [{**first, 'id': f'T{n}'} for n in range(1, count + 1)]
        self.install_plan(plan)
        for task in plan['tasks']:
            self.write_state(f"tasks/{task['id']}.json", {'id': task['id'], 'status': 'READY', 'step': 'integrate'})

    def test_approval_is_something_to_do(self):
        self.approvals()
        self.assertEqual(self.ork('status'), 0)
        self.assertNotIn('Questions: none', self.text)
        self.assertIn('To do: 1 approval is waiting for you, task T1: permission to put the finished work into the '
                      'project. Give it with: ork menu, then choice 4', self.text)
        self.assertLessEqual(len(self.out.getvalue().splitlines()), 8)

    def test_approvals_together_with_questions(self):
        self.approvals(2)
        self.write_questions({'id': 'Q-001', 'status': 'open'})
        self.ork('status')
        self.assertIn('Questions: 1 waiting for your answer', self.text)
        self.assertIn('2 approvals are waiting for you', self.text)

    def test_crash_is_told(self):
        (self.instance / 'RUNNING.lock').write_text('{"pid": 1}', encoding='utf-8')
        self.write_state('heartbeat.json', {'epoch': 1_800_000_000})
        self.assertEqual(self.ork('status'), 0)
        first, *_, last = self.out.getvalue().splitlines()
        self.assertIn('did not stop normally', first)
        self.assertIn('2027-01-15 08:00:00', first)
        self.assertIn('ork start', first)
        self.assertIn('the last run ended suddenly', last)

    def test_running_engine_is_not_a_crash(self):
        (self.instance / 'RUNNING.lock').write_text('{"pid": 1}', encoding='utf-8')
        lock = ProcessLock(self.instance / 'instance.lock')
        self.assertTrue(lock.try_acquire())
        self.addCleanup(lock.release)
        self.ork('status')
        self.assertIn('Orchestrator: running', self.text)
        self.assertIn('Last error: none', self.text)

    def test_queued_request_says_where_the_reason_will_be(self):
        self.assertEqual(self.ork('pause'), 0)
        self.assertIn('If it is refused then, the reason appears in the activity log: ork log', self.text)


class ProjectOfVersion3(MenuCase):
    def people(self, **humans):
        path = self.instance / 'project.json'
        data = json.loads(path.read_text(encoding='utf-8'))
        data['governance'] = {'humans': {k: {'roles': v} for k, v in humans.items()},
                              'plan_approvers': ['lead'], 'operator_roles': ['operator']}
        path.write_text(json.dumps(data), encoding='utf-8')

    def default(self):
        return load_config(self.instance).data['governance'].get('default_human')

    def terminal(self, *args, answers=''):
        self.out = Terminal()
        return self.ork(*args, stdin=Terminal(answers), stdout=self.out)

    def test_start_saves_the_only_possible_person(self):
        self.people(ops=['operator', 'lead'], guest=['viewer'])
        self.write_state('service.json', {'plan': {'rev': 1}})
        self.assertEqual(self.ork('start', '--no-log-window', now=self.clock.now), 0, self.text)
        self.assertEqual(self.default(), 'ops')
        self.assertIn('given as "ops"', self.text)
        self.assertEqual(len(self.popen_calls), 1)
        self.ork('pause')
        self.assertNotIn('earlier version', self.text)  # only once

    def test_a_person_confirms_or_chooses(self):
        self.people(ops=['operator', 'lead'], boss=['operator', 'lead'])
        self.assertEqual(self.terminal('pause', answers='2\n'), 0, self.text)
        self.assertEqual(self.default(), 'boss')
        self.people(ops=['operator', 'lead'])
        self.assertEqual(self.terminal('pause', answers='n\n'), 1)
        self.assertIsNone(self.default())
        self.assertEqual(self.inbox()[-1]['by'], 'boss')
        self.assertEqual(self.terminal('pause', answers='\n'), 0)
        self.assertEqual(self.default(), 'ops')

    def test_a_script_never_chooses_between_two_people(self):
        self.people(ops=['operator', 'lead'], boss=['operator', 'lead'])
        before = (self.instance / 'project.json').read_bytes()
        self.assertEqual(self.ork('pause'), 1)
        self.assertIn('ops, boss', self.text)
        self.assertEqual((self.instance / 'project.json').read_bytes(), before)
        self.assertEqual(self.inbox(), [])

    def test_stop_of_a_running_engine_works_too(self):
        self.people(ops=['operator', 'lead'])
        self.engine_running()
        self.ork('stop', '--wait', '1')
        self.assertEqual([r['by'] for r in self.inbox()], ['ops'])

    def test_a_project_with_human_is_not_changed(self):
        self.people(human=['operator', 'lead'], ops=['operator', 'lead'])
        before = (self.instance / 'project.json').read_bytes()
        self.assertEqual(self.ork('pause'), 0)
        self.assertEqual((self.instance / 'project.json').read_bytes(), before)


if __name__ == '__main__':
    unittest.main()
