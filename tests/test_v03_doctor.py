import json
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

from test_v03_support import V03Case  # noqa: I001  (sets up the test environment first)
from orchestrator.ui import commands

ALL = {'git': '/usr/bin/git', 'claude': '/usr/bin/claude', 'codex': '/usr/bin/codex'}


class Doctor(V03Case):
    def setUp(self):
        super().setUp()
        self.which_map = dict(ALL)
        self.github()

    def github(self, url='https://github.com/example/app.git'):
        data = json.loads((self.instance / 'project.json').read_text(encoding='utf-8'))
        data['repositories']['app']['url'] = url
        (self.instance / 'project.json').write_text(json.dumps(data), encoding='utf-8')

    def problems(self):
        """Every ERROR/WARN line must be followed by a one-line Fix."""
        lines = self.out.getvalue().splitlines()
        found = []
        for index, line in enumerate(lines):
            if line.startswith(('ERROR ', 'WARN ')):
                self.assertTrue(lines[index + 1].strip().startswith('Fix: '), line)
                self.assertTrue(lines[index + 1].strip()[5:], line)
                found.append((line, lines[index + 1].strip()[5:]))
        return found

    def test_all_good(self):
        self.assertEqual(self.ork('doctor'), 0, self.text)
        self.assertEqual(self.problems(), [])
        self.assertIn('OK     Python 3.12.1', self.text)
        self.assertIn('Everything needed is in place.', self.text)
        programs = [argv for argv, _ in self.run_calls]
        self.assertEqual(programs, [['/usr/bin/git', '--version'],
                                    ['/usr/bin/git', '-c', 'user.useConfigOnly=true', 'var', 'GIT_AUTHOR_IDENT'],
                                    ['/usr/bin/git', '-c', 'user.useConfigOnly=true', 'var', 'GIT_COMMITTER_IDENT'],
                                    ['/usr/bin/git', 'ls-remote', '--heads', 'https://github.com/example/app.git']])
        for _, options in self.run_calls[1:]:
            self.assertEqual(options['env']['GIT_TERMINAL_PROMPT'], '0')
            self.assertEqual(options['stdin'], subprocess.DEVNULL)

    def test_never_runs_ai_assistants(self):
        self.ork('doctor')
        self.assertEqual(self.popen_calls, [])
        for argv, _ in self.run_calls:
            self.assertNotIn(argv[0], ('claude', 'codex', ALL['claude'], ALL['codex']))

    def test_missing_git_has_fix_for_each_system(self):
        del self.which_map['git']
        fixes = {}
        for platform in ('win32', 'darwin', 'linux'):
            self.assertEqual(self.ork('doctor', platform=platform), 1)
            [(line, fix)] = self.problems()
            self.assertIn('git is missing', line)
            fixes[platform] = fix
        self.assertIn('winget install --id Git.Git -e', fixes['win32'])
        self.assertIn('xcode-select --install', fixes['darwin'])
        self.assertIn('package manager', fixes['linux'])
        self.assertEqual(self.run_calls, [])

    def test_old_python(self):
        self.assertEqual(self.ork('doctor', version_info=(3, 8, 10)), 1)
        [(line, fix)] = self.problems()
        self.assertIn('Python 3.8 is too old', line)
        self.assertIn('https://www.python.org/downloads/', fix)

    def test_no_ai_assistant(self):
        del self.which_map['claude'], self.which_map['codex']
        self.assertEqual(self.ork('doctor'), 1)
        problems = self.problems()
        self.assertIn('No AI assistant was found', problems[0][0])
        # The project's configured assistants are named, each with its fix.
        self.assertEqual(sorted(p[0].split('"')[1] for p in problems[1:]), ['claude', 'codex'])
        self.assertTrue(all('Claude Code' in fix for _, fix in problems))

    def test_unreachable_remote(self):
        def run(argv, **kw):
            self.run_calls.append((argv, kw))
            return type('R', (), {'returncode': 128 if 'ls-remote' in argv else 0})()
        self.assertEqual(self.ork('doctor', run=run), 1)
        [(line, fix)] = self.problems()
        self.assertIn('"app" cannot be reached', line)
        self.assertNotIn('github.com', line)  # addresses may contain credentials
        self.assertIn('internet connection', fix)

    def test_remote_timeout_and_broken_git(self):
        def run(argv, **kw):
            raise subprocess.TimeoutExpired(argv, 1)
        self.assertEqual(self.ork('doctor', run=run), 1)
        lines = [line for line, _ in self.problems()]
        self.assertTrue(any('does not work' in line for line in lines))
        self.assertTrue(any('cannot be reached' in line for line in lines))

    def test_other_storage_modes_skip_remote(self):
        data = json.loads((self.instance / 'project.json').read_text(encoding='utf-8'))
        data['storage'] = {'mode': 'local'}
        (self.instance / 'project.json').write_text(json.dumps(data), encoding='utf-8')
        with patch('orchestrator.ui.commands.load_config') as load:
            load.return_value.agents = {}
            load.return_value.data = data
            self.ork('doctor')
        self.assertEqual([argv[1] for argv, _ in self.run_calls], ['--version'])

    def test_unwritable_folders(self):
        real, logs = commands._writable, self.instance / 'logs'
        # Exact folder: the path of the working copy or of the temporary folder may contain the same word.
        with patch('orchestrator.ui.commands._writable', side_effect=lambda p: Path(p) != logs and real(p)):
            self.assertEqual(self.ork('doctor'), 1)
        [(line, fix)] = self.problems()
        self.assertIn(f'The folder {logs} cannot be written', line)
        self.assertIn('permissions', fix)

    def test_broken_project_settings(self):
        (self.instance / 'project.json').write_text('{"schema_version": 1}', encoding='utf-8')
        self.assertEqual(self.ork('doctor'), 1)
        [(line, fix)] = self.problems()
        self.assertIn('project settings have a problem', line)
        self.assertIn('ork new-project', fix)

    def test_no_default_project_is_a_note_not_an_error(self):
        self.assertEqual(self.orch_default('doctor'), 0)
        [(line, fix)] = self.problems()
        self.assertIn('No project is selected', line)
        self.assertEqual(fix, 'Create a project with: ork new-project')
        self.assertFalse((self.root / 'config').exists())  # checking does not create folders


if __name__ == '__main__':
    unittest.main()
