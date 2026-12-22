"""V20 (X10, X11): the starters.

* X10: install.cmd runs winget only after an explicit y or yes; a wrong answer asks again; no answer
  (end of input) goes to the download page. cmd.exe does not exist on Linux: the question block is read
  by a tiny interpreter of the few commands it uses, so every answer is followed line by line.
* X11: the installation saves the Python it was started with (launchers/python-path); the launchers use it
  first and otherwise look for the same names as install.command, each with the version check.
  The POSIX launchers run under sh with fake Pythons in a private PATH.
"""
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from test_v07_support import ROOT, V07Case, installer  # noqa: I001

SH = shutil.which('sh')
POSIX = os.name != 'nt' and SH is not None


class InstallCmdQuestion(unittest.TestCase):
    """X10."""

    def setUp(self):
        self.lines = (ROOT / 'install.cmd').read_bytes().decode('ascii').split('\r\n')
        self.labels = {line[1:].strip().lower(): i for i, line in enumerate(self.lines) if line.startswith(':')}

    def follow(self, answers):
        """Run the lines from :offer as cmd.exe would for these answers (None = end of input).
        Returns 'winget' or 'page', and the number of questions asked."""
        answers = list(answers)
        variables, asked, scopes = {}, 0, []
        i = self.labels['offer'] + 1
        for _ in range(1000):
            line = self.lines[i].strip()
            i += 1
            low = line.lower()
            if low.startswith('winget install'):
                return 'winget', asked
            if low.startswith(':page') or low == 'goto page':
                return 'page', asked
            if not line or low.startswith(('rem ', 'echo', ':', 'set "code=')) or 'where winget' in low:
                continue
            m = re.fullmatch(r'set "(\w+)="', line)
            if m:
                variables.pop(m.group(1).upper(), None)
                continue
            m = re.fullmatch(r'set /p "(\w+)=[^"]*"', line)
            if m:
                asked += 1
                answer = answers.pop(0) if answers else None
                if answer:                              # end of input or just Enter: the variable stays undefined
                    variables[m.group(1).upper()] = answer
                continue
            m = re.fullmatch(r'set "(\w+)=%\1:"=%"', line)
            if m:
                variables[m.group(1).upper()] = variables.get(m.group(1).upper(), '').replace('"', '')
                continue
            # V25: whole answer compared with delayed expansion inside setlocal ... endlocal.
            if low == 'setlocal enabledelayedexpansion':
                scopes.append(dict(variables))
                continue
            m = re.fullmatch(r'if /i "!(\w+)!"=="([^"]*)" set "(\w+)=([^"]*)"', line)
            if m:
                self.assertTrue(scopes, 'delayed expansion used outside setlocal: ' + line)
                if variables.get(m.group(1).upper(), '').lower() == m.group(2).lower():
                    variables[m.group(3).upper()] = m.group(4)
                continue
            m = re.fullmatch(r'endlocal & set "(\w+)=%\1%"', line)
            if m:
                value = variables.get(m.group(1).upper(), '')
                variables = scopes.pop()
                if value:
                    variables[m.group(1).upper()] = value
                else:
                    variables.pop(m.group(1).upper(), None)
                continue
            m = re.fullmatch(r'if "%(\w+)%"=="([^"]*)" goto (\w+)', line)
            if m:
                if variables.get(m.group(1).upper(), '') == m.group(2):
                    target = m.group(3).lower()
                    if target == 'page':
                        return 'page', asked
                    i = self.labels[target] + 1
                continue
            m = re.fullmatch(r'if not defined (\w+) goto (\w+)', line, re.I)
            if m:
                if m.group(1).upper() not in variables:
                    i = self.labels[m.group(2).lower()] + 1
                    if m.group(2).lower() == 'page':
                        return 'page', asked
                continue
            m = re.fullmatch(r'if /i "%(\w+)%"=="([^"]*)" goto (\w+)', line)
            if m:
                if variables.get(m.group(1).upper(), '').lower() == m.group(2).lower():
                    target = m.group(3).lower()
                    if target == 'page':
                        return 'page', asked
                    i = self.labels[target] + 1
                continue
            m = re.fullmatch(r'goto (\w+)', line, re.I)
            if m:
                i = self.labels[m.group(1).lower()] + 1
                continue
            self.fail('line not understood by the test: ' + line)
        self.fail('endless loop')

    def test_only_an_explicit_yes_runs_winget(self):
        for answer in ('y', 'Y', 'yes', 'YES'):
            self.assertEqual(self.follow([answer]), ('winget', 1), answer)

    def test_no_and_end_of_input_open_the_page(self):
        for answers in (['n'], ['no'], ['No'], [None], [''], []):
            self.assertEqual(self.follow(answers)[0], 'page', answers)

    def test_any_other_answer_asks_again(self):
        self.assertEqual(self.follow(['yse', 'maybe', 'y y', None]), ('page', 4))
        self.assertEqual(self.follow(['ok', 'y']), ('winget', 2))
        self.assertEqual(self.follow(['nope', 'n']), ('page', 2))

    def test_prompt_shows_no_default(self):
        self.assertIn('set /p "ANSWER=Install Python 3.12 now? [y/n] "', self.lines)


@unittest.skipUnless(POSIX, 'POSIX shell launchers')
class LaunchersUseTheCheckedPython(unittest.TestCase):
    """X11: the review's case is several Pythons, the first one in PATH too old."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.engine = self.root / 'Orchestrator'
        (self.engine / 'orchestrator').mkdir(parents=True)
        (self.engine / 'orchestrator' / '__init__.py').write_text('', encoding='utf-8')
        (self.engine / 'launchers').mkdir()
        for name in ('ork', 'orchestrator', 'Orchestrator.command'):
            shutil.copy2(ROOT / 'launchers' / name, self.engine / 'launchers' / name)
        shutil.copy2(ROOT / 'launchers' / 'ork', self.engine / 'ork')
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        for tool in ('sh', 'dirname', 'readlink'):
            found = shutil.which(tool)
            if not found:
                self.skipTest(f'{tool} not available')
            os.symlink(found, self.bin / tool)
        self.log = self.root / 'calls.log'
        self.framework = self.root / 'Library' / 'Frameworks' / 'bin'      # outside PATH, like python.org's
        self.framework.mkdir(parents=True)

    def python(self, folder, name, ok):
        path = folder / name
        path.write_text('#!' + SH + '\n'
                        f'case "$*" in *version_info*) exit {0 if ok else 1} ;; esac\n'
                        f'echo "{name} $*" >> "{self.log}"\nexit 0\n', encoding='utf-8')
        path.chmod(0o755)
        return path

    def run_launcher(self, launcher, *args):
        if self.log.exists():
            self.log.unlink()
        done = subprocess.run([SH, str(launcher), *args], capture_output=True, text=True, timeout=30,
                              env={'PATH': str(self.bin)}, stdin=subprocess.DEVNULL, cwd=str(self.root))
        calls = self.log.read_text(encoding='utf-8').splitlines() if self.log.exists() else []
        return done, calls

    def save(self, text):
        (self.engine / 'launchers' / 'python-path').write_text(text, encoding='utf-8')

    def test_saved_python_is_used_even_outside_path(self):
        self.python(self.bin, 'python3', ok=False)               # an old python3 first in PATH
        chosen = self.python(self.framework, 'python3.12', ok=True)
        self.save(str(chosen))
        for launcher in (self.engine / 'ork', self.engine / 'launchers' / 'orchestrator'):
            done, calls = self.run_launcher(launcher, 'status')
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual(calls, ['python3.12 -m orchestrator ork status'])

    def test_window_launcher_too(self):
        self.python(self.bin, 'python3', ok=False)
        self.save(str(self.python(self.framework, 'python3.12', ok=True)))
        done, calls = self.run_launcher(self.engine / 'launchers' / 'Orchestrator.command')
        self.assertEqual(calls, ['python3.12 -m orchestrator ork'])

    def test_without_saved_python_an_old_one_is_skipped(self):
        self.python(self.bin, 'python3', ok=False)
        self.python(self.bin, 'python3.11', ok=True)
        done, calls = self.run_launcher(self.engine / 'ork', 'version')
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(calls, ['python3.11 -m orchestrator ork version'])

    def test_saved_python_removed_or_too_old_falls_back(self):
        self.python(self.bin, 'python3', ok=True)
        self.save(str(self.root / 'gone' / 'python3'))
        self.assertEqual(self.run_launcher(self.engine / 'ork', 'status')[1], ['python3 -m orchestrator ork status'])
        self.save(str(self.python(self.framework, 'python3.9', ok=False)))
        self.assertEqual(self.run_launcher(self.engine / 'ork', 'status')[1], ['python3 -m orchestrator ork status'])

    def test_only_old_pythons(self):
        self.python(self.bin, 'python3', ok=False)
        done, calls = self.run_launcher(self.engine / 'ork', 'status')
        self.assertEqual(done.returncode, 1)
        self.assertIn('needs Python 3.10 or newer', done.stderr)
        self.assertEqual(calls, [])


class WindowsLauncherText(unittest.TestCase):
    def test_saved_python_comes_first_and_is_checked(self):
        for name in ('ork.cmd', 'orchestrator.cmd'):
            lines = (ROOT / 'launchers' / name).read_bytes().decode('ascii').split('\r\n')
            saved = next(i for i, line in enumerate(lines) if 'set /p SAVED=<"%ENGINE%launchers\\python-path"' in line)
            check = next(i for i, line in enumerate(lines) if line.startswith('if defined SAVED'))
            py = next(i for i, line in enumerate(lines) if 'set "PYEXE=py -3"' in line)
            self.assertLess(saved, check)
            self.assertLess(check, py)
            self.assertIn('sys.version_info < (3, 10)', lines[check])
            self.assertTrue(lines[py].startswith('if not defined PYEXE'))


class InstallationSavesItsPython(V07Case):
    """X11: install.py writes the Python it runs with; it is part of the inventory."""

    def test_copied_installation(self):
        self.assertEqual(self.install('--yes', '--no-path', '--target', str(self.target),
                                      python='/opt/python 3.12/bin/python3.12'), 0, self.text)
        path = self.target / installer.PYTHON_FILE
        self.assertEqual(path.read_text(encoding='utf-8'), '/opt/python 3.12/bin/python3.12')
        self.assertIn(installer.PYTHON_FILE, self.manifest()['files'])
        self.assertEqual(self.install('--uninstall', '--yes', '--target', str(self.target)), 0, self.text)
        self.assertFalse(self.target.exists())

    def test_installed_in_the_downloaded_folder(self):
        self.assertEqual(self.install('--yes', '--no-path', '--target', str(self.src)), 0, self.text)
        self.assertEqual((self.src / installer.PYTHON_FILE).read_text(encoding='utf-8'), '/usr/bin/python3')
        self.assertEqual(self.install('--uninstall', '--yes', '--target', str(self.src)), 0, self.text)
        self.assertFalse((self.src / installer.PYTHON_FILE).exists())
        self.assertTrue((self.src / 'launchers' / 'ork').is_file())

    def test_only_a_full_path_and_on_windows_only_ascii(self):
        c = self.computer
        self.assertIsNone(installer.python_path_text(c(python='python3')))
        self.assertEqual(installer.python_path_text(c('win32', python='C:\\Python312\\python.exe')),
                         'C:\\Python312\\python.exe')
        self.assertIsNone(installer.python_path_text(c('win32', python='C:\\Données\\python.exe')))
        self.assertIsNone(installer.python_path_text(c('win32', python='/usr/bin/python3')))


if __name__ == '__main__':
    unittest.main()
