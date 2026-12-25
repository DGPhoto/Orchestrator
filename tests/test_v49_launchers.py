"""V49 (D1): ork and orchestrator always run the engine of their own installation.

Small stand-in engines, started for real with the Python of this test, from folders that hold another
Orchestrator or files named like Python modules. The POSIX launchers run under sh, the .cmd ones under
cmd.exe (only on Windows); elsewhere the Python line of the .cmd files is taken out and run alone.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import helpers  # noqa: F401  (audit guard: no real AI tools, no real home)

ROOT = Path(__file__).resolve().parents[1]
WINDOWS = os.name == 'nt'
SH = shutil.which('sh')
MAIN = '''import json, os, sys, runpy
from . import NAME
from .part import PART
print(json.dumps({"engine": NAME, "part": PART, "args": sys.argv[1:], "cwd": os.getcwd(),
                  "json": json.__file__, "name": __name__, "safe": os.environ.get("PYTHONSAFEPATH"),
                  "path": os.environ.get("PYTHONPATH")}))
sys.exit(7)
'''


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.engine = self.make_engine(self.root / 'the installation', 'installed')
        self.env = {k: v for k, v in os.environ.items() if not k.upper().startswith('PYTHON')}
        self.env['PYTHONDONTWRITEBYTECODE'] = '1'

    def make_engine(self, folder, name):
        package = folder / 'orchestrator'
        package.mkdir(parents=True)
        (package / '__init__.py').write_text(f'NAME = {name!r}\n', encoding='utf-8')
        (package / 'part.py').write_text(f'PART = {name!r}\n', encoding='utf-8')
        (package / '__main__.py').write_text(MAIN, encoding='utf-8')
        (folder / 'launchers').mkdir()
        for launcher in ('ork', 'orchestrator', 'ork.cmd', 'orchestrator.cmd', 'Orchestrator.command'):
            shutil.copy2(ROOT / 'launchers' / launcher, folder / 'launchers' / launcher)
        (folder / 'launchers' / 'python-path').write_text(sys.executable + '\n', encoding='utf-8')
        for launcher in ('ork', 'ork.cmd', 'orchestrator.cmd'):
            shutil.copy2(ROOT / 'launchers' / launcher, folder / launcher)
        return folder

    def folders(self):
        """Every folder where the commands are typed: (what it is, folder)."""
        other = self.make_engine(self.root / 'download', 'other')
        single = self.root / 'single'                    # orchestrator.py, not a package
        single.mkdir()
        (single / 'orchestrator.py').write_text('raise SystemExit("wrong engine")\n', encoding='utf-8')
        modules = self.root / 'modules'                  # files of the person, named like Python modules
        modules.mkdir()
        for name in ('json', 'runpy', 'argparse', 'pathlib'):
            (modules / f'{name}.py').write_text('raise SystemExit("wrong module")\n', encoding='utf-8')
        packages = self.root / 'packages'
        (packages / 'json').mkdir(parents=True)
        (packages / 'json' / '__init__.py').write_text('raise SystemExit("wrong module")\n', encoding='utf-8')
        plain = self.root / 'plain folder'
        plain.mkdir()
        return [('another engine', other), ('a single file', single), ('module names', modules),
                ('package names', packages), ('nothing to import', plain), ('the engine', self.engine),
                ('its launchers', self.engine / 'launchers')]

    def check(self, done, folder, args):
        self.assertEqual(done.returncode, 7, done.stdout + done.stderr)
        seen = json.loads(done.stdout)
        self.assertEqual((seen['engine'], seen['part'], seen['name']), ('installed', 'installed', '__main__'))
        self.assertEqual(seen['args'], ['ork', *args])
        self.assertTrue(os.path.samefile(seen['cwd'], folder), seen['cwd'])     # relative paths still work
        self.assertFalse(Path(seen['json']).resolve().is_relative_to(self.root))
        self.assertIsNone(seen['safe'], 'the programs of the projects would inherit it')
        return seen

    def run_in(self, command, folder, **env):
        return subprocess.run(command, cwd=str(folder), env={**self.env, **env}, capture_output=True, text=True,
                              timeout=60, stdin=subprocess.DEVNULL)


@unittest.skipIf(WINDOWS or not SH, 'POSIX shell launchers')
class PosixLaunchers(Base):
    ARGS = ('answer', 'Q-007', 'two words', "it's $HOME \"x\"", '-m')

    def test_the_installed_engine_runs_from_every_folder(self):
        link = self.root / 'link'
        link.symlink_to(self.engine / 'launchers' / 'orchestrator')
        launchers = [self.engine / 'ork', self.engine / 'launchers' / 'ork',
                     self.engine / 'launchers' / 'orchestrator', link]
        for what, folder in self.folders():
            for launcher in launchers:
                with self.subTest(folder=what, launcher=launcher.name):
                    self.check(self.run_in([SH, str(launcher), *self.ARGS], folder), folder, self.ARGS)

    def test_typed_by_name_from_another_engine(self):
        other = self.make_engine(self.root / 'download', 'other')
        path = os.pathsep.join([str(self.engine), str(self.engine / 'launchers'), self.env.get('PATH', '')])
        for name in ('ork', 'orchestrator'):
            with self.subTest(name=name):
                self.check(self.run_in([SH, '-c', name + ' version'], other, PATH=path), other, ('version',))

    def test_a_python_path_of_the_person_is_kept_after_the_engine(self):
        other = self.make_engine(self.root / 'download', 'other')
        done = self.run_in([SH, str(self.engine / 'ork')], other, PYTHONPATH=str(other))
        self.assertEqual(self.check(done, other, ())['path'], f'{self.engine}:{other}')

    def test_the_icon_too(self):
        other = self.make_engine(self.root / 'download', 'other')
        done = self.run_in([SH, str(self.engine / 'launchers' / 'Orchestrator.command'), 'status'], other)
        self.assertEqual(done.returncode, 7, done.stderr)
        self.assertEqual(json.loads(done.stdout.splitlines()[0])['engine'], 'installed')


class WindowsPythonLine(Base):
    """What the .cmd files give to Python, run with the Python of this computer (no cmd.exe needed)."""

    def test_the_installed_engine_runs_from_every_folder(self):
        folders = self.folders()
        for name in ('ork.cmd', 'orchestrator.cmd'):
            text = (ROOT / 'launchers' / name).read_bytes().decode('ascii')
            found = re.findall(r'(?m)^%PYEXE% -c "([^"%!^]*)" -m orchestrator ork %\*\r$', text)
            self.assertEqual(len(found), 1, name)
            for what, folder in folders:
                with self.subTest(name=name, folder=what):
                    # %ENGINE% ends with a separator, and has ".." when the launcher is in launchers/.
                    engine = os.path.join(str(self.engine), 'launchers', '..', '')
                    done = self.run_in([sys.executable, '-c', found[0], '-m', 'orchestrator', 'ork', 'log', 'a b'],
                                       folder, PYTHONPATH=engine)
                    self.check(done, folder, ('log', 'a b'))

    def test_no_empty_entry_in_the_python_path(self):
        for name in ('ork.cmd', 'orchestrator.cmd'):
            lines = (ROOT / 'launchers' / name).read_bytes().decode('ascii').split('\r\n')
            settings = [line for line in lines if 'set "PYTHONPATH=' in line]
            self.assertEqual(settings, ['if defined PYTHONPATH set "PYTHONPATH=%ENGINE%;%PYTHONPATH%"',
                                        'if not defined PYTHONPATH set "PYTHONPATH=%ENGINE%"'])


@unittest.skipUnless(WINDOWS, 'cmd.exe exists only on Windows')
class WindowsLaunchers(Base):
    def test_the_installed_engine_runs_from_every_folder(self):
        for what, folder in self.folders():
            for name in ('ork.cmd', 'launchers\\ork.cmd', 'launchers\\orchestrator.cmd'):
                with self.subTest(folder=what, name=name):
                    line = f'cmd.exe /d /s /c ""{self.engine}\\{name}" log "a b""'
                    self.check(self.run_in(line, folder), folder, ('log', 'a b'))


if __name__ == '__main__':
    unittest.main()
