"""V31 (V4UX-01, 03, 04, 05, 24, 26): the installation says what really happened, on the three systems.

Programs are always fake: a recorder for install.py, small shell scripts in a private PATH for the POSIX
starters. The .cmd starters cannot run here: they are checked as text.
"""
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from test_v07_support import ROOT, V07Case, installer  # noqa: I001

SH = shutil.which('sh') or '/bin/sh'
POSIX = os.name != 'nt' and Path(SH).is_file()


def lines_of(name):
    return (ROOT / name).read_bytes().decode('ascii').split('\r\n')


class AssistantReallyInstalled(V07Case):
    """V4UX-01: exit code 0 is not enough ("curl ... | bash" gives 0 even without a connection)."""

    def setUp(self):
        super().setUp()
        del self.which_map['claude']
        self.which_map.update(curl='/usr/bin/curl', bash='/bin/bash', npm='/usr/bin/npm')
        self.answers = ['y', 'n', 'y', 'n']                  # icons, PATH, Claude Code, Codex

    def run_install(self, platform=None):
        self.assertEqual(self.install('--target', str(self.target), platform=platform), 0, self.text)

    def test_exit_code_zero_without_the_program(self):
        self.run_install()
        self.assertNotIn('Claude Code is installed', self.text)
        self.assertIn('Claude Code was not installed', self.text)
        self.assertIn('Check the internet connection', self.text)
        self.assertIn('curl -fsSL https://claude.ai/install.sh | bash', self.text.split('was not installed')[1])

    def test_installer_error(self):
        self.ex.result = lambda argv: 1 if 'claude.ai' in ' '.join(argv) else 0
        self.run_install()
        self.assertIn('Claude Code was not installed: its installer stopped with an error.', self.text)
        self.assertIn(installer.CLAUDE_DOCS, self.text.split('was not installed')[1])

    def test_installed_in_a_folder_not_yet_in_path(self):
        folder = self.home / '.local' / 'bin'

        def result(argv):
            if 'claude.ai' in ' '.join(argv):
                folder.mkdir(parents=True)
                (folder / 'claude').write_text('', encoding='utf-8')
            return 0
        self.ex.result = result
        self.run_install()
        self.assertIn('Claude Code is installed.', self.text)
        [doctor] = [env for (argv, _), env in zip(self.ex.runs, self.ex.envs) if 'doctor' in argv]
        self.assertTrue(doctor['PATH'].startswith(str(folder)), 'ork doctor must find it too')

    def test_codex_in_the_npm_folder(self):
        self.answers = ['y', 'n', 'n', 'y']
        prefix = self.root / 'npm'
        (prefix / 'bin').mkdir(parents=True)
        self.ex.captured = lambda argv: (0, f'{prefix}\n') if 'prefix' in argv else (0, '')
        self.run_install()
        self.assertIn('Codex CLI was not installed', self.text)
        (prefix / 'bin' / 'codex').write_text('', encoding='utf-8')
        self.answers = ['n', 'n', 'y']                       # PATH, Claude Code, Codex (icons: remembered)
        self.run_install()
        self.assertIn('Codex CLI is installed.', self.text)

    def test_windows(self):
        self.which_map.update(powershell='powershell.exe')
        self.env['USERPROFILE'] = str(self.home)
        self.run_install('win32')
        self.assertIn('Claude Code was not installed', self.text)
        folder = self.home / '.local' / 'bin'
        folder.mkdir(parents=True)
        (folder / 'claude.exe').write_text('', encoding='utf-8')
        self.answers = ['n', 'y', 'n']                       # PATH, Claude Code, Codex (icons: remembered)
        self.run_install('win32')
        self.assertIn('Claude Code is installed.', self.text)


class DownloadMark(V07Case):
    """V4UX-03: the macOS mark of downloaded files."""
    platform = 'darwin'

    def setUp(self):
        super().setUp()
        self.marked = True
        self.removable = True

        def captured(argv):
            if '-p' in argv and installer.QUARANTINE in argv:
                return (0, '0083;65;Safari;\n') if self.marked else (1, '')
            return 0, ''

        def result(argv):
            if '-dr' in argv and self.removable:
                self.marked = False
            return 0
        self.ex.captured, self.ex.result = captured, result

    def removals(self):
        return [a for a in self.ex.calls if '-dr' in a]

    def run_install(self, *answers):
        self.answers = ['y', 'n', *answers]                  # icons, PATH
        self.assertEqual(self.install('--target', str(self.target)), 0, self.text)

    def test_removed_after_a_yes_only_from_our_files(self):
        self.run_install('y')
        [argv] = self.removals()
        self.assertEqual(argv[:3], ['/usr/bin/xattr', '-dr', installer.QUARANTINE])
        self.assertIn(str(self.target / 'launchers'), argv)
        for path in argv[3:]:
            self.assertEqual(Path(path).parent, self.target)
        self.assertIn('Orchestrator opens with a double-click', self.text)

    def test_no_means_untouched_with_instructions(self):
        self.run_install('n')
        self.assertEqual(self.removals(), [])
        self.assertIn('right-click', self.text)
        self.assertIn('Open Anyway', self.text)

    def test_failed_removal_is_not_called_done(self):
        self.removable = False
        self.run_install('y')
        self.assertIn('The mark could not be removed.', self.text)
        self.assertIn('Open Anyway', self.text)
        self.assertNotIn('opens with a double-click', self.text)

    def test_unmarked_files_ask_nothing(self):
        self.marked = False
        self.run_install()
        self.assertEqual(self.removals(), [])
        self.assertNotIn('downloaded from the internet', self.text)

    def test_other_systems_never_look(self):
        for platform in ('linux', 'win32'):
            self.assertIsNone(installer.allow_double_click(
                installer.Session(self.computer(platform), None), self.target))
        self.assertEqual(self.ex.ran(installer.QUARANTINE), [])


class LongPathsNotice(V07Case):
    """V4UX-24: the Windows limit of 260 characters is explained."""

    def run_install(self, code, out, platform='win32'):
        self.which_map.update(powershell='powershell.exe')
        self.ex.captured = lambda argv: (code, out) if 'LongPathsEnabled' in argv else (0, '')
        self.assertEqual(self.install('--yes', '--target', str(self.target), platform=platform), 0, self.text)
        return 'only file paths up to 260 characters' in self.text

    def test_notice_only_when_the_limit_is_there(self):
        row = '    LongPathsEnabled    REG_DWORD    0x{}\r\n'
        self.assertTrue(self.run_install(0, row.format(0)))
        self.assertIn('Enable Win32 long paths', self.text)
        self.assertFalse(self.run_install(0, row.format(1)))
        self.assertTrue(self.run_install(1, ''), 'value missing: the limit is on')
        self.assertFalse(self.run_install(127, ''), 'unreadable: nothing is claimed')

    def test_not_on_linux(self):
        self.assertFalse(self.run_install(1, '', platform='linux'))
        self.assertEqual(self.ex.ran('LongPathsEnabled'), [])


class WindowsStarters(unittest.TestCase):
    def index(self, lines, text):
        found = [i for i, line in enumerate(lines) if text in line]
        self.assertTrue(found, text)
        return found[0]

    def test_started_inside_the_zip(self):
        """V4UX-04: said before looking for Python."""
        lines = lines_of('install.cmd')
        python = self.index(lines, 'where py ')
        for name in ('install.py', 'orchestrator\\__init__.py'):
            self.assertLess(self.index(lines, f'if not exist "%~dp0{name}" goto notextracted'), python)
        block = '\n'.join(lines[lines.index(':notextracted'):lines.index(':oldpython')])
        self.assertIn('Extract the zip first', block)
        self.assertIn('Extract All', block)
        self.assertIn('set "CODE=1"', block)
        self.assertIn('goto finish', block)

    def test_store_shortcut_is_recognised_and_explained(self):
        """V4UX-26: "python" that only opens the Microsoft Store."""
        for name in ('install.cmd', 'launchers/ork.cmd', 'launchers/orchestrator.cmd'):
            with self.subTest(name=name):
                lines = lines_of(name)
                for line in lines:
                    if 'set "PYEXE=python"' in line:
                        self.assertIn('python -c "import sys"', line, 'tested, not only found')
                noted = self.index(lines, 'set "STOREALIAS=1"')
                cleared = self.index(lines, 'if defined PYEXE set "STOREALIAS="')
                told = self.index(lines, 'if defined STOREALIAS echo')
                self.assertLess(noted, cleared)
                self.assertLess(cleared, told)
                self.assertGreater(told, lines.index(':nopython'))
                self.assertIn('Microsoft Store', lines[told])

    def test_python_called_installed_only_when_found(self):
        """V4UX-01: winget's exit code, then python.exe itself (3.12, not an older one)."""
        lines = lines_of('install.cmd')
        run = lines.index('winget install Python.Python.3.12')
        self.assertEqual(lines[run + 1], 'if errorlevel 1 goto wingetfailed')
        done = self.index(lines, 'echo Python is installed.')
        checks = [line for line in lines[run:done] if 'python.exe" set "NEWPY=1"' in line]
        self.assertEqual(len(checks), 2)
        for line in checks:
            self.assertIn('Python312*', line)
        self.assertIn('if defined NEWPY goto installed', lines[run:done])
        self.assertIn('goto page', lines[lines.index('if defined NEWPY goto installed'):lines.index(':installed')])
        self.assertIn('Python was not installed: winget stopped with an error.', '\n'.join(lines))

    def test_files_stay_valid_for_cmd(self):
        for name in ('install.cmd', 'launchers/ork.cmd', 'launchers/orchestrator.cmd'):
            raw = (ROOT / name).read_bytes()
            self.assertEqual(raw.count(b'\n'), raw.count(b'\r\n'), name)
            text = raw.decode('ascii')
            labels = {m.lower() for m in re.findall(r'(?m)^:(\w+)', text)}
            self.assertLessEqual({m.lower() for m in re.findall(r'goto\s+(\w+)', text)}, labels, name)
        self.assertEqual(lines_of('launchers/ork.cmd'), lines_of('launchers/orchestrator.cmd'))


@unittest.skipUnless(POSIX, 'POSIX shell scripts')
class DeveloperToolsOnlyOnMac(unittest.TestCase):
    """V4UX-05. The scripts name /usr/bin/python3: a copy with that path moved to a private folder makes the
    test independent of the Python of this computer."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        self.log = self.root / 'calls.log'
        for tool in ('sh', 'dirname', 'readlink'):
            found = shutil.which(tool)
            if not found:
                self.skipTest(f'{tool} not available')
            os.symlink(found, self.bin / tool)
        self.fake('open', 'exit 0')
        self.fake('python3', f'case "$*" in *version_info*) exit 0 ;; esac\necho python3 >> "{self.log}"')
        self.engine = self.root / 'engine'
        (self.engine / 'orchestrator').mkdir(parents=True)
        (self.engine / 'orchestrator' / '__init__.py').write_text('', encoding='utf-8')
        (self.engine / 'launchers').mkdir()
        for name in ('install.command', 'launchers/ork', 'launchers/orchestrator'):
            text = (ROOT / name).read_text(encoding='utf-8')
            self.assertIn('= /usr/bin/python3 ]', text)
            (self.engine / name).write_text(
                text.replace('= /usr/bin/python3 ]', f'= "{self.bin}/python3" ]'), encoding='utf-8')

    def fake(self, name, body):
        path = self.bin / name
        path.write_text(f'#!{SH}\n{body}\n', encoding='utf-8')
        path.chmod(0o755)

    def starts(self, name):
        self.log.unlink(missing_ok=True)
        subprocess.run([SH, str(self.engine / name)], capture_output=True, timeout=30, stdin=subprocess.DEVNULL,
                       env={'PATH': str(self.bin), 'ORCH_PYTHON_DIRS': ''}, cwd=str(self.root))
        return self.log.exists()

    def check(self, system, tools_code, expected):
        self.fake('uname', f'echo {system}')
        if tools_code is not None:
            self.fake('xcode-select', f'exit {tools_code}')
        for name in ('install.command', 'launchers/ork', 'launchers/orchestrator'):
            with self.subTest(system=system, tools=tools_code, name=name):
                self.assertEqual(self.starts(name), expected)

    def test_linux_uses_its_python(self):
        self.check('Linux', None, True)
        self.check('Linux', 2, True)

    def test_mac_skips_the_placeholder(self):
        self.check('Darwin', 2, False)
        self.check('Darwin', 0, True)


if __name__ == '__main__':
    unittest.main()
