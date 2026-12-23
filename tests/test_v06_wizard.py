"""V06: project wizard (ork new-project, menu choice 8).

Everything that touches the computer is fake: AI programs, gh, browser, Google Drive. Only the
test with an empty repository uses the real git, on a repository in a temporary folder.
"""
import json
import re
import shutil
import subprocess
import unittest
import unittest.mock
from pathlib import Path

from test_v03_support import V03Case  # noqa: I001  (sets up the test environment first)
from test_v04_menu import Keys
from orchestrator.core.config import ConfigError, ProjectConfig, load_config
from orchestrator.core import storage as storage_mod
from orchestrator.core.plan import validate_plan
from orchestrator.ui import home, wizard

GITHUB = 'https://github.com/someone/clinic-agenda'
SYMREF = 'ref: refs/heads/main\tHEAD\n' + '1' * 40 + '\tHEAD\n' + '1' * 40 + '\trefs/heads/main\n'


class Result:
    def __init__(self, code=0, out='', err=''):
        self.returncode, self.stdout, self.stderr = code, out, err


class WizardCase(V03Case):
    def setUp(self):
        super().setUp()
        self.which_map = {'codex': '/bin/codex', 'claude': '/bin/claude', 'git': '/bin/git'}
        self.remotes = {GITHUB: Result(0, SYMREF)}
        self.gh_signed_in = True
        self.codex_signed_in = True
        self.opened = []
        self.drives = []

    def fake_run(self, argv, **kw):
        self.run_calls.append((list(argv), kw))
        name = Path(argv[0]).name
        if argv[1:] == ['--version']:
            return Result(0, f'{name} 1.2.3\n')
        if name == 'codex' and argv[1:] == ['login', 'status']:
            return Result(0 if self.codex_signed_in else 1, 'Logged in' if self.codex_signed_in else '')
        if name == 'git' and argv[1:3] == ['ls-remote', '--symref']:
            return self.remotes.get(argv[3], Result(128, '', 'remote: Repository not found.\nfatal: not found'))
        if name == 'gh' and argv[1:] == ['auth', 'status']:
            return Result(0 if self.gh_signed_in else 1)
        if name == 'gh' and argv[1:3] == ['repo', 'create']:
            url = f'https://github.com/someone/{argv[3]}'
            self.remotes[url + '.git'] = Result(0, '')  # new repository: empty
            return Result(0, url + '\n')
        return Result(0)

    def open_url(self, url):
        self.opened.append(url)
        return True

    def system(self, **over):
        over.setdefault('open_url', self.open_url)
        over.setdefault('detect_drive', lambda: list(self.drives))
        return super().system(**over)

    def new(self, *args, **over):
        """ork new-project with options (no questions asked)."""
        return self.orch_default('new-project', *args, **over)

    def calls(self, program):
        return [argv for argv, _ in self.run_calls if Path(argv[0]).name == program]

    @property
    def engine_instances(self):
        return self.root / 'engine' / 'instances'

    def project(self, pid='clinic-agenda'):
        return load_config(self.engine_instances / pid)

    def assert_complete(self, instance):
        cfg = load_config(instance)  # the engine's own validation
        coder, reviewer = cfg.data['roles']['coder'], cfg.data['roles']['reviewer']
        self.assertNotEqual(coder, reviewer)
        self.assertEqual(json.loads((instance / 'plan.json').read_text(encoding='utf-8')),
                         {'schema_version': 1, 'tasks': []})
        for rel in ('templates/coder.md', 'templates/reviewer.md'):
            text = (instance / rel).read_text(encoding='utf-8')
            self.assertIn('{{task_id}}', text)
            self.assertTrue(text.isascii())  # English text
            self.assertNotIn('Sei ', text)
        self.assertEqual(cfg.agents[coder]['instructions'], {'code': 'templates/coder.md'})
        self.assertEqual(cfg.agents[reviewer]['instructions'], {'review': 'templates/reviewer.md'})
        self.assertEqual(home.default_instance(self.system().settings), instance)
        return cfg


class StorageTimesAgents(WizardCase):
    """Valid settings for every combination of storage and AI assistants found."""

    def test_every_combination_is_valid(self):
        drive = self.root / 'My Drive'
        drive.mkdir()
        for storage in ('github', 'gdrive', 'local'):
            for found in (('codex', 'claude'), ('codex',), ('claude',)):
                with self.subTest(storage=storage, found=found):
                    self.which_map = {'git': '/bin/git', **{cli: f'/bin/{cli}' for cli in found}}
                    self.drives = [str(drive)]
                    name = f'{storage} {"-".join(found)}'
                    args = ['--name', name, '--storage', storage, '--yes']
                    if storage == 'github':
                        args += ['--github-url', GITHUB]
                    self.assertEqual(self.new(*args), 0, self.text)
                    instance = self.engine_instances / wizard.project_id(name)
                    cfg = self.assert_complete(instance)
                    roles = cfg.data['roles']
                    if len(found) == 2:
                        self.assertEqual((roles['coder'], roles['reviewer']), ('codex', 'claude'))
                    else:
                        # A single program: two separate assistants.
                        self.assertEqual((roles['coder'], roles['reviewer']),
                                         (f'{found[0]}-coder', f'{found[0]}-reviewer'))
                        self.assertEqual(cfg.agents[roles['coder']]['command'][0], found[0])
                        self.assertEqual(cfg.agents[roles['reviewer']]['command'][0], found[0])
                    mode = cfg.data['storage']['mode']
                    self.assertEqual(mode, storage)
                    if storage == 'github':
                        self.assertEqual(cfg.data['repositories']['app']['url'], GITHUB)
                        self.assertEqual(list(cfg.data['repositories']['app']['integration_branches']), ['main'])
                    else:
                        folder = Path(cfg.data['storage']['project_dir'])
                        self.assertTrue(folder.is_dir())
                        if storage == 'gdrive':
                            self.assertEqual(folder.parent, drive)
                    self.assertEqual(cfg.data['autonomy'], 'balanced')
                    self.assertEqual(cfg.data['workers']['development'], 1)

    def test_a_new_task_on_the_new_project_makes_a_valid_plan(self):
        self.assertEqual(self.new('--name', 'Clinic agenda', '--storage', 'local', '--yes'), 0)
        answers = ('Report', 'Print the report', 'It prints', '', '', '')
        self.assertEqual(self.orch_default('menu', stdin=Keys('6', *answers, 'y', '0')), 0)
        self.assertIn('Your approval is asked before it goes into your project', self.text)  # balanced
        instance = self.engine_instances / 'clinic-agenda'
        plan = json.loads((instance / 'plan.json').read_text(encoding='utf-8'))
        cfg = load_config(instance)
        self.assertEqual(len(plan['tasks']), 1)
        self.assertEqual(validate_plan(plan, cfg, cfg.data['workers']['development'])[0], [])


class NoAssistant(WizardCase):
    def test_explains_and_stops_cleanly(self):
        self.which_map = {'git': '/bin/git'}
        self.assertEqual(self.new('--name', 'Clinic agenda', '--storage', 'local', '--yes'), 0)
        self.assertIn('No AI assistant was found', self.text)
        self.assertIn('https://docs.claude.com/en/docs/claude-code', self.text)
        self.assertIn('https://github.com/openai/codex', self.text)
        self.assertIn('No project was created', self.text)
        self.assertNotIn('Traceback', self.text)
        self.assertFalse(self.engine_instances.exists())

    def test_detection_sends_no_request_to_the_assistants(self):
        self.assertEqual(self.new('--name', 'Clinic agenda', '--storage', 'local', '--yes'), 0)
        for argv in self.calls('codex') + self.calls('claude'):
            self.assertIn(argv[1:], (['--version'], ['login', 'status']))


class Interactive(WizardCase):
    def test_local_folder_with_choices(self):
        keys = Keys('Clinic agenda', '2', '', 'y',   # name, local folder (default, created after a yes)
                    '', '',                          # coder ChatGPT/Codex, reviewer Claude (defaults)
                    '2', '3', '', '')                # 2 coders, supervised, suggested check, create
        self.assertEqual(self.orch_default('new-project', stdin=keys), 0, self.text)
        cfg = self.assert_complete(self.engine_instances / 'clinic-agenda')
        self.assertEqual(cfg.data['roles'], {'coder': 'codex', 'reviewer': 'claude'})
        self.assertEqual(cfg.data['workers']['development'], 2)
        self.assertEqual(cfg.agents['codex']['max_sessions'], 2)
        self.assertEqual(cfg.agents['claude']['max_sessions'], 1)
        self.assertEqual(cfg.data['autonomy'], 'supervised')
        self.assertEqual(Path(cfg.data['storage']['project_dir']), self.home / 'Clinic agenda')
        self.assertTrue((self.home / 'Clinic agenda').is_dir())
        for text in ('GitHub (recommended)', 'use up your AI subscription faster', 'autonomous: asks you only',
                     'balanced: also asks your approval before each finished task',
                     'supervised: also asks your approval before it starts each task', 'Next steps'):
            self.assertIn(text, self.text)

    def test_choose_coder_and_reviewer(self):
        keys = Keys('Clinic agenda', '2', '', 'y', '2', '1', '', '', '', '')  # Claude codes, Codex checks
        self.assertEqual(self.orch_default('new-project', stdin=keys), 0, self.text)
        self.assertEqual(self.project().data['roles'], {'coder': 'claude', 'reviewer': 'codex'})

    def test_same_program_for_both_stays_two_assistants(self):
        keys = Keys('Clinic agenda', '2', '', 'y', '2', '2', '', '', '', '')
        self.assertEqual(self.orch_default('new-project', stdin=keys), 0, self.text)
        self.assertEqual(self.project().data['roles'], {'coder': 'claude-coder', 'reviewer': 'claude-reviewer'})
        self.assertIn('as two separate assistants', self.text)

    def test_nothing_is_created_without_the_final_yes(self):
        keys = Keys('Clinic agenda', '2', '', 'y', '', '', '', '', '', 'n')
        self.assertEqual(self.orch_default('new-project', stdin=keys), 0)
        self.assertIn('Nothing was created', self.text)
        self.assertFalse(self.engine_instances.exists())
        self.assertFalse((self.home / 'Clinic agenda').exists())

    def test_existing_folder_and_suggested_tests(self):
        folder = self.root / 'existing'
        (folder / 'tests').mkdir(parents=True)
        (folder / 'conftest.py').write_text('', encoding='utf-8')
        keys = Keys('Clinic agenda', '2', str(folder), '', '', '', '', '', '')
        self.assertEqual(self.orch_default('new-project', stdin=keys), 0, self.text)
        self.assertIn('This folder already has files', self.text)
        cfg = self.project()
        self.assertEqual(cfg.data['validation']['steps'], [{'name': 'tests', 'command': ['/usr/bin/python3', '-m',
                                                                                        'pytest', '-q']}])

    def test_own_check_command(self):
        keys = Keys('Clinic agenda', '2', '', 'y', '', '', '', '', '2', '', 'make check', '')
        self.assertEqual(self.orch_default('new-project', stdin=keys), 0, self.text)
        self.assertEqual(self.project().data['validation']['steps'][0]['command'], ['make', 'check'])

    def test_google_drive_is_offered_when_found(self):
        drive = self.root / 'My Drive'
        drive.mkdir()
        self.drives = [str(drive)]
        keys = Keys('Clinic agenda', '2', '', 'y', '', '', '', '', '', '')
        self.assertEqual(self.orch_default('new-project', stdin=keys), 0, self.text)
        self.assertIn('Google Drive: your project folder inside Google Drive', self.text)
        cfg = self.project()
        self.assertEqual(cfg.data['storage'], {'mode': 'gdrive', 'project_dir': str(drive / 'Clinic agenda')})

    def test_google_drive_not_offered_when_missing(self):
        self.orch_default('new-project', stdin=Keys('Clinic agenda', ''))
        self.assertIn('GitHub (recommended)', self.text)
        self.assertNotIn('Google Drive:', self.text)

    def test_end_of_input_stops_cleanly(self):
        self.assertEqual(self.orch_default('new-project', stdin=Keys('Clinic agenda')), 1)
        self.assertIn('Nothing was created', self.text)
        self.assertNotIn('Traceback', self.text)
        self.assertFalse(self.engine_instances.exists())

    def test_menu_choice_8_runs_the_wizard(self):
        keys = Keys('8', 'Clinic agenda', '2', '', 'y', '', '', '', '', '', '', '0')
        self.assertEqual(self.ork('menu', stdin=keys), 0, self.text)
        self.assertIn('menu - project: instance', self.text)
        self.assert_complete(self.engine_instances / 'clinic-agenda')
        self.assertEqual(self.text.count('Choose a number and press Enter:'), 2)


class GitHub(WizardCase):
    def answers_after_github(self):
        return ('', '', '', '', '', '')  # agents, coders, autonomy, check, create

    def test_existing_repository_is_checked(self):
        keys = Keys('Clinic agenda', '', '1', 'not an address', 'https://github.com/someone/secret',
                    GITHUB, *self.answers_after_github())
        self.assertEqual(self.orch_default('new-project', stdin=keys), 0, self.text)
        self.assertIn('This is not a repository address', self.text)
        self.assertIn('This repository was not found', self.text)
        self.assertIn('The repository can be used.', self.text)
        cfg = self.project()
        self.assertEqual(cfg.data['repositories']['app']['url'], GITHUB)
        self.assertEqual(cfg.data['storage'], {'mode': 'github'})
        self.assertEqual(self.calls('git'), [['/bin/git', 'ls-remote', '--symref', 'https://github.com/someone/secret'],
                                             ['/bin/git', 'ls-remote', '--symref', GITHUB]])
        self.assertEqual(self.opened, [])
        env = [kw['env'] for argv, kw in self.run_calls if Path(argv[0]).name == 'git'][0]
        self.assertEqual(env['GIT_TERMINAL_PROMPT'], '0')

    def test_access_denied_is_explained(self):
        url = 'https://github.com/someone/private'
        self.remotes[url] = Result(128, '', "fatal: Authentication failed for 'https://github.com/someone/private/'")
        self.assertEqual(self.new('--name', 'Clinic agenda', '--github-url', url), 1)
        self.assertIn('Access was denied. Sign in to GitHub', self.text)
        self.assertFalse(self.engine_instances.exists())

    def test_problem_messages(self):
        self.assertIn('not found', wizard.remote_problem('remote: Repository not found.'))
        self.assertIn('Access was denied', wizard.remote_problem('fatal: could not read Username for x'))
        self.assertIn('could not be reached', wizard.remote_problem('Could not resolve host: github.com'))
        self.assertEqual(wizard.normalize_url('github.com/a/b/'), 'https://github.com/a/b')
        self.assertIsNone(wizard.normalize_url('my project'))

    def test_create_private_repository_with_gh(self):
        self.which_map['gh'] = '/bin/gh'
        keys = Keys('Clinic agenda', '', '',        # GitHub, no repository yet
                    '', 'y',                         # private (default), explicit yes
                    '',                              # empty: start with a README
                    *self.answers_after_github())
        self.assertEqual(self.orch_default('new-project', stdin=keys), 0, self.text)
        self.assertIn(['/bin/gh', 'repo', 'create', 'clinic-agenda', '--private'], self.calls('gh'))
        url = 'https://github.com/someone/clinic-agenda.git'
        self.assertEqual(self.project().data['repositories']['app']['url'], url)
        push = [argv for argv in self.calls('git') if 'push' in argv]
        self.assertEqual(len(push), 1)
        self.assertEqual(push[0][-2:], [url, 'HEAD:refs/heads/main'])
        self.assertIn('Only you (private) (default)', self.text)
        self.assertEqual(self.opened, [])

    def test_gh_creation_needs_a_yes(self):
        self.which_map['gh'] = '/bin/gh'
        keys = Keys('Clinic agenda', '', '', '', 'n', GITHUB, *self.answers_after_github())
        self.assertEqual(self.orch_default('new-project', stdin=keys), 0, self.text)
        self.assertFalse([argv for argv in self.calls('gh') if argv[1:3] == ['repo', 'create']])
        self.assertEqual(self.opened, [wizard.GITHUB_NEW])  # falls back to the guided path

    def test_scripted_gh_creation(self):
        self.which_map['gh'] = '/bin/gh'
        self.assertEqual(self.new('--name', 'Clinic agenda', '--create-github-repo'), 1)
        self.assertIn('Add --yes to confirm', self.text)
        self.assertEqual(self.new('--name', 'Clinic agenda', '--create-github-repo', '--yes'), 0, self.text)
        self.assertIn(['/bin/gh', 'repo', 'create', 'clinic-agenda', '--private'], self.calls('gh'))

    def test_guided_path_without_gh(self):
        keys = Keys('Clinic agenda', '', '', GITHUB, *self.answers_after_github())
        self.assertEqual(self.orch_default('new-project', stdin=keys), 0, self.text)
        self.assertEqual(self.opened, [wizard.GITHUB_NEW])
        for text in ('Repository name: clinic-agenda', 'Choose "Private"', 'Do NOT add a README'):
            self.assertIn(text, self.text)
        self.assertEqual(self.project().data['repositories']['app']['url'], GITHUB)

    def test_guided_path_when_gh_is_not_signed_in(self):
        self.which_map['gh'] = '/bin/gh'
        self.gh_signed_in = False
        keys = Keys('Clinic agenda', '', '', GITHUB, *self.answers_after_github())
        self.assertEqual(self.orch_default('new-project', stdin=keys), 0, self.text)
        self.assertEqual(self.opened, [wizard.GITHUB_NEW])
        self.assertFalse([argv for argv in self.calls('gh') if argv[1:3] == ['repo', 'create']])

    def test_browser_that_does_not_open_shows_the_address(self):
        keys = Keys('Clinic agenda', '', '', GITHUB, *self.answers_after_github())
        self.assertEqual(self.orch_default('new-project', stdin=keys, open_url=lambda url: False), 0)
        self.assertIn(f'Open this page in your browser: {wizard.GITHUB_NEW}', self.text)


class EmptyRepositoryWithRealGit(WizardCase):
    """An empty repository gets a first version, so the engine has a starting point."""

    def setUp(self):
        super().setUp()
        git = shutil.which('git')
        if not git:
            self.skipTest('git is not installed')
        self.git = git
        self.which_map['git'] = git
        self.bare = self.root / 'remote.git'
        subprocess.run([git, 'init', '-q', '--bare', str(self.bare)], check=True)

    def fake_run(self, argv, **kw):
        if Path(argv[0]).name.startswith('git'):
            self.run_calls.append((list(argv), kw))
            return subprocess.run(argv, **kw)
        return super().fake_run(argv, **kw)

    def files(self, branch='main'):
        out = subprocess.run([self.git, '--git-dir', str(self.bare), 'ls-tree', '-r', '--name-only', branch],
                             capture_output=True, text=True, check=True).stdout
        return sorted(out.split())

    def test_files_of_a_folder_become_the_first_version(self):
        seed = self.root / 'my files'
        (seed / 'src').mkdir(parents=True)
        (seed / 'src' / 'app.py').write_text('print("hi")\n', encoding='utf-8')
        (seed / '.env').write_text('SECRET=1\n', encoding='utf-8')
        args = ('--name', 'Clinic agenda', '--github-url', str(self.bare), '--project-dir', str(seed), '--publish-files')
        self.assertEqual(self.new(*args), 0, self.text)
        self.assertEqual(self.files(), ['src/app.py'])  # never the secrets
        cfg = self.project()
        self.assertEqual(cfg.data['repositories']['app']['url'], str(self.bare))
        self.assertEqual(list(cfg.data['repositories']['app']['integration_branches']), ['main'])
        info, problem = wizard.check_repository(self.system(), self.git, str(self.bare))
        self.assertEqual((info['empty'], info['branch'], problem), (False, 'main', None))

    def test_readme_when_there_are_no_files(self):
        keys = Keys('Clinic agenda', '', '1', str(self.bare), '', *('',) * 6)
        self.assertEqual(self.orch_default('new-project', stdin=keys), 0, self.text)
        self.assertIn('It is empty: Orchestrator will put a first version in it.', self.text)
        self.assertEqual(self.files(), ['README.md'])

    def test_existing_history_is_not_touched(self):
        seed = self.root / 'seed'
        seed.mkdir()
        for args in (['init', '-q'], ['symbolic-ref', 'HEAD', 'refs/heads/trunk']):
            subprocess.run([self.git, '-C', str(seed), *args], check=True)
        (seed / 'a.txt').write_text('a', encoding='utf-8')
        subprocess.run([self.git, '-C', str(seed), 'add', '.'], check=True)
        subprocess.run([self.git, '-C', str(seed), '-c', 'user.name=t',
                        '-c', f'user.email={storage_mod.GIT_EMAIL}', '-c',
                        'commit.gpgsign=false', 'commit', '-qm', 'x'], check=True)
        subprocess.run([self.git, '-C', str(seed), 'push', '-q', str(self.bare), 'trunk'], check=True)
        self.assertEqual(self.new('--name', 'Clinic agenda', '--github-url', str(self.bare)), 0, self.text)
        self.assertEqual(self.files('trunk'), ['a.txt'])
        self.assertFalse([argv for argv, _ in self.run_calls if 'push' in argv])
        self.assertEqual(list(self.project().data['repositories']['app']['integration_branches']), ['trunk'])


class Choices(WizardCase):
    def test_scripted_coder_reviewer_and_coders(self):
        args = ('--name', 'Clinic agenda', '--storage', 'local', '--yes')
        self.assertEqual(self.new(*args, '--coder', 'claude', '--coders', '3', '--autonomy', 'autonomous'), 0)
        cfg = self.project()
        self.assertEqual(cfg.data['roles'], {'coder': 'claude', 'reviewer': 'codex'})
        self.assertEqual(cfg.data['workers']['development'], 3)
        self.assertEqual(cfg.agents['claude']['max_sessions'], 3)
        self.assertEqual(cfg.data['autonomy'], 'autonomous')

    def test_number_of_coders_is_limited(self):
        for count in ('0', '4'):
            self.assertEqual(self.new('--name', 'Clinic agenda', '--storage', 'local', '--yes', '--coders', count), 2)
            self.assertIn('from 1 to 3', self.text)

    def test_missing_program_is_refused(self):
        self.which_map.pop('claude')
        self.assertEqual(self.new('--name', 'Clinic agenda', '--storage', 'local', '--yes', '--reviewer', 'claude'), 1)
        self.assertIn('Claude (Claude Code) was not found', self.text)

    def test_coder_and_reviewer_are_never_the_same_assistant(self):
        self.assertEqual(wizard.agent_ids('codex', 'codex'), ('codex-coder', 'codex-reviewer'))
        answers = {'id': 'x', 'name': 'X', 'autonomy': 'balanced', 'coders': 1, 'coder': 'codex', 'reviewer': 'codex',
                   'check_name': 'checks', 'check': ['python', '-V'], 'storage': 'local', 'project_dir': '/tmp/x'}
        data = wizard.build_project(answers)
        self.assertNotEqual(data['roles']['coder'], data['roles']['reviewer'])
        # The wizard refuses to build settings where both jobs go to one assistant...
        with unittest.mock.patch.object(wizard, 'agent_ids', return_value=('codex', 'codex')):
            with self.assertRaises(ValueError):
                wizard.build_project(answers)
        # ...and the engine refuses them too.
        data['roles']['reviewer'] = data['roles']['coder']
        with self.assertRaises(ConfigError) as ctx:
            ProjectConfig(data, self.root)
        self.assertIn('coder e reviewer devono essere agenti distinti', str(ctx.exception))

    def test_unsigned_codex_is_reported(self):
        self.codex_signed_in = False
        self.assertEqual(self.new('--name', 'Clinic agenda', '--storage', 'local', '--yes'), 0)
        self.assertIn('not signed in: sign in with: codex login', self.text)

    def test_suggested_checks(self):
        folder = self.root / 'f'
        folder.mkdir()
        self.assertEqual(wizard.suggest_check(folder, 'py')[1][:2], ['py', '-c'])
        (folder / 'tests').mkdir()
        self.assertEqual(wizard.suggest_check(folder, 'py')[1], ['py', '-m', 'unittest', 'discover', '-s', 'tests'])
        (folder / 'pytest.ini').write_text('', encoding='utf-8')
        self.assertEqual(wizard.suggest_check(folder, 'py')[1], ['py', '-m', 'pytest', '-q'])
        self.assertEqual(wizard.suggest_check(None, 'py')[0], 'checks')

    def test_syntax_check_works_and_writes_nothing(self):
        folder = self.root / 'code'
        folder.mkdir()
        (folder / 'good.py').write_text('x = 1\n', encoding='utf-8')
        command = wizard.suggest_check(folder, shutil.which('python3') or 'python3')[1]
        self.assertEqual(subprocess.run(command, cwd=folder, capture_output=True).returncode, 0)
        (folder / 'bad.py').write_text('x = (\n', encoding='utf-8')
        self.assertEqual(subprocess.run(command, cwd=folder, capture_output=True).returncode, 1)
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ['bad.py', 'good.py'])

    def test_validation_option_on_windows_keeps_backslashes(self):
        args = ('--name', 'Clinic agenda', '--storage', 'local', '--yes', '--validation', r'C:\tools\check.cmd --all')
        self.assertEqual(self.new(*args, platform='win32'), 0, self.text)
        self.assertEqual(self.project().data['validation']['steps'][0]['command'], [r'C:\tools\check.cmd', '--all'])


class ExistingProject(WizardCase):
    args = ('--name', 'Clinic agenda', '--storage', 'local', '--yes')

    def test_refuses_to_replace_without_confirmation(self):
        self.assertEqual(self.new(*self.args), 0)
        instance = self.engine_instances / 'clinic-agenda'
        before = (instance / 'project.json').read_bytes()
        self.assertEqual(self.new('--name', 'Clinic agenda', '--storage', 'local', '--autonomy', 'supervised'), 1)
        self.assertIn('A project already exists', self.text)
        self.assertEqual((instance / 'project.json').read_bytes(), before)

    def test_replaces_with_confirmation_and_keeps_a_backup(self):
        self.assertEqual(self.new(*self.args), 0)
        instance = self.engine_instances / 'clinic-agenda'
        before = (instance / 'project.json').read_bytes()
        self.assertEqual(self.new(*self.args, '--autonomy', 'supervised'), 0, self.text)
        self.assertEqual(self.project().data['autonomy'], 'supervised')
        [backup] = instance.glob('backup-*')
        self.assertEqual((backup / 'project.json').read_bytes(), before)

    def test_replacing_a_project_that_ran_moves_its_whole_history(self):
        # The old engine state (installed plan, task states, approvals, logs, commands) must not
        # stay: the engine would go on with the old tasks in the new project.
        self.assertEqual(self.new(*self.args), 0)
        instance = self.engine_instances / 'clinic-agenda'
        old = {'state/plan/current.json': {'schema_version': 1, 'tasks': [{'id': 'T1'}]},
               'state/service.json': {'plan': {'rev': 3, 'sha': 'abc'}},
               'state/tasks/T1.json': {'id': 'T1', 'status': 'DONE', 'started': True},
               'state/approvals.json': {'k': {'by': 'human'}},
               'control/inbox/000001-stop.json': {'cmd': 'stop'},
               'logs/activity.log': 'old activity\n',
               'backup-20200101T000000000000Z/project.json': {'old': True}}
        for rel, content in old.items():
            path = instance / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content if isinstance(content, str) else json.dumps(content), encoding='utf-8')
        before = (instance / 'project.json').read_bytes()
        self.assertEqual(self.new(*self.args, '--autonomy', 'supervised'), 0, self.text)
        for gone in ('state', 'control', 'logs'):
            self.assertFalse((instance / gone).exists(), gone)
        self.assertEqual(json.loads((instance / 'plan.json').read_text(encoding='utf-8'))['tasks'], [])
        self.assertEqual(self.project().data['autonomy'], 'supervised')
        # The older backup stays where it was; the new backup has everything else.
        self.assertTrue((instance / 'backup-20200101T000000000000Z' / 'project.json').is_file())
        [backup] = [p for p in instance.glob('backup-*') if p.name != 'backup-20200101T000000000000Z']
        self.assertEqual((backup / 'project.json').read_bytes(), before)
        for rel in old:
            if not rel.startswith('backup-'):
                self.assertTrue((backup / rel).is_file(), rel)
        self.assertIn('settings, tasks and history', self.text)
        # The engine starting on the new project sees no installed plan and no old task.
        from orchestrator.core.service import Service
        svc = Service(instance, echo=False)
        self.assertEqual(svc.store.tasks(), {})
        self.assertFalse((svc.svc.get('plan') or {}).get('rev'))

    def test_interactive_no_asks_another_name(self):
        self.assertEqual(self.new(*self.args), 0)
        before = (self.engine_instances / 'clinic-agenda' / 'project.json').read_bytes()
        keys = Keys('Clinic agenda', 'n', 'Clinic two', '2', '', 'y', '', '', '', '', '', '')
        self.assertEqual(self.orch_default('new-project', stdin=keys), 0, self.text)
        self.assertIn('Choose another name.', self.text)
        self.assertEqual((self.engine_instances / 'clinic-agenda' / 'project.json').read_bytes(), before)
        self.assert_complete(self.engine_instances / 'clinic-two')

    def snapshot(self, folder):
        return sorted((str(p.relative_to(folder)), p.read_bytes() if p.is_file() else None)
                      for p in folder.rglob('*'))

    def test_folder_that_is_not_a_project_is_never_moved(self):
        # A non-empty folder without project.json (a documents folder, a home...) is not replaced,
        # even with --yes: nothing is moved, nothing is created.
        other = self.root / 'documents'
        (other / 'photos').mkdir(parents=True)
        (other / 'letter.txt').write_text('keep me', encoding='utf-8')
        (other / 'photos' / 'a.jpg').write_bytes(b'\x00\x01')
        before = self.snapshot(other)
        args = ('--name', 'Clinic agenda', '--storage', 'github', '--github-url', GITHUB, '--yes',
                '--instance-dir', str(other))
        self.assertNotEqual(self.new(*args), 0)
        self.assertIn('not an Orchestrator project', self.text)
        self.assertNotIn('A project already exists', self.text)
        self.assertEqual(self.snapshot(other), before)
        self.assertIsNone(home.default_instance(self.system().settings))

    def test_interactive_folder_that_is_not_a_project_asks_another_name(self):
        instance = self.engine_instances / 'clinic-agenda'
        instance.mkdir(parents=True)
        (instance / 'notes.txt').write_text('mine', encoding='utf-8')
        keys = Keys('Clinic agenda', 'Clinic two', '2', '', 'y', '', '', '', '', '', '')
        self.assertEqual(self.orch_default('new-project', stdin=keys), 0, self.text)
        self.assertIn('not an Orchestrator project', self.text)
        self.assertEqual(sorted(p.name for p in instance.iterdir()), ['notes.txt'])
        self.assert_complete(self.engine_instances / 'clinic-two')

    def test_engine_or_settings_folder_is_refused(self):
        settings_dir = Path(self.system().settings).parent
        settings_dir.mkdir(parents=True, exist_ok=True)
        (settings_dir / 'keep.txt').write_text('x', encoding='utf-8')
        (self.root / 'engine').mkdir(exist_ok=True)
        for folder in (self.root, self.root / 'engine', settings_dir):
            with self.subTest(folder=folder):
                (folder / 'project.json').write_text('{}', encoding='utf-8')  # even if it looks like one
                before = self.snapshot(folder)
                args = ('--name', 'Clinic agenda', '--storage', 'github', '--github-url', GITHUB, '--yes',
                        '--instance-dir', str(folder))
                self.assertEqual(self.new(*args), 1)
                self.assertIn('cannot hold a project', self.text)
                self.assertEqual(self.snapshot(folder), before)
                (folder / 'project.json').unlink()

    def test_project_started_while_answering_is_not_replaced(self):
        self.assertEqual(self.new(*self.args), 0)
        instance = self.engine_instances / 'clinic-agenda'
        before = self.snapshot(instance)
        from orchestrator.core.util import ProcessLock
        lock = ProcessLock(instance / 'instance.lock')
        self.addCleanup(lock.release)
        real = wizard.Wizard.step_check

        def start_engine_meanwhile(self_):
            real(self_)
            self.assertTrue(lock.try_acquire())
        with unittest.mock.patch.object(wizard.Wizard, 'step_check', start_engine_meanwhile):
            self.assertEqual(self.new(*self.args, '--autonomy', 'supervised'), 1)
        self.assertIn('is running', self.text)
        lock.release()
        # engine_state() leaves empty lock files behind when it checks: they are not project data.
        self.assertEqual([p for p in self.snapshot(instance) if not p[0].endswith('.lock')],
                         [p for p in before if not p[0].endswith('.lock')])
        self.assertEqual(list(instance.glob('backup-*')), [])

    def test_running_project_is_never_replaced(self):
        self.assertEqual(self.new(*self.args), 0)
        from orchestrator.core.util import ProcessLock
        lock = ProcessLock(self.engine_instances / 'clinic-agenda' / 'instance.lock')
        self.assertTrue(lock.try_acquire())
        self.addCleanup(lock.release)
        self.assertEqual(self.new(*self.args), 1)
        self.assertIn('is running', self.text)


class Help(WizardCase):
    def test_help_no_longer_says_later_version(self):
        self.assertEqual(self.orch_default('help'), 0)
        [line] = [x for x in self.text.splitlines() if 'ork new-project' in x]
        self.assertNotIn('later version', line)

    def test_wizard_text_has_no_internal_jargon(self):
        source = Path(wizard.__file__).read_text(encoding='utf-8')
        texts = [re.sub(r'\{\{\w+\}\}', '', text) for text in  # placeholders are filled in by the engine
                 (*wizard.STORAGE_TEXT.values(), *wizard.AUTONOMY_TEXT.values(), wizard.CODER_TEMPLATE,
                  wizard.REVIEWER_TEMPLATE)]
        for word in ('gate', 'worktree', 'quarantine', 'supervise '):
            for text in texts:
                self.assertNotIn(word, text)
        self.assertNotIn('Sei ', source)


if __name__ == '__main__':
    unittest.main()
