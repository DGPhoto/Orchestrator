"""V08: the screens of the beginner guides are what the product prints.

The real wizard, installer, status, questions, doctor, update and settings commands run with fake programs, an
injected clock and temporary folders (WizardCase, V07Case): no AI tool, no gh, no network, no browser, no real home.
Every compared screen is a contiguous part of the output, line by line, in both guides.
"""
import json
import re
import unittest
from datetime import datetime, timedelta, timezone

from test_v06_wizard import Result, WizardCase  # noqa: I001  (sets up the test environment first)
from test_v04_menu import Keys, Terminal
from test_v07_support import V07Case, installer
from test_v11_commands import Installed
from test_v27_guides import blocks
from test_v27_setup_steps import guide_sections, screen
from orchestrator.core import questions, storage
from orchestrator.core.plan import AUTONOMY_IDS
from orchestrator.core.util import ProcessLock
from orchestrator.ui import activity, updates

TZ = timezone(timedelta(hours=1))
STAMP = re.compile(r'^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d \+01:00  ')
LOCAL_PROJECT = ('My first project', '2', '', 'y',      # name, folder on this computer, suggested folder, create it
                 '', '', '', '', '', '', '', 'n')       # assistants, coders, autonomy, check, updates, confirm, no task


def epoch(text):
    return datetime.strptime(text, '%Y-%m-%d %H:%M:%S').replace(tzinfo=TZ).timestamp()


def screens(section, wanted):
    """{language: lines} of the one text block of ``section`` that has the line ``wanted``."""
    return {lang: [x.rstrip() for x in screen(found[section], wanted)] for lang, found in guide_sections().items()}


class Compare:
    def assert_printed(self, section, wanted, output, start=0, end=None):
        """The screen with the line ``wanted`` (or its lines ``start:end``) is in ``output`` without gaps."""
        printed = '\n' + '\n'.join(x.rstrip() for x in output.splitlines()) + '\n'
        for lang, lines in screens(section, wanted).items():
            with self.subTest(lang=lang, screen=wanted):
                self.assertIn('\n' + '\n'.join(lines[start:end]) + '\n', printed)


class ProjectCase(Compare, Installed, WizardCase):
    """An installation that can update itself, as after install.py. Home and engine are shown as in the guides."""

    def setUp(self):
        super().setUp()
        self.set_up_engine()

    def fake_run(self, argv, **kw):
        if 'var' in argv:
            return Result(1)                # a computer where git does not know the person
        return super().fake_run(argv, **kw)

    def system(self, **over):
        over.setdefault('tz', TZ)
        over.setdefault('version_info', (3, 12, 3))
        return super().system(**over)

    @property
    def shown(self):
        settings = str(self.system().settings.parent)
        return (self.text.replace(settings, '~/.config/orchestrator').replace(str(self.engine), '~/Orkestrator')
                .replace(str(self.home), '~'))

    def create(self):
        self.assertEqual(self.orch_default('new-project', stdin=Keys(*LOCAL_PROJECT)), 0, self.text)
        self.instance = self.engine_instances / 'my-first-project'

    def run_menu(self, *keys):
        self.assertEqual(self.orch_default('menu', stdin=Keys(*keys, '0')), 0, self.text)


class Wizard(ProjectCase):
    def test_every_step_of_the_local_project_is_the_real_one(self):
        self.create()
        output = self.shown
        for wanted in ('2. Where your project is kept', 'Project folder [~/My first project]:', '3. AI assistants',
                       '4. Authors at the same time', '5. How much Orkestrator asks you', '6. Automatic check'):
            self.assert_printed('first-project', wanted, output,
                                end=-1 if wanted.startswith('2.') else None)  # its answer is in the next screen

    def test_the_guides_explain_the_question_about_the_updates(self):
        self.create()
        self.assertIn('Should Orkestrator install its new versions by itself', self.text)
        for lang, lines in screens('first-project', '6. Automatic check').items():
            self.assertIn('Automatic updates of Orkestrator: on, stable (finished versions only)', lines, lang)

    def test_without_an_assistant(self):
        self.which_map = {'git': '/bin/git'}
        self.orch_default('new-project', stdin=Keys())
        wanted = ('No AI assistant was found on this computer. Orkestrator needs at least one to write and check the '
                  'code.')
        self.assert_printed('first-project', wanted, self.shown)

    def test_wrong_addresses(self):
        missing = 'https://github.com/your-name/does-not-exist'
        self.orch_default('new-project', stdin=Keys('My second project', '1', '2', 'my-project', missing))
        wanted = 'This is not a repository address. Copy it from the GitHub page, for example ' \
                 'https://github.com/your-name/your-project'
        self.assert_printed('first-project', wanted, self.shown)

    def test_the_second_question_about_a_public_project(self):
        self.which_map['gh'] = '/bin/gh'
        self.orch_default('new-project', stdin=Keys('My second project', '1', '2', '2', 'n'))
        self.assertIn('Do you really want a public project?', self.text)
        for lang, found in guide_sections().items():
            self.assertIn('`Do you really want a public project?`', ' '.join(found['first-project'].split()), lang)

    def test_the_same_project_again_as_common_problems_says(self):
        """The way to change a choice that has no command: program kept, old settings and tasks in a backup."""
        self.create()
        folder = self.home / 'My first project'
        folder.mkdir(exist_ok=True)
        (folder / 'hello.py').write_text('print("hello")\n', encoding='utf-8')
        plan = self.instance / 'plan.json'
        old = plan.read_text(encoding='utf-8') + '\n\n'     # to recognise it in the backup
        plan.write_text(old, encoding='utf-8')
        again = ('My first project', 'y', '2', '', '', '', '', '', '', 'y', 'n')  # the question about updates is gone
        self.assertEqual(self.orch_default('new-project', stdin=Keys(*again)), 0, self.text)
        self.assertIn('Replace it?', self.text)
        self.assertEqual((folder / 'hello.py').read_text(encoding='utf-8'), 'print("hello")\n')
        self.assertEqual([p.read_text(encoding='utf-8') for p in self.instance.glob('backup-*/plan.json')], [old])
        self.assertEqual(json.loads(plan.read_text(encoding='utf-8'))['tasks'], [])
        for lang, found in guide_sections().items():
            self.assertIn('`Replace it?`', ' '.join(found['problems'].split()), lang)


class Doctor(ProjectCase):
    def test_a_new_computer(self):
        self.orch_default('doctor')
        for lang, found in guide_sections().items():
            shown = [body for kind, body in blocks(found['install']) if kind == 'text' and 'OK     Python 3.12.3' in body]
            self.assertEqual(len(shown), 2, lang)       # at the end of the installation and in step 3
            for body in shown:
                part = body[body.index('OK     Python'):body.index('"Fix" lines above.') + len('"Fix" lines above.')]
                self.assertEqual(part.strip(), self.shown.strip(), lang)

    def test_missing_programs(self):
        self.create()
        self.which_map = {'claude': '/bin/claude', 'apt-get': '/usr/bin/apt-get'}
        self.orch_default('doctor', stdin=Keys(''))
        self.assert_printed('problems', 'ERROR  git is missing (Orkestrator uses it internally to keep versions).',
                            self.shown)
        self.assert_printed('problems', 'ERROR  The AI assistant "codex" needs the program "codex", which was not found.',
                            self.shown)
        self.which_map = {'git': '/bin/git'}
        self.orch_default('doctor', stdin=Keys(''))
        self.assert_printed('install', 'ERROR  No AI assistant was found on this computer.', self.shown)


class AtWork(ProjectCase):
    """Status, questions and approvals, from the files that the engine writes."""

    def setUp(self):
        super().setUp()
        self.create()
        self.plan('Say hello')

    def plan(self, *titles):
        merge = [{'id': AUTONOMY_IDS['integrate'], 'role': 'operator', 'stage': 'integrate'}]
        self.write_state('plan/current.json', {'schema_version': 1, 'tasks': [
            {'id': f'T{n:02d}', 'title': title, 'approval_required': merge} for n, title in enumerate(titles, 1)]})
        self.service()

    def service(self, **more):
        self.write_state('service.json', {'project_name': 'My first project', 'plan': {'rev': 1, 'sha': 'x'}, **more})

    def running(self):
        lock = ProcessLock(self.instance / 'instance.lock')
        self.assertTrue(lock.try_acquire())
        self.addCleanup(lock.release)
        self.write_state('heartbeat.json', {'epoch': self.clock.now()})

    def status(self):
        self.assertEqual(self.orch_default('status'), 0, self.text)
        return self.shown

    def ask(self, when, number, **question):
        clock = type('At', (), {'now': staticmethod(lambda: epoch(when))})
        book = questions.Questions(self.instance, clock, 'my-first-project')
        book.data['next'] = number
        return book.ask(recipient='human', **question)[0]

    def test_status_while_working_and_paused(self):
        self.running()
        self.write_state('tasks/T01.json', {'status': 'DEVELOPING', 'step': 'develop'})
        self.assert_printed('start-stop', 'Tasks: 0 done, 1 in progress, 0 blocked, 0 waiting', self.status())
        self.service(paused=True)
        self.assert_printed('start-stop', 'Orkestrator: running, work is paused (continue with: ork resume)', self.status())

    def test_status_after_the_computer_was_turned_off(self):
        (self.instance / 'RUNNING.lock').write_text('{}', encoding='utf-8')
        self.write_state('heartbeat.json', {'epoch': epoch('2026-12-26 12:51:39')})
        output = self.status()
        for lang, found in guide_sections().items():
            shown = [body for kind, body in blocks(found['problems']) if 'did not stop normally' in body]
            self.assertEqual(shown, [output.splitlines(True)[0]], lang)

    def test_approval(self):
        self.running()
        self.write_state('tasks/T01.json', {'status': 'BLOCKED_HUMAN', 'step': 'integrate'})
        line = ('To do: 1 approval is waiting for you, task T01: permission to put the finished work into the project. '
                'Give it with: ork menu, then choice 4')
        self.assert_printed('start-stop', line, self.status())
        self.assertEqual(self.orch_default('questions'), 0)
        self.assert_printed('questions', 'Approval for task T01 "Say hello"', self.shown)
        self.run_menu('4', '')
        # Up to the choice of the reader; the answer of the engine comes only from a running engine.
        self.assert_printed('questions', '1) Approval for task T01 "Say hello"', self.shown, end=6)

    def test_question_of_the_assistant(self):
        self.ask('2026-12-26 12:46:36', 1, task='T02', kind='agent_stop', context='Done.',
                 problem='Should the greeting use the first name or the full name?',
                 alternatives=['First name', 'Full name'], recommendation='First name')
        self.assertEqual(self.orch_default('questions'), 0)
        self.assert_printed('questions', '1 question(s) waiting for your answer:', self.shown)

    def test_question_about_files_changed_by_hand(self):
        fact = 'Files in the project folder were changed by hand. Nothing was overwritten.'
        text = f'{fact}\nChoose what to do:\n{storage.CHOICE_LINES}\nFiles: hello.py\nFolder: {self.home}/My first project'
        self.ask('2026-12-26 12:59:07', 3, task=None, kind='storage_changes', problem=text,
                 alternatives=storage.CHOICE_LINES.split('\n'))
        self.run_menu('4', '')
        self.assert_printed('questions', '1) Question Q-003 about the whole project (asked 2026-12-26 12:59:07 +01:00)',
                            self.shown)


class Activity(unittest.TestCase):
    """Every line of the log in the guides comes from a record of the engine, through the real formatter."""

    T1, T2, T3 = {'task': 'T01'}, {'task': 'T02'}, {'task': 'T03'}

    def records(self):
        def step(name):
            return {'event': 'step_start', 'data': {'step': name}}
        return {
            'log-window': [
                {'event': 'start'}, {'event': 'storage_imported', 'message': '0 files of the folder imported'},
                {'event': 'storage_ready'}, {'event': 'plan_installed'}, {'event': 'selected', **self.T1},
                {**step('develop'), **self.T1}, {'event': 'status', 'data': {'status': 'RUNNING'}},
                {'event': 'task_initialized', **self.T1}, {'event': 'develop_start', **self.T1},
                {'event': 'develop_done', **self.T1}, {**step('publish'), **self.T1},
                {'event': 'validation_start', **self.T1}, {'event': 'validation_ok', **self.T1},
                {'event': 'published', **self.T1}, {**step('review'), **self.T1}, {'event': 'review_start', **self.T1},
                {'event': 'gate', 'data': {'verdict': 'APPROVED'}, **self.T1},
                {'event': 'blocked', 'data': {'title': 'Say hello'}, **self.T1},
                {'event': 'status', 'data': {'status': 'WAITING_HUMAN'}}],
            'questions': [
                {'event': 'answer', **self.T2}, {'event': 'requeued', **self.T2},
                {'event': 'integrated', **self.T1}, {'event': 'storage_updated'}, {'event': 'plan_complete'},
                {'event': 'storage_import'}],
            'problems': [
                {'event': 'service_wait', 'data': {'status': 'WAITING_QUOTA',
                                                   'next_attempt': epoch('2026-12-26 13:07:05')}, **self.T3},
                {'event': 'status', 'data': {'status': 'WAITING_QUOTA'}}, {'event': 'stale_lock'}, {'event': 'start'}],
        }

    def test_every_line_of_the_log(self):
        for section, records in self.records().items():
            for lang, found in guide_sections().items():
                lines = [x for kind, body in blocks(found[section]) for x in body.splitlines() if STAMP.match(x)]
                with self.subTest(section=section, lang=lang):
                    self.assertEqual(lines, [activity.format_activity({'ts': epoch(line[:19]), **record}, TZ)
                                             for line, record in zip(lines, records)])
                    self.assertEqual(len(lines), len(records))


class Update(ProjectCase):
    def test_screen_of_ork_update(self):
        self.source.tag('4.0.1', 1)
        self.assertEqual(self.orch_default('update'), 0, self.text)
        self.assert_printed('update', 'Looking for a new version...', self.shown)
        self.assertNotIn('Updated to', self.text, 'only after a project has worked with it, as the guides say')

    def test_settings_do_what_the_guides_say(self):
        for lang, found in guide_sections().items():
            typed = [x for kind, body in blocks(found['update']) if kind == 'sh' for x in body.splitlines()]
            for line in ('ork settings', 'ork settings --auto-update off', 'ork settings --auto-update on', 'ork update'):
                self.assertIn(line, typed, lang)
        self.orch_default('settings', '--auto-update', 'off')
        self.assertFalse(updates.read_policy(self.engine).auto)
        self.orch_default('settings', '--auto-update', 'on')
        self.assertTrue(updates.read_policy(self.engine).auto)


class Installation(Compare, V07Case):
    """The Linux screens of install.py. Its last check (ork doctor) is another program: see Doctor."""

    def setUp(self):
        super().setUp()
        self.target = self.home / 'Orkestrator'
        self.env['XDG_CONFIG_HOME'] = str(self.home / '.config')
        self.env['XDG_DATA_HOME'] = str(self.home / '.local' / 'share')
        self.which_map['codex'] = '/usr/bin/codex'
        for name in ('.bashrc', '.profile'):
            (self.home / name).write_text('', encoding='utf-8')

    def ask(self, prompt):
        answer = super().ask(prompt)
        self.out.write(f'{prompt.rstrip()} {answer}\n')       # what a terminal shows
        return answer

    @property
    def shown(self):
        return self.text.replace(str(self.home), '~')

    def install_as_in_the_guides(self):
        self.answers = ['', 'y', 'y', 'n']
        self.assertEqual(self.install(), 0, self.text)

    def test_installation_screen(self):
        self.install_as_in_the_guides()
        wanted = 'Install Orkestrator in this folder (press Enter to accept): [~/Orkestrator]'
        for lang, lines in screens('install', wanted).items():
            doctor = lines.index('OK     Python 3.12.3')
            end = lines.index('Orkestrator is installed in ~/Orkestrator.')
            printed = [x.rstrip() for x in self.shown.splitlines()]
            with self.subTest(lang=lang):
                begin = printed.index(lines[0])
                self.assertEqual(printed[begin:begin + doctor], lines[:doctor])
                self.assertEqual(printed[-len(lines[end:]):], lines[end:])

    def test_removal_screen(self):
        self.install_as_in_the_guides()
        self.make_project(self.target / 'instances' / 'my-second-project')
        self.answers = ['y']
        self.assertEqual(self.install('--uninstall'), 0, self.text)
        self.assert_printed('update', 'Orkestrator was removed.', self.shown)
        self.assertTrue((self.target / 'instances' / 'my-second-project' / 'project.json').is_file())

    def test_update_with_the_installer_keeps_projects_and_changed_files(self):
        self.install_as_in_the_guides()
        project = self.make_project(self.target / 'instances' / 'my-second-project')
        (self.target / 'orchestrator' / 'mine.txt').write_text('mine', encoding='utf-8')
        self.src = self.make_release(self.root / 'newer', '4.0.1-test')
        self.answers = ['', 'y', 'y', 'y', 'n']
        self.assertEqual(self.install(), 0, self.text)
        self.assertIn('Your projects and settings were kept.', self.text)
        self.assertTrue((project / 'project.json').is_file())
        self.assertEqual(len(list((self.target / installer.KEPT).rglob('mine.txt'))), 1)

    def test_a_folder_of_version_3_is_refused(self):
        old = self.home / 'old-engine'
        (old / 'orchestrator').mkdir(parents=True)
        (old / 'orchestrator' / '__init__.py').write_text("__version__ = '3.0.0-rc8'\n", encoding='utf-8')
        self.assertEqual(self.install('--target', str(old)), 1, self.text)
        for lang, found in guide_sections().items():
            [shown] = [body for kind, body in blocks(found['earlier-version']) if 'older Orkestrator' in body]
            self.assertIn(shown.strip(), self.shown, lang)


class Version3(ProjectCase):
    def test_the_question_about_who_you_are(self):
        self.create()
        path = self.instance / 'project.json'
        raw = json.loads(path.read_text(encoding='utf-8'))
        everything = next(iter(raw['governance']['humans'].values()))
        raw['governance']['humans'] = {'ops': everything}
        raw['governance'].pop('default_human', None)
        path.write_text(json.dumps(raw), encoding='utf-8')
        self.out, self.env['NO_COLOR'] = Terminal(), '1'      # the question is only for a person at a terminal
        self.assertEqual(self.orch_default('pause', stdin=Terminal('\n'), stdout=self.out), 0, self.text)
        wanted = 'Use "ops" from now on? Type y for yes, n for no [Y/n]:'
        # The Enter of the reader ends the line of the question: it is not in the output.
        self.assert_printed('earlier-version', wanted, self.shown.replace(wanted + ' ', wanted + '\n'), end=3)
        self.assertEqual(json.loads(path.read_text(encoding='utf-8'))['governance']['default_human'], 'ops')


class PublishFiles(ProjectCase):
    def test_n_to_the_files_question_with_a_public_repository(self):
        """The full gh path with a public repository, as section 4 describes it."""
        self.which_map['gh'] = '/bin/gh'
        folder = self.home / 'MyApp'
        folder.mkdir()
        (folder / 'app.py').write_text('print("hello")\n', encoding='utf-8')
        self.remotes['https://github.com/your-name/my-second-project.git'] = Result(0, '')
        keys = ('My second project', '1', '2', '2', 'y', 'y', '~/MyApp', '', '', '', '', '', '', 'n')
        self.orch_default('new-project', stdin=Keys(*keys))
        self.assertIn('Everybody on the Internet will be able to read them.', self.text)
        self.assertIn('Nothing was created.', self.text)
        self.assertEqual([x for x in self.calls('gh') if x[1:3] == ['repo', 'create']], [])
        self.assertEqual([x for x in self.calls('git') if 'push' in x], [])


if __name__ == '__main__':
    unittest.main()
