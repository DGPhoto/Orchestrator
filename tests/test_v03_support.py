"""Shared fixtures for the V03 tests: temporary project, fake computer, fake processes."""
import io
import json
import tempfile
import unittest
from datetime import timezone
from pathlib import Path
from unittest.mock import patch

import helpers  # noqa: F401  (audit guard: no real AI tools, no real home)
from orchestrator.ui import commands

ROOT = Path(__file__).resolve().parents[1]


class FakeProc:
    def __init__(self, pid=4242, code=None):
        self.pid = pid
        self.code = code

    def poll(self):
        return self.code


class Clock:
    def __init__(self, start=1_800_000_000.0):
        self.t = start
        self.hooks = []

    def now(self):
        return self.t

    def sleep(self, seconds):
        self.t += seconds
        for hook in list(self.hooks):
            hook()


class V03Case(unittest.TestCase):
    platform = 'linux'

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.home = self.root / 'home'
        self.home.mkdir()
        self.instance = self.root / 'instance'
        self.instance.mkdir()
        example = json.loads((ROOT / 'examples' / 'generic' / 'project.json').read_text(encoding='utf-8'))
        example['governance'] = {}
        (self.instance / 'project.json').write_text(json.dumps(example), encoding='utf-8')
        self.clock = Clock()
        self.popen_calls = []
        self.run_calls = []
        self.window_calls = []
        self.proc = FakeProc()
        self.which_map = {}
        self.out = io.StringIO()
        self.err = io.StringIO()
        self.env = {'XDG_CONFIG_HOME': str(self.root / 'config'), 'APPDATA': str(self.root / 'appdata')}
        key = patch('orchestrator.core.controlauth.control_key', return_value=b'test-key')
        key.start()
        self.addCleanup(key.stop)

    # --- fakes ---
    def fake_popen(self, argv, **kw):
        self.popen_calls.append((list(argv), kw))
        return self.proc

    def fake_run(self, argv, **kw):
        self.run_calls.append((list(argv), kw))
        return type('R', (), {'returncode': 0, 'stdout': '', 'stderr': ''})()

    def open_window(self, instance, **kw):
        self.window_calls.append((instance, kw))
        return True, 'The activity log opened in a new window.'

    def which(self, name):
        return self.which_map.get(name)

    def system(self, **over):
        options = dict(platform=self.platform, env=self.env, home_dir=self.home, which=self.which,
                       popen=self.fake_popen, run=self.fake_run, sleep=self.clock.sleep, now=self.clock.now,
                       python='/usr/bin/python3', version_info=(3, 12, 1), stdout=self.out, stderr=self.err,
                       open_window=self.open_window, pid_alive=lambda pid: False, tz=timezone.utc,
                       engine=self.root / 'engine')
        options.update(over)
        return commands.System(**options)

    def orch(self, *args, **over):
        self.out.seek(0)
        self.out.truncate()
        self.err.seek(0)
        self.err.truncate()
        return commands.main(['--instance', str(self.instance), *args], self.system(**over))

    def orch_default(self, *args, **over):
        """Without --instance: uses the default project from the user settings."""
        self.out.seek(0)
        self.out.truncate()
        self.err.seek(0)
        self.err.truncate()
        return commands.main(list(args), self.system(**over))

    @property
    def text(self):
        return self.out.getvalue() + self.err.getvalue()

    def write_state(self, name, data):
        path = self.instance / 'state' / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data), encoding='utf-8')

    def write_activity(self, *lines):
        path = self.instance / 'logs' / 'activity.log'
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, 'a', encoding='utf-8') as f:
            for line in lines:
                f.write(line + '\n')
