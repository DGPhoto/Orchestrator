"""V09: from the installation to a finished task, with the installed copy of the engine.

``install.py`` copies this repository to a temporary folder. Then DRIVER, a separate Python process that starts in that
folder and imports the installed engine, gives the commands of a person: ``new-project`` (local folder), ``task add``,
``start --no-log-window``, ``stop``. The git repositories are real; the assistants are ``fake_agent.py``.

Hermetic: the clock is simulated, and time passes only when a command waits. ``ork start`` receives, instead of a new
process, the engine inside the same process: each wait of a command is one cycle of the engine. DRIVER refuses every
network connection and every program that is not git or this Python.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

from helpers import agent  # noqa: I001  (sets up the test environment first)
from test_v07_support import ROOT, V07Case

import orchestrator

DRIVER = r'''
import io, json, os, subprocess, sys
from datetime import timezone
from pathlib import Path

sys.path.insert(0, os.getcwd())             # the installed engine, as "python -m orchestrator" does
job = json.loads(Path(sys.argv[1]).read_text(encoding='utf-8'))
refused = []


def guard(event, args):
    if event in ('socket.connect', 'socket.getaddrinfo', 'socket.bind', 'webbrowser.open'):
        refused.append(event)
        raise AssertionError('network: ' + event)
    if event == 'subprocess.Popen':
        argv = args[1]
        first = os.fsdecode(args[0] or (argv if isinstance(argv, str) else argv[0])).strip('"')
        if Path(first).stem.lower() != 'git' and Path(first) != Path(sys.executable):
            refused.append(first)
            raise AssertionError('program: ' + first)


sys.addaudithook(guard)
import orchestrator
from orchestrator.core.config import load_config
from orchestrator.core.service import Service
from orchestrator.core.util import FakeClock, is_locked, read_json, write_json
from orchestrator.ui import commands, home, wizard

clock = FakeClock()
engine = Path.cwd()
seen = {'package': orchestrator.__file__, 'version': orchestrator.__version__, 'windows': 0, 'spawned': [], 'steps': {}}


class Engine:
    """What "ork start" launches: the real service, one cycle for each wait of the command."""
    pid = 4242
    service = None
    code = None

    def __call__(self, argv, **options):
        seen['spawned'].append({'argv': list(argv), 'cwd': options['cwd']})
        self.instance = Path(argv[argv.index('--instance') + 1])
        self.service = Service(self.instance, clock=clock, inline=True, echo=False)
        human = load_config(self.instance).resolve_human(None, 'plan_approvers')
        self.service.start(human if '--approve-plan' in argv else None)
        return self

    def poll(self):
        return self.code

    def cycle(self):
        if self.service is None or self.code is not None:
            return
        self.service.tick()
        if self.service.stopping and not self.service.jobs:     # as Service.run_forever
            self.service.shutdown()
            self.code = 0


background = Engine()


def wait(seconds):
    clock.advance(seconds)
    background.cycle()


def run(argv, **options):
    """git is real; the assistants only say that they are there."""
    if Path(argv[0]).stem in ('claude', 'codex'):
        return subprocess.CompletedProcess(argv, 0, 'version 1.0.0\n', '')
    return subprocess.run(argv, **options)


def window(*args, **options):
    seen['windows'] += 1
    return True, ''


def ork(step, *argv, typed=()):
    out = io.StringIO()
    programs = {'git': job['git'], 'claude': 'claude', 'codex': 'codex', 'python3': sys.executable,
                'python': sys.executable, 'py': sys.executable}
    system = commands.System(home_dir=job['home'], which=programs.get, popen=background, run=run, sleep=wait,
                             now=clock.now, stdout=out, stderr=out, stdin=io.StringIO('\n'.join(typed) + '\n'),
                             open_window=window, pid_alive=lambda pid: pid == background.pid and background.code is None
                             and background.service is not None,
                             tz=timezone.utc, engine=engine, open_url=lambda url: False, detect_drive=lambda: [])
    code = commands.main(list(argv), system)
    seen['steps'][step] = {'code': code, 'text': out.getvalue()}
    if code:
        raise SystemExit(step + ':\n' + out.getvalue())
    return system


system = ork('new-project', 'new-project', '--name', 'My app', '--storage', 'local', '--project-dir', job['project'],
             '--autonomy', 'autonomous', '--auto-update', 'off', '--yes')
instance = home.default_instance(system.settings)
seen['instance'] = str(instance)
settings = read_json(instance / 'project.json')
seen['storage'] = settings['storage']
seen['roles'] = settings['roles']
seen['urls'] = [repo['url'] for repo in load_config(instance).data['repositories'].values()]
# The assistants of the project become the simulated ones. The check stays the one of
# the wizard, run with this Python.
settings['agents'] = {name: job['agent'] for name in settings['agents']}
settings['monitoring'] = {'loop_seconds': 0, 'report_every_seconds': 0}
settings['validation']['steps'][0]['command'][0] = sys.executable
write_json(instance / 'project.json', settings)

ork('task', 'task', 'add', typed=job['task'])
ork('start', 'start', '--no-log-window')
seen['running'] = is_locked(instance / 'instance.lock')
for _ in range(25):
    if (read_json(instance / 'state' / 'tasks' / 'T01.json', {}).get('status') == 'DONE'
            and (Path(job['project']) / 'hello.py').exists()):
        break
    wait(1)
seen['task'] = read_json(instance / 'state' / 'tasks' / 'T01.json', {}).get('status')
ork('status', 'status')
ork('stop', 'stop')
seen['running_after'] = is_locked(instance / 'instance.lock')
seen['service'] = read_json(instance / 'state' / 'service.json')
seen['activity'] = (instance / 'logs' / 'activity.log').read_text(encoding='utf-8')
seen['refused'] = refused
Path(job['result']).write_text(json.dumps(seen), encoding='utf-8')
'''

HELLO = "print('hello')\n"
STAMP = re.compile(r'\d{4}-\d\d-\d\d \d\d:\d\d:\d\d [+-]\d\d:\d\d  (OK|INFO|WARN|ERROR|QUESTION) +(\S.*)')
# In this order; other lines may be between them.
EXPECTED = (
    ('INFO', 'Orkestrator started.'),
    ('OK', 'The files in the project folder (1) were saved as the first version.'),
    ('OK', 'The plan was installed.'),
    ('INFO', 'Task T01 \u2014 Work started.'),
    ('OK', 'Task T01 \u2014 All checks passed.'),
    ('OK', 'Task T01 \u2014 The reviewer approved the changes.'),
    ('OK', 'Task T01 finished and merged.'),
    ('OK', 'The project folder now has the latest approved version.'),
    ('INFO', 'A stop was requested.'),
    ('INFO', 'Orkestrator stopped.'),
)


class FromInstallationToAFinishedTask(V07Case):
    platform = sys.platform

    def setUp(self):
        super().setUp()
        self.real_git = shutil.which('git')
        if not self.real_git:
            self.skipTest('git is not installed')
        self.project = self.root / 'MyApp'
        self.project.mkdir()
        (self.project / 'notes.txt').write_text('my notes\n', encoding='utf-8')

    def environment(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith(('ORCH_', 'GIT_', 'PYTHONPATH'))}
        env.update(HOME=str(self.home), USERPROFILE=str(self.home), XDG_CONFIG_HOME=str(self.root / 'config'),
                   APPDATA=str(self.root / 'appdata'), LOCALAPPDATA=str(self.root / 'localappdata'),
                   ORCH_KEY_DIR=str(self.root / 'keys'), FAKE_SCENARIO=str(self.root / 'scenario.json'),
                   GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1', NO_COLOR='1',
                   PYTHONIOENCODING='utf-8', PYTHONDONTWRITEBYTECODE='1')
        return env

    def python(self, *args):
        """This Python, started in the installed folder."""
        done = subprocess.run([sys.executable, '-B', *args], cwd=self.target, env=self.environment(),
                              capture_output=True, encoding='utf-8', errors='replace', timeout=300)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return done.stdout

    def install_this_repository(self):
        code = self.install('--target', str(self.target), '--yes', '--no-path', '--no-shortcuts', '--no-third-party',
                            source=ROOT, python=sys.executable)
        self.assertEqual(code, 0, self.text)

    def work(self):
        (self.root / 'scenario.json').write_text(json.dumps({
            'code': [{'write': {'hello.py': HELLO}, 'status': 'DONE'}], 'review': [{'verdict': 'APPROVED'}]}),
            encoding='utf-8')
        job = {'git': self.real_git, 'home': str(self.home), 'project': str(self.project), 'agent': agent(name='Fake'),
               'task': ['Say hello', 'Write a program that says hello', 'It says hello', '', '', '', 'y'],
               'result': str(self.root / 'result.json')}
        (self.root / 'job.json').write_text(json.dumps(job), encoding='utf-8')
        (self.root / 'driver.py').write_text(DRIVER, encoding='utf-8')
        self.python(str(self.root / 'driver.py'), str(self.root / 'job.json'))
        return json.loads((self.root / 'result.json').read_text(encoding='utf-8'))

    def test_install_project_task_stop(self):
        self.install_this_repository()
        self.assertIn('Orkestrator 4.0.0-rc1 installation', self.text)
        self.assertEqual(self.manifest()['version'], '4.0.0-rc1')
        self.assertIn('Orkestrator 4.0.0-rc1 (Python', self.python('-m', 'orchestrator', 'ork', 'version'))

        seen = self.work()
        # The installed copy worked, not the one of this repository.
        self.assertEqual(Path(seen['package']).resolve(), self.target / 'orchestrator' / '__init__.py')
        self.assertEqual(seen['version'], orchestrator.__version__)
        self.assertEqual(seen['refused'], [])

        # A local project with its history on this computer, outside the project folder.
        instance = Path(seen['instance']).resolve()
        self.assertEqual(instance, self.target / 'instances' / 'my-app')
        self.assertEqual(seen['storage']['mode'], 'local')
        self.assertNotEqual(seen['roles']['author'], seen['roles']['reviewer'])
        for url in seen['urls']:
            self.assertTrue(Path(url).resolve().is_relative_to(instance), url)

        # Started once, in the background, without a window.
        [spawned] = seen['spawned']
        self.assertEqual(spawned['argv'][1:3], ['-m', 'orchestrator'])
        self.assertEqual(spawned['argv'][-2:], ['supervise', '--approve-plan'])
        self.assertEqual(Path(spawned['cwd']).resolve(), self.target)
        self.assertEqual(seen['windows'], 0)
        self.assertTrue(seen['running'])
        self.assertIn('is running in the background', seen['steps']['start']['text'])

        # The task is finished and the project folder has its result as normal files.
        self.assertEqual(seen['task'], 'DONE')
        self.assertEqual((self.project / 'hello.py').read_text(encoding='utf-8'), HELLO)
        self.assertEqual((self.project / 'notes.txt').read_text(encoding='utf-8'), 'my notes\n')
        self.assertFalse((self.project / '.git').exists())
        for mode in ('code', 'review'):
            prompts = (self.root / f'scenario.json.{mode}.prompts').read_text(encoding='utf-8')
            self.assertEqual(prompts.count('\n=====\n'), 1, mode)

        # Stopped in an orderly way.
        self.assertIn('Orkestrator stopped.', seen['steps']['stop']['text'])
        self.assertFalse(seen['running_after'])
        self.assertEqual(seen['service']['status'], 'STOPPED')
        self.assertTrue(seen['service']['stopped_by_operator'])
        self.assert_activity(seen['activity'])

    def assert_activity(self, text):
        lines = []
        for line in text.splitlines():
            found = STAMP.fullmatch(line)
            self.assertIsNotNone(found, line)
            lines.append(found.groups())
        self.assertFalse([x for x in lines if x[0] in ('ERROR', 'QUESTION')], text)
        rest = iter(lines)
        for level, words in EXPECTED:
            self.assertTrue(any((level, words) == (got, said) for got, said in rest), f'{level} {words}\n{text}')


if __name__ == '__main__':
    unittest.main()
