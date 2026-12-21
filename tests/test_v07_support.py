"""Shared fixtures for the V07 tests: a small downloaded release, a fake computer, a command recorder."""
import importlib.util
import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

import helpers  # noqa: F401  (audit guard: no real AI tools, no real home)
from orchestrator.ui import home

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location('orchestrator_install', ROOT / 'install.py')
installer = importlib.util.module_from_spec(_spec)
_bytecode, sys.dont_write_bytecode = sys.dont_write_bytecode, True     # no __pycache__ in the repository
try:
    _spec.loader.exec_module(installer)
finally:
    sys.dont_write_bytecode = _bytecode

NOW = 1_800_000_000.0


class FakeExecutor:
    """Records the commands that would run. Nothing is ever started."""

    def __init__(self):
        self.calls = []
        self.runs = []
        self.envs = []
        self.result = lambda argv: 0
        self.captured = lambda argv: (0, '')

    def run(self, argv, env=None, cwd=None):
        self.calls.append(list(argv))
        self.runs.append((list(argv), cwd))
        self.envs.append(env)
        return self.result(list(argv))

    def capture(self, argv):
        self.calls.append(list(argv))
        return self.captured(list(argv))

    def joined(self):
        return ['\n'.join(str(a) for a in argv) for argv in self.calls]

    def ran(self, text):
        return [argv for argv in self.calls if any(text in str(a) for a in argv)]


class V07Case(unittest.TestCase):
    platform = 'linux'

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.home = self.root / 'home'
        self.home.mkdir()
        self.src = self.make_release(self.root / 'download', '4.0.0-test')
        self.target = self.root / 'Orchestrator'
        self.env = {'XDG_CONFIG_HOME': str(self.root / 'config'), 'APPDATA': str(self.root / 'appdata'),
                    'PATH': '/usr/bin', 'SystemDrive': 'D:'}
        self.ex = FakeExecutor()
        self.which_map = {'git': '/usr/bin/git', 'claude': '/usr/bin/claude'}
        self.answers = []
        self.prompts = []
        self.out = io.StringIO()
        self.alive = set()

    # --- fakes ---
    def make_release(self, folder, version):
        (folder / 'orchestrator' / 'core').mkdir(parents=True)
        (folder / 'orchestrator' / '__init__.py').write_text(f"__version__ = '{version}'\n", encoding='utf-8')
        (folder / 'orchestrator' / 'core' / 'engine.py').write_text(f'# engine {version}\n', encoding='utf-8')
        (folder / 'orchestrator' / '__pycache__').mkdir()
        (folder / 'orchestrator' / '__pycache__' / 'engine.cpython-312.pyc').write_bytes(b'x')
        (folder / 'launchers').mkdir()
        for name in ('orch', 'orch.cmd', 'Orchestrator.command'):
            shutil.copy2(ROOT / 'launchers' / name, folder / 'launchers' / name)
        (folder / 'schemas').mkdir()
        (folder / 'schemas' / 'project.schema.json').write_text('{}', encoding='utf-8')
        (folder / 'README.md').write_text(f'Orchestrator {version}\n', encoding='utf-8')
        for name in ('install.py', 'install.cmd', 'install.command'):
            shutil.copy2(ROOT / name, folder / name)
        (folder / 'tests').mkdir()
        (folder / 'tests' / 'test_dev.py').write_text('# development only\n', encoding='utf-8')
        return folder

    def which(self, name):
        return self.which_map.get(name)

    def ask(self, prompt):
        self.prompts.append(prompt)
        if not self.answers:
            raise EOFError
        return self.answers.pop(0)

    def computer(self, platform=None, **over):
        options = dict(platform=platform or self.platform, env=self.env, home=self.home, which=self.which,
                       executor=self.ex, ask=self.ask, out=self.out, version_info=(3, 12, 1),
                       python='/usr/bin/python3', source=self.src, now=lambda: NOW,
                       pid_alive=lambda pid: pid in self.alive)
        options.update(over)
        return installer.Computer(**options)

    def install(self, *args, platform=None, **over):
        self.out.seek(0)
        self.out.truncate()
        return installer.main(list(args), self.computer(platform, **over))

    @property
    def text(self):
        return self.out.getvalue()

    def settings_file(self, platform=None):
        return home.settings_path(platform or self.platform, self.env, self.home)

    def settings(self, platform=None):
        return home.load_settings(self.settings_file(platform))

    def manifest(self, target=None):
        return json.loads(((target or self.target) / installer.MANIFEST).read_text(encoding='utf-8'))

    def make_project(self, folder):
        folder.mkdir(parents=True)
        (folder / 'project.json').write_text('{"name": "demo"}', encoding='utf-8')
        (folder / 'state').mkdir()
        (folder / 'state' / 'notes.json').write_text('{"keep": true}', encoding='utf-8')
        return folder
