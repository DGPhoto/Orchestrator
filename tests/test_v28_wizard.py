"""V28 (AUDIT-UX): the project wizard takes a beginner to the end.

AI programs, gh, git, browser and Google Drive are fake: no sign-in, no repository, no Internet.
"""
import json
import tempfile
import unittest
from pathlib import Path

from test_v03_support import V03Case  # noqa: F401, I001  (sets up the test environment first)
from test_v04_menu import Keys
from test_v06_wizard import Result, WizardCase
from orchestrator.adapters import REGISTRY
from orchestrator.core.util import ProcessLock
from orchestrator.ui import home, wizard

URL = 'https://github.com/someone/my-app'
SYMREF = 'ref: refs/heads/main\tHEAD\n' + '1' * 40 + '\tHEAD\n' + '1' * 40 + '\trefs/heads/main\n'
NO_ACCESS = Result(128, '', "fatal: could not read Username for 'https://github.com': terminal prompts disabled")
LOCAL = ('My app', '2', '', 'y')                # name, folder on this computer, its default place, create it
REST = ('', '', '', '', '')                     # coder, reviewer, coders, autonomy, check
TASK = ('First page', 'Show a welcome page', 'It opens', '', '', '')


class Case(WizardCase):
    def setUp(self):
        super().setUp()
        self.git_linked = False         # git uses the sign-in of gh
        self.login_works = True
        self.private = set()            # repositories that only a signed-in git can read

    def fake_run(self, argv, **kw):
        name = Path(argv[0]).name
        if name == 'gh' and argv[1:3] == ['auth', 'login']:
            self.run_calls.append((list(argv), kw))
            self.gh_signed_in = self.login_works
            return Result(0 if self.login_works else 1)
        if name == 'gh' and argv[1:3] == ['auth', 'setup-git']:
            self.run_calls.append((list(argv), kw))
            self.git_linked = True
            return Result(0)
        if name == 'git' and argv[1:3] == ['ls-remote', '--symref'] and not self.git_linked \
                and (argv[3] in self.private or argv[3] not in self.remotes):
            self.run_calls.append((list(argv), kw))
            return NO_ACCESS
        return super().fake_run(argv, **kw)

    def wizard(self, *keys, **over):
        return self.orch_default('new-project', stdin=Keys(*keys), **over)

    @property
    def app(self):
        return self.engine_instances / 'my-app'

    def tasks(self):
        return json.loads((self.app / 'plan.json').read_text(encoding='utf-8'))['tasks']

    def with_gh(self, signed_in):
        self.which_map['gh'] = '/bin/gh'
        self.gh_signed_in = signed_in

    def logins(self):
        return [c for c in self.calls('gh') if c[1:3] == ['auth', 'login']]


class FirstTask(Case):
    """V4UX-06: the wizard ends with the first task."""

    def test_the_first_task_is_saved_and_the_project_can_start(self):
        self.assertEqual(self.wizard(*LOCAL, *REST, '', '', *TASK, ''), 0, self.text)
        self.assertEqual([t['title'] for t in self.tasks()], ['First page'])
        self.assertIn('Next step: start working: ork start', self.text)
        self.assertEqual(self.orch_default('start', '--no-log-window'), 0, self.text)
        self.assertEqual(len(self.popen_calls), 1)

    def test_it_can_be_skipped_or_interrupted(self):
        for name, keys in (('no', ('n',)), ('closed window', ()), ('Ctrl+C', (KeyboardInterrupt(),)),
                           ('Ctrl+C in the task', ('y', 'First page', KeyboardInterrupt())),
                           ('not saved', ('y', *TASK, 'n'))):
            with self.subTest(name):
                self.assertEqual(self.wizard(*LOCAL[:3], *(LOCAL[3:] if not self.app.exists() else ()), *REST, '',
                                             *keys), 0, self.text)
                self.assertEqual(self.tasks(), [])
                self.assertIn('was created', self.text)
                self.assertNotIn('Nothing was created', self.text)
                self.assertIn('ork task add', self.text)
                self.assertNotIn('Traceback', self.text)
                self.assertEqual(self.orch_default('start'), 0)
                self.assertIn('no tasks yet', self.text)
                self.assertEqual(self.popen_calls, [])
                for path in sorted(self.app.rglob('*'), reverse=True):
                    path.rmdir() if path.is_dir() else path.unlink()

    def test_from_the_menu_the_task_goes_to_the_new_project(self):
        keys = Keys('8', *LOCAL, *REST, '', '', *TASK, '', '0')
        self.assertEqual(self.ork('menu', stdin=keys), 0, self.text)    # the menu was opened on another project
        self.assertEqual(len(self.tasks()), 1)
        self.assertFalse((self.instance / 'plan.json').exists())

    def test_scripts_are_asked_nothing(self):
        self.assertEqual(self.new('--name', 'My app', '--storage', 'local', '--yes', stdin=Keys('y')), 0)
        self.assertNotIn('first piece of work now?', self.text)
        self.assertEqual(self.tasks(), [])


class ProjectBefore(Case):
    """V4UX-09: the previous default project is still working."""

    def setUp(self):
        super().setUp()
        self.lock = ProcessLock(self.instance / 'instance.lock')
        self.assertTrue(self.lock.try_acquire())
        self.addCleanup(self.lock.release)
        home.set_default_instance(self.system().settings, self.instance)

    def stops(self):
        return len(list((self.instance / 'control' / 'inbox').glob('*.json')))

    def test_it_is_named_and_can_be_stopped(self):
        self.clock.hooks.append(self.lock.release)
        self.assertEqual(self.wizard(*LOCAL, *REST, '', 'y', 'n'), 0, self.text)
        self.assertIn('The project "instance" is still running.', self.text)
        self.assertEqual(self.stops(), 1)
        self.assertIn('Orkestrator stopped.', self.text)

    def test_enter_leaves_it_working_and_says_how_to_stop_it(self):
        self.assertEqual(self.wizard(*LOCAL, *REST, '', '', 'n'), 0, self.text)
        self.assertEqual(self.stops(), 0)
        self.assertIn(f'ork stop --instance "{self.instance}"', self.text)

    def test_scripts_are_told(self):
        self.assertEqual(self.new('--name', 'My app', '--storage', 'local', '--yes'), 0)
        self.assertIn(f'ork stop --instance "{self.instance}"', self.text)
        self.assertEqual(self.stops(), 0)


class SignIn(Case):
    """V4UX-17: from no sign-in to a working project."""
    NEW = ('My app', '', '')                    # GitHub, a new repository

    def test_sign_in_then_create(self):
        self.with_gh(signed_in=False)
        self.assertEqual(self.wizard(*self.NEW, '', '', 'y', '', *REST, '', 'n'), 0, self.text)
        [login] = self.logins()
        self.assertEqual(login[1:4], ['auth', 'login', '--web'])
        kw = next(kw for argv, kw in self.run_calls if argv[1:3] == ['auth', 'login'])
        self.assertNotIn('capture_output', kw)  # the person must see the one-time code and answer
        self.assertNotIn('stdin', kw)
        self.assertIn(['/bin/gh', 'repo', 'create', 'my-app', '--private'], self.calls('gh'))
        self.assertTrue(self.git_linked)        # the engine saves in the background: git must not ask
        self.assertEqual(self.opened, [])

    def test_the_sign_in_needs_a_yes(self):
        self.with_gh(signed_in=False)
        self.remotes[URL] = Result(0, SYMREF)
        self.assertEqual(self.wizard(*self.NEW, 'n', URL, *REST, '', 'n'), 0, self.text)
        self.assertEqual(self.logins(), [])
        self.assertEqual(self.opened, [wizard.GITHUB_NEW])

    def test_a_sign_in_that_fails_goes_on(self):
        self.with_gh(signed_in=False)
        self.login_works = False
        self.assertEqual(self.wizard(*self.NEW, 'y', '1', '', '', 'y', *REST, '', 'n'), 0, self.text)
        self.assertIn('The sign-in did not finish', self.text)
        self.assertEqual(self.project('my-app').data['storage']['mode'], 'local')

    def test_without_the_tool_it_says_how_to_install_it(self):
        for platform, more, command in (('win32', {}, 'winget install --id GitHub.cli -e'),
                                        ('darwin', {}, 'brew install gh'),
                                        ('linux', {'apt': '/bin/apt'}, 'sudo apt install gh'),
                                        ('linux', {'dnf': '/bin/dnf'}, 'sudo dnf install gh'),
                                        ('linux', {}, 'https://cli.github.com')):
            with self.subTest(platform=platform, command=command):
                self.which_map = {'codex': '/bin/codex', 'claude': '/bin/claude', 'git': '/bin/git', **more}
                self.assertEqual(self.wizard(*self.NEW, platform=platform), 1)
                self.assertIn(command, self.text)
                self.assertIn('gh auth login --web', self.text)
                self.assertIn('move to GitHub later', self.text)

    def test_private_repository_pasted_without_a_sign_in(self):
        self.with_gh(signed_in=False)
        self.remotes[URL] = Result(0, SYMREF)
        self.private.add(URL)
        self.assertEqual(self.wizard('My app', '', '1', URL, 'y', *REST, '', 'n'), 0, self.text)
        self.assertEqual(self.project('my-app').data['repositories']['app']['url'], URL)

    def test_signed_in_but_git_does_not_know(self):
        self.with_gh(signed_in=True)
        self.remotes[URL] = Result(0, SYMREF)
        self.private.add(URL)
        self.assertEqual(self.wizard('My app', '', '1', URL, 'y', *REST, '', 'n'), 0, self.text)
        self.assertEqual(self.logins(), [])
        self.assertTrue(self.git_linked)

    def test_other_servers_are_not_asked_to_github(self):
        self.with_gh(signed_in=False)
        self.assertEqual(self.wizard('My app', '', '1', 'https://git.example.invalid/a/b'), 1)
        self.assertEqual(self.logins(), [])
        self.assertNotIn('Sign in to GitHub now?', self.text)


class ThreeTries(Case):
    """V4UX-17: never an endless question."""

    def test_after_three_addresses_a_folder_on_this_computer(self):
        keys = ('My app', '', '1', 'nonsense', '', 'https://github.com/someone/typo', '', '', 'y', *REST, '', 'n')
        self.assertEqual(self.wizard(*keys), 0, self.text)
        self.assertEqual(self.text.count('Paste the repository address here'), 3)
        self.assertIn('How do you want to go on without GitHub?', self.text)
        self.assertIn('To move to GitHub later', self.text)
        cfg = self.project('my-app').data
        self.assertEqual(cfg['storage'], {'mode': 'local', 'project_dir': str(self.home / 'My app')})
        self.assertEqual(Path(cfg['repositories']['app']['url']), self.app / 'storage' / 'app.git')

    def test_google_drive_is_offered_too(self):
        drive = self.root / 'My Drive'
        drive.mkdir()
        self.drives = [str(drive)]
        self.assertEqual(self.wizard('My app', '', '1', '1', '2', '', 'y', *REST, '', 'n'), 0, self.text)
        self.assertEqual(self.project('my-app').data['storage']['mode'], 'gdrive')

    def test_stopping_says_what_to_do(self):
        self.assertEqual(self.wizard('My app', '', '1', '1', '2'), 1)
        for text in ('Nothing was created', 'https://github.com', 'gh auth login --web', 'ork new-project'):
            self.assertIn(text, self.text)
        self.assertFalse(self.app.exists())


class WhyNot(Case):
    """V4UX-20: a repository that does not exist is not only "access denied"."""

    def test_messages(self):
        unsure = wizard.remote_problem(NO_ACCESS.stderr)
        self.assertEqual(unsure.kind, 'unsure')
        self.assertIn('there is no repository at this address', unsure)
        self.assertIn('private', unsure)
        denied = wizard.remote_problem('fatal: Authentication failed for x')
        self.assertEqual(denied.kind, 'denied')
        self.assertNotIn('no repository', denied)
        missing = wizard.remote_problem('remote: Repository not found.')
        self.assertEqual(missing.kind, 'missing')
        self.assertNotIn('denied', missing)
        self.assertEqual(wizard.remote_problem('Could not resolve host: github.com').kind, 'network')

    def test_with_a_sign_in_the_answer_is_certain(self):
        self.with_gh(signed_in=True)
        self.assertEqual(self.wizard('My app', '', '1', 'https://github.com/someone/typo', 'n'), 1)
        self.assertIn('Your GitHub account cannot see a repository at this address', self.text)
        self.assertNotIn('Access was denied', self.text)


class AgentCommands(Case):
    """V4UX-18: the coder can change files, only in its folder; the reviewer cannot change any."""

    def commands(self, coder, reviewer):
        self.assertEqual(self.new('--name', f'{coder} {reviewer}', '--storage', 'local', '--yes', '--coder', coder,
                                  '--reviewer', reviewer), 0, self.text)
        cfg = self.project(f'{coder}-{reviewer}')
        out = []
        for role, mode in (('author', 'code'), ('reviewer', 'review')):
            aid = cfg.data['roles'][role]
            agent = cfg.agents[aid]
            adapter = REGISTRY[agent['adapter']](aid, agent, {})
            with tempfile.TemporaryDirectory() as tmp:
                files = {'prompt_file': Path(tmp) / 'p.md', 'output_file': 'OUT', 'schema_file': 'SCHEMA',
                         'schema_json': '{}', 'workdir': tmp}
                out.append(adapter.prepare_command(mode, files))    # what the engine really runs
        self.assertEqual(cfg.agents[cfg.data['roles']['reviewer']]['command'],
                         cfg.agents[cfg.data['roles']['reviewer']]['commands']['review'])
        return out

    def check(self, cli, argv, writes):
        self.assertEqual(argv[0], cli)
        for dangerous in ('--dangerously-skip-permissions', 'bypassPermissions', 'danger-full-access', '--add-dir',
                          '--dangerously-bypass-approvals-and-sandbox', '--full-auto'):
            self.assertNotIn(dangerous, argv)
        if cli == 'codex':
            self.assertEqual(argv[argv.index('--sandbox') + 1], 'workspace-write' if writes else 'read-only')
            self.assertEqual(argv[-1], '-')
            return
        self.assertEqual(argv[argv.index('--permission-mode') + 1], 'acceptEdits' if writes else 'dontAsk')
        self.assertEqual(argv[argv.index('--output-format') + 1], 'json')
        self.assertIn('-p', argv)
        if writes:
            self.assertNotIn('--disallowedTools', argv)
        else:
            at = argv.index('--disallowedTools')
            self.assertEqual(set(argv[at + 1].split(',')), {'Edit', 'Write', 'NotebookEdit'})
            self.assertTrue(argv[at + 2].startswith('-'))   # or the option would take the prompt as a tool
        # The prompt follows an option with one value: it is never read as part of another option.
        self.assertEqual(argv[argv.index(wizard.READ_STDIN) - 2], '--permission-mode')

    def test_every_program_in_every_role(self):
        for coder in wizard.AGENT_ORDER:
            for reviewer in wizard.AGENT_ORDER:
                with self.subTest(coder=coder, reviewer=reviewer):
                    write, read = self.commands(coder, reviewer)
                    self.check(coder, write, True)
                    self.check(reviewer, read, False)


class BasicCheck(Case):
    """V4UX-19: the suggested check does not promise what it cannot give."""

    def test_the_limits_are_told(self):
        self.assertEqual(self.wizard(*LOCAL, *REST, '', 'n'), 0, self.text)
        self.assertIn('very basic check', self.text)
        self.assertIn('it always passes when there are no Python files', self.text)

    def test_with_tests_there_is_nothing_to_explain(self):
        folder = self.root / 'existing'
        (folder / 'tests').mkdir(parents=True)
        self.assertEqual(self.wizard('My app', '2', str(folder), *REST, '', 'n'), 0, self.text)
        self.assertNotIn('basic check', self.text)


class PublicRepository(Case):
    """V4UX-29."""

    def created(self):
        return [c[-1] for c in self.calls('gh') if c[1:3] == ['repo', 'create']]

    def setUp(self):
        super().setUp()
        self.with_gh(signed_in=True)

    def test_public_needs_its_own_yes(self):
        for answer, option in (('y', '--public'), ('', '--private'), ('n', '--private')):
            with self.subTest(answer):
                self.run_calls.clear()
                name = f'App {option[2:]} {answer or "enter"}'
                self.assertEqual(self.wizard(name, '', '', '2', answer, 'y', '', *REST, '', 'n'), 0, self.text)
                self.assertIn('Everyone on the internet will be able to see this project', self.text)
                self.assertEqual(self.created(), [option])

    def test_private_is_not_warned(self):
        self.assertEqual(self.wizard('My app', '', '', '', 'y', '', *REST, '', 'n'), 0, self.text)
        self.assertNotIn('Everyone on the internet', self.text)
        self.assertEqual(self.created(), ['--private'])

    def test_scripts_are_warned_too(self):
        self.assertEqual(self.new('--name', 'My app', '--create-github-repo', '--public', '--yes'), 0, self.text)
        self.assertIn('Everyone on the internet will be able to see this project', self.text)


if __name__ == '__main__':
    unittest.main()
