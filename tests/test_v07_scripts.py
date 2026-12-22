"""V07: the double-click starters. install.command and Orchestrator.command run under sh with fake
programs (python3, open) in a private PATH; install.cmd is checked as text (no cmd.exe on Linux)."""
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from test_v07_support import ROOT  # noqa: I001

SH = shutil.which('sh') or '/bin/sh'
POSIX = os.name != 'nt' and Path(SH).is_file()


def fake(folder, name, body):
    path = folder / name
    path.write_text('#!' + SH + '\n' + body, encoding='utf-8')
    path.chmod(0o755)
    return path


@unittest.skipUnless(POSIX, 'POSIX shell scripts')
class InstallCommand(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.download = self.root / 'download folder'
        self.download.mkdir()
        shutil.copy2(ROOT / 'install.command', self.download / 'install.command')
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        self.log = self.root / 'calls.log'
        fake(self.bin, 'open', f'echo "open $*" >> "{self.log}"\n')

    def python(self, name, ok):
        """A fake Python: the version check answers ``ok``; anything else is recorded."""
        code = 0 if ok else 1
        fake(self.bin, name, f'case "$*" in *version_info*) exit {code} ;; esac\n'
                             f'echo "{name} $*" >> "{self.log}"\nexit 7\n')

    def run_script(self, *args):
        env = {'PATH': str(self.bin), 'ORCH_PYTHON_DIRS': '', 'HOME': str(self.root)}
        done = subprocess.run([SH, str(self.download / 'install.command'), *args], capture_output=True,
                              text=True, env=env, stdin=subprocess.DEVNULL, timeout=30)
        calls = self.log.read_text(encoding='utf-8').splitlines() if self.log.exists() else []
        return done, calls

    def test_starts_install_py_with_the_arguments(self):
        self.python('python3', True)
        done, calls = self.run_script('--target', '/x y')
        self.assertEqual(calls, [f'python3 {self.download}/install.py --target /x y'])
        self.assertEqual(done.returncode, 7, 'the exit code of install.py')
        self.assertIn('Press Enter to close this window.', done.stdout)

    def test_prefers_a_recent_python(self):
        self.python('python3', False)
        self.python('python3.12', True)
        done, calls = self.run_script()
        self.assertEqual(calls, [f'python3.12 {self.download}/install.py'])

    def test_no_python_opens_the_download_page(self):
        done, calls = self.run_script()
        self.assertEqual(done.returncode, 1)
        self.assertIn('Python is not installed. Orchestrator needs Python 3.10 or newer.', done.stdout)
        self.assertEqual(calls, ['open https://www.python.org/downloads/'])

    def test_old_python_is_explained(self):
        self.python('python3', False)
        done, calls = self.run_script()
        self.assertEqual(done.returncode, 1)
        self.assertIn('The Python on this Mac is too old.', done.stdout)
        self.assertEqual(calls, ['open https://www.python.org/downloads/'])

    def test_without_open_the_address_is_printed(self):
        (self.bin / 'open').unlink()
        done, _ = self.run_script()
        self.assertIn('Open this address in your browser: https://www.python.org/downloads/', done.stdout)


@unittest.skipUnless(POSIX, 'POSIX shell scripts')
class WindowLauncher(unittest.TestCase):
    """launchers/Orchestrator.command: the target of the Desktop icon on macOS and Linux."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.engine = self.root / 'Orchestrator'
        (self.engine / 'orchestrator').mkdir(parents=True)
        (self.engine / 'orchestrator' / '__init__.py').write_text('', encoding='utf-8')
        (self.engine / 'launchers').mkdir()
        for name in ('ork', 'Orchestrator.command'):
            shutil.copy2(ROOT / 'launchers' / name, self.engine / 'launchers' / name)
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        for tool in ('sh', 'dirname', 'readlink'):
            found = shutil.which(tool)
            if not found:
                self.skipTest(f'{tool} not available')
            os.symlink(found, self.bin / tool)
        self.log = self.root / 'calls.log'
        fake(self.bin, 'python3', 'case "$*" in *version_info*) exit 0 ;; esac\n'
                                  f'echo "python3 $* | $PYTHONPATH | $(pwd)" >> "{self.log}"\nexit 3\n')

    def test_desktop_link_runs_orch_and_waits(self):
        desktop = self.root / 'Desktop'
        desktop.mkdir()
        link = desktop / 'Orchestrator.command'
        os.symlink(self.engine / 'launchers' / 'Orchestrator.command', link)
        done = subprocess.run([SH, str(link), 'status'], capture_output=True, text=True, timeout=30,
                              env={'PATH': str(self.bin)}, stdin=subprocess.DEVNULL, cwd=str(desktop))
        self.assertEqual(done.returncode, 3)
        self.assertEqual(self.log.read_text().splitlines(),
                         [f'python3 -m orchestrator ork status | {self.engine} | {self.engine}'])
        self.assertIn('Press Enter to close this window.', done.stdout)


class InstallCmd(unittest.TestCase):
    """install.cmd cannot run on Linux: these checks guard what matters on Windows."""

    def setUp(self):
        self.raw = (ROOT / 'install.cmd').read_bytes()
        self.text = self.raw.decode('ascii')
        self.lines = self.text.split('\r\n')

    def test_windows_line_endings(self):
        # cmd.exe can jump to the wrong line in files with only LF endings.
        self.assertEqual(self.raw.count(b'\n'), self.raw.count(b'\r\n'))

    def test_every_jump_has_its_label(self):
        labels = {line[1:].strip().lower() for line in self.lines if line.startswith(':')}
        jumps = {m.lower() for m in re.findall(r'goto\s+(\w+)', self.text, re.I)}
        self.assertTrue(jumps)
        self.assertLessEqual(jumps, labels)

    def test_winget_only_after_a_yes(self):
        ask = next(i for i, line in enumerate(self.lines) if line.startswith('set /p "ANSWER='))
        run = next(i for i, line in enumerate(self.lines) if line.startswith('winget install Python.Python.3.12'))
        self.assertLess(ask, run)
        between = self.lines[ask + 1:run]
        # V25 (V4RC12-X10): the whole answer is compared with delayed expansion, then the choice decides.
        self.assertIn('if /i "!ANSWER!"=="n" set "CHOICE=no"', between)
        self.assertIn('if /i "!ANSWER!"=="no" set "CHOICE=no"', between)
        self.assertIn('if "%CHOICE%"=="no" goto page', between)

    def test_checks_version_opens_page_and_passes_arguments(self):
        self.assertIn('sys.version_info < (3, 10)', self.text)
        self.assertIn('start "" "%URL%"', self.text)
        self.assertIn('set "URL=https://www.python.org/downloads/"', self.text)
        self.assertIn('%PYEXE% "%~dp0install.py" %*', self.text)
        self.assertIn('Add python.exe to PATH', self.text)


if __name__ == '__main__':
    unittest.main()
