"""V11: the managed parent of ``ork start`` with one and with two projects.

The parents, the update journal, the locks and the look at the projects are the real ones; the engines are
fake (they follow the same files as the real engine), the published versions are in memory, the clock is fake.
"""
import contextlib
import datetime
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import helpers  # noqa: F401  (audit guard: no real AI tools, no real home)
from test_v11a_updater import FakeSource
from orchestrator.core import managed
from orchestrator.ui import updates as ui
from supervisor_runtime import parent as parent_module
from supervisor_runtime.local import Lock, read, write
from supervisor_runtime.parent import ProjectParent, live_parent
from supervisor_runtime.updates import pointer_record, read_journal

NOW = 1_800_000_000.0
UTC = datetime.timezone.utc


class Source(FakeSource):
    def stage(self, record):
        staged = super().stage(record)
        (Path(staged['path']) / 'orchestrator' / '__init__.py').write_text(
            "__version__ = '%s'\n" % record['tag'].split('/')[1], encoding='utf-8')
        return staged


class Engine:
    """Follows the files of core/managed.py and of cli.join_parent. Steps last until the test ends them."""

    def __init__(self, world, command, cwd):
        self.world = world
        self.command = command
        self.instance = Path(command[command.index('--instance') + 1])
        self.token = command[command.index('--parent-token') + 1] if '--parent-token' in command else None
        self.asked = None                                  # when it told the parent that it is ready
        self.version = ui.base_version(cwd)
        self.code = None
        self.active = self.draining = False
        self.step = None
        self.lock = Lock(self.instance / 'instance.lock')
        assert self.lock.acquire(), 'two engines for one project'
        world.starts.append((self.instance.name, self.version))

    def poll(self):
        return self.code

    def wait(self):
        return self.code

    def terminate(self):
        self.end(-15)

    def end(self, code, **svc):
        assert self.step is None, 'the engine ended during a step'
        self.save(status='STOPPED', **svc)
        self.lock.release()
        self.code = code

    def save(self, status='RUNNING', **svc):
        saved = read(self.instance / 'state' / 'service.json', {})
        write(self.instance / 'state' / 'service.json', {
            **saved, 'status': status, 'pid': os.getpid(), 'project_name': self.instance.name, **svc})
        write(self.instance / 'state' / 'heartbeat.json', {
            'epoch': self.world.now, 'pid': os.getpid(), 'jobs': [self.step] if self.step else [], 'status': status,
            'managed_nonce': self.token if self.active else None})

    def tick(self):
        if self.code is not None:
            return
        mode = self.world.modes.get(self.version)
        if mode == 'crash':
            return self.end(1)
        if mode == 'crash later' and self.active:
            return self.end(1)
        if self.token is None:
            self.active = True
        elif mode != 'hang':
            self.asked = self.asked or self.world.now
            write(self.instance / 'manager' / 'ready.json',
                  {'nonce': self.token, 'pid': os.getpid(),
                   'version': '9.9.9' if mode == 'wrong version' else self.version})
        told = read(self.instance / 'manager' / 'state.json', {})
        if self.token and told.get('nonce') == self.token:
            if told['phase'] == 'ABORT' and mode != 'hang':
                return self.end(1)
            self.active = self.active or told['phase'] == 'ACTIVE'
            self.draining = told['phase'] == 'DRAIN'
        if self.asked and self.world.now - self.asked >= 60:   # cli.PARENT_WAIT_SECONDS: works by itself
            self.active = True
        inbox = self.instance / 'control' / 'inbox'
        for request in inbox.glob('*.json'):
            request.unlink()
            self.draining = True
            self.save(stop_requested=True)
        if self.draining and not self.step:
            return self.end(0)
        if self.active and not self.draining and not self.step and self.world.work.get(self.instance.name):
            self.step = self.world.work[self.instance.name].pop(0)
            self.world.steps.append((self.instance.name, self.step, self.version))
        self.save()


class World(unittest.TestCase):
    names = ('alpha', 'beta')
    auto = True

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve() / 'Orchestrator'
        (self.base / 'orchestrator').mkdir(parents=True)
        (self.base / 'orchestrator' / '__init__.py').write_text("__version__ = '4.0.0-rc1'\n", encoding='utf-8')
        write(self.base / 'supervisor.json', {**ui.new_settings(self.base), 'auto_update': self.auto})
        self.root = ui.runtime(self.base)
        self.now = NOW
        self.source = Source(self.root)
        self.checks = 0
        real = self.source.tags

        def tags():
            self.checks += 1
            return real()
        self.source.tags = tags
        self.modes, self.work, self.steps, self.starts = {}, {}, [], []
        self.engines, self.parents, self.locks = {}, {}, {}
        quick = patch.object(os, 'fsync', lambda fd: None)     # thousands of fake seconds: quick writes
        quick.start()
        self.addCleanup(quick.stop)
        silent = contextlib.redirect_stdout(io.StringIO())     # the parent writes its lines as it really does
        silent.__enter__()
        self.addCleanup(silent.__exit__, None, None, None)
        for name in self.names:
            self.start(name)

    def instance(self, name):
        return self.base / 'instances' / name

    def spawn(self, command, cwd, env):
        engine = Engine(self, command, cwd)
        self.engines[engine.instance.name] = engine
        self.addCleanup(engine.lock.release)
        return engine

    def make_parent(self, name):
        instance = self.instance(name)
        (instance / 'state').mkdir(parents=True, exist_ok=True)
        write(instance / 'project.json', {'project': {'name': name}})
        projects = ui.Projects(self.base, instance, env={}, settings=self.base / 'no-settings.json',
                               clock=lambda: self.now, pid_alive=lambda pid: pid == os.getpid())
        updater = ui.make_updater(self.base, ui.read_policy(self.base), projects, source=self.source,
                                  clock=lambda: self.now, tz=UTC)
        return ProjectParent(
            instance, self.root, self.base, '4.0.0-rc1', policy=lambda: ui.read_policy(self.base), updater=updater,
            others=projects.others, announce=ui.Announcer(projects, instance, clock=lambda: self.now, tz=UTC),
            denial=lambda path: None, clock=lambda: self.now, monotonic=lambda: self.now, sleep=lambda s: None,
            spawn=self.spawn, threaded=False)

    def start(self, name):
        lock = Lock(self.instance(name) / 'supervisor.lock')
        self.assertTrue(lock.acquire())
        self.addCleanup(lock.release)
        self.locks[name] = lock
        self.parents[name] = self.make_parent(name)
        self.parents[name].begin()

    def turn(self, times=1, seconds=2):
        for _ in range(times):
            self.now += seconds
            for name, p in self.parents.items():
                if p.result is None:
                    p.step()
                    if p.result is not None:
                        self.locks[name].release()
            for engine in list(self.engines.values()):
                engine.tick()

    def until(self, condition, limit=200):
        for _ in range(limit):
            if condition():
                return
            self.turn()
        self.fail('it did not happen: ' + json.dumps({n: p.phase for n, p in self.parents.items()}))

    def versions(self):
        return {n: e.version for n, e in self.engines.items() if e.code is None}

    def log(self, name):
        path = self.instance(name) / 'logs' / 'activity.log'
        return path.read_text(encoding='utf-8') if path.exists() else ''

    def publish(self, version, n):
        """A new version, seen at the next hourly look."""
        self.source.tag(version, n)
        self.now += 3600
        for engine in self.engines.values():
            if engine.code is None:
                engine.save()

    def ask(self, name, text='stop'):
        write(self.instance(name) / 'control' / 'inbox' / (text + '.json'), {'cmd': text})


class TwoProjects(World):
    def test_new_version_only_between_two_steps_of_both(self):
        self.work = {'alpha': ['a1', 'a2'], 'beta': ['b1', 'b2']}
        self.turn(4)
        self.assertEqual(self.steps, [('alpha', 'a1', '4.0.0-rc1'), ('beta', 'b1', '4.0.0-rc1')])
        self.publish('4.0.0', 1)
        self.turn(20)
        self.assertEqual(self.starts, [('alpha', '4.0.0-rc1'), ('beta', '4.0.0-rc1')])
        self.engines['alpha'].step = None                  # alpha has ended its step, beta has not
        self.turn(200)
        self.assertIsNone(pointer_record(self.root), 'changed while beta was in the middle of a step')
        self.assertEqual(self.engines['beta'].step, 'b1')
        self.assertNotIn('4.0.0', self.versions().values())
        self.engines['beta'].step = None
        self.until(lambda: self.versions() == {'alpha': '4.0.0', 'beta': '4.0.0'})
        self.until(lambda: all('Updated to 4.0.0.' in self.log(n) for n in self.names))
        self.assertIn(('alpha', 'a2', '4.0.0'), self.steps)
        self.assertIn(('beta', 'b2', '4.0.0'), self.steps)
        for name in self.names:
            log = self.log(name)
            self.assertEqual(log.count('A new version 4.0.0 is available, it will be installed after the current '
                                       'task.'), 1, log)
            self.assertEqual(log.count('is waiting for the current task'), 1, log)
            self.assertRegex(log, r'(?m)^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d \+00:00  OK        Updated to 4\.0\.0\.$')

    def test_trial_that_crashes_goes_back_for_both_and_is_not_tried_again(self):
        for mode in ('crash', 'crash later', 'hang'):
            with self.subTest(mode=mode):
                n = {'crash': 1, 'crash later': 2, 'hang': 3}[mode]
                version = '4.0.%d' % n
                self.modes[version] = mode
                self.publish(version, n)
                failed = 'The update to %s did not work' % version
                self.until(lambda: (all(failed in self.log(n) for n in self.names)
                                    and self.versions() == dict.fromkeys(self.names, '4.0.0-rc1')
                                    and all(p.phase == 'ACTIVE' for p in self.parents.values())))
                self.assertIsNone(pointer_record(self.root))
                for name in self.names:
                    self.assertRegex(self.log(name), 'ERROR     %s .*Went back to version 4.0.0-rc1' % failed)
                    self.assertNotIn('Updated to', self.log(name))
                before = len(self.starts)
                self.now += 4000
                for engine in self.engines.values():
                    engine.save()
                self.turn(60)
                self.assertEqual(len(self.starts), before, 'tried again')

    def test_a_later_good_version_is_installed_after_a_bad_one(self):
        self.modes['4.0.1'] = 'crash'
        self.publish('4.0.1', 1)
        self.until(lambda: 'Went back' in self.log('beta'))
        self.publish('4.0.2', 2)
        self.until(lambda: 'Updated to 4.0.2.' in self.log('alpha'))
        self.assertEqual(self.versions(), {'alpha': '4.0.2', 'beta': '4.0.2'})

    def test_the_stop_of_the_person_is_obeyed_while_waiting_for_the_other_project(self):
        self.work = {'beta': ['b1']}
        self.turn(3)
        self.publish('4.0.0', 1)
        self.until(lambda: self.parents['alpha'].phase == 'PARKED')
        self.ask('alpha')
        self.until(lambda: self.parents['alpha'].result is not None)
        self.assertEqual(self.parents['alpha'].result, 0)
        self.assertEqual(self.engines['beta'].step, 'b1')
        self.engines['beta'].step = None
        self.until(lambda: 'Updated to 4.0.0.' in self.log('beta'))
        self.assertEqual(self.versions(), {'beta': '4.0.0'})
        self.assertFalse((self.instance('alpha') / 'manager' / 'state.json').exists())

    def test_a_project_that_cannot_be_checked_does_not_keep_the_other_from_working(self):
        """beta is run by an older engine without this parent: its steps are not known."""
        self.locks['beta'].release()
        self.parents.pop('beta')
        engine = self.engines.pop('beta')                  # its engine goes on, its heartbeat gets old
        self.assertIsNone(live_parent(engine.instance))
        self.work = {'alpha': ['a%d' % i for i in range(5)]}
        self.publish('4.0.0', 1)
        for _ in range(60):
            self.turn()
            self.engines['alpha'].step = None
        self.assertEqual(len(self.steps), 5, 'alpha waited for nothing')
        self.assertIsNone(pointer_record(self.root))

    def test_paused_project_is_left_alone(self):
        write(self.instance('beta') / 'state' / 'service.json',
              {**read(self.instance('beta') / 'state' / 'service.json', {}), 'paused': {'by': 'human'}})
        self.turn(2)
        self.publish('4.0.0', 1)
        self.until(lambda: 'Updated to 4.0.0.' in self.log('alpha'))
        self.assertEqual(self.versions(), {'alpha': '4.0.0', 'beta': '4.0.0-rc1'})
        self.assertIsNone(self.parents['beta'].failed)
        svc = read(self.instance('beta') / 'state' / 'service.json')
        svc.pop('paused')
        write(self.instance('beta') / 'state' / 'service.json', svc)
        self.until(lambda: self.versions().get('beta') == '4.0.0')


class OneProject(World):
    names = ('alpha',)

    def test_looks_at_the_start_and_every_hour(self):
        self.turn(5)
        self.assertEqual(self.checks, 1)
        self.turn(170, seconds=20)                         # 3400 seconds
        self.assertEqual(self.checks, 1)
        self.turn(15, seconds=20)
        self.assertEqual(self.checks, 2)

    def test_stable_ignores_preview_until_the_person_chooses_it(self):
        self.publish('4.0.1-rc1', 1)
        self.turn(100)
        self.assertEqual(self.versions(), {'alpha': '4.0.0-rc1'})
        self.assertEqual(self.source.staged, [])
        ui.change_settings(self.base, channel='preview')
        self.until(lambda: 'Updated to 4.0.1-rc1.' in self.log('alpha'), 60)

    def test_no_network_only_a_warning_and_the_work_goes_on(self):
        self.source.error = OSError('no route')
        self.now += 3600
        self.work = {'alpha': ['a%d' % i for i in range(3)]}
        for _ in range(40):
            self.turn()
            self.engines['alpha'].step = None
        self.assertEqual(len(self.steps), 3)
        self.assertEqual(self.starts, [('alpha', '4.0.0-rc1')])
        self.assertEqual(self.log('alpha').count('WARN'), 1, self.log('alpha'))
        self.assertRegex(self.log('alpha'), r'no internet connection.*Will try again at \d\d:\d\d')

    def test_parent_ended_during_the_trial_and_started_again(self):
        self.publish('4.0.0', 1)
        self.until(lambda: read_journal(self.root).get('phase') == 'TRIAL')
        self.engines['alpha'].step = None
        self.engines['alpha'].end(0)
        self.locks['alpha'].release()                      # the computer was turned off
        self.start('alpha')
        self.until(lambda: 'Updated to 4.0.0.' in self.log('alpha'))
        self.assertEqual(self.versions(), {'alpha': '4.0.0'})

    def test_ordinary_crash_is_restarted_and_repeated_crashes_are_not(self):
        self.modes['4.0.0-rc1'] = 'crash later'
        self.until(lambda: self.parents['alpha'].result is not None, 2000)
        self.assertEqual(self.parents['alpha'].result, 1)
        self.assertEqual(len(self.starts), parent_module.MAX_SHORT_FAILURES)
        self.assertIn('consecutive short crashes',
                      read(self.instance('alpha') / 'state' / 'supervisor-hold.json')['reason'])
        self.assertTrue(all('--recover-only' in e.command for e in self.engines.values()))

    def test_stop_ends_the_parent(self):
        self.turn(3)
        self.ask('alpha')
        self.until(lambda: self.parents['alpha'].result is not None, 10)
        self.assertEqual(self.parents['alpha'].result, 0)
        self.assertEqual(sorted(p.name for p in (self.instance('alpha') / 'manager').iterdir()), [])

    def test_the_journal_of_an_rc7_parent_is_kept_aside(self):
        path = self.instance('alpha') / 'manager' / 'state.json'
        self.parents['alpha'].proc.end(0)
        write(path, {'schema': 1, 'phase': 'ACTIVE', 'desired': 'RUN', 'current': {'tag': 'engine/3.0.0-rc7'}})
        self.locks['alpha'].release()
        self.start('alpha')
        self.assertEqual(read(path.with_name('state-rc7.json'))['current'], {'tag': 'engine/3.0.0-rc7'})
        self.until(lambda: self.parents['alpha'].phase == 'ACTIVE')


class UpdatesOff(World):
    names = ('alpha',)
    auto = False

    def test_no_check_at_all_until_turned_on(self):
        self.source.tag('4.0.0', 1)
        self.turn(400, seconds=20)
        self.assertEqual(self.checks, 0)
        self.assertFalse(self.root.joinpath('current.json').exists())
        self.assertEqual(self.starts, [('alpha', '4.0.0-rc1')])
        ui.change_settings(self.base, auto=True)
        self.until(lambda: 'Updated to 4.0.0.' in self.log('alpha'))

    def test_a_version_installed_by_the_person_is_used_by_the_running_project(self):
        self.source.tag('4.0.0', 1)
        self.turn(3)
        projects = ui.Projects(self.base, env={}, settings=self.base / 'none.json', clock=lambda: self.now,
                               pid_alive=lambda pid: pid == os.getpid())
        updater = ui.make_updater(self.base, ui.read_policy(self.base), projects, source=self.source,
                                  clock=lambda: self.now, tz=UTC)
        updater.request_check()
        self.assertEqual([r.kind for r in updater.step()], ['available', 'installing'])
        self.until(lambda: 'Updated to 4.0.0.' in self.log('alpha'))
        self.assertEqual(self.versions(), {'alpha': '4.0.0'})


class EngineSide(unittest.TestCase):
    """cli.join_parent: the engine begins no work before the parent agrees."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.svc = SimpleNamespace(instance=Path(tmp.name), manager_token=None)
        quick = patch.object(os, 'fsync', lambda fd: None)
        quick.start()
        self.addCleanup(quick.stop)
        self.state = self.svc.instance / 'manager' / 'state.json'
        self.now = 0.0

    def join(self, phase=None, nonce='n'):
        from orchestrator import cli

        def sleep(seconds):
            self.now += seconds
            if phase and self.now > 1:
                write(self.state, {'nonce': nonce, 'phase': phase, 'desired': 'RUN'})
        return cli.join_parent(self.svc, 'n', sleep=sleep, monotonic=lambda: self.now)

    def test_waits_for_the_parent(self):
        self.assertTrue(self.join('ACTIVE'))
        self.assertGreater(self.now, 1)
        self.assertEqual(self.svc.manager_token, 'n')
        self.assertEqual(managed.state(self.svc.instance)['phase'], 'ACTIVE')
        self.assertEqual(read(self.svc.instance / 'manager' / 'ready.json')['nonce'], 'n')

    def test_given_up_by_the_parent(self):
        self.assertFalse(self.join('ABORT'))

    def test_parent_ended_or_other_message(self):
        self.assertTrue(self.join())
        self.assertIsNone(self.svc.manager_token)          # works without a parent
        self.now = 0.0
        self.assertTrue(self.join('ABORT', nonce='of another start'))

    def test_a_direct_start_after_a_parent_that_ended_suddenly(self):
        from orchestrator import cli
        write(self.state, {'parent': 'ork', 'phase': 'ACTIVE', 'nonce': 'n'})
        write(self.state.with_name('parent.json'), {'pid': os.getpid(), 'phase': 'ACTIVE'})
        cli.forget_ended_parent(self.svc.instance)
        self.assertTrue(self.state.exists())
        with patch.object(cli, 'pid_alive', lambda pid: False):
            cli.forget_ended_parent(self.svc.instance)
        self.assertFalse(self.state.exists())
        write(self.state, {'phase': 'ACTIVE', 'desired': 'RUN'})       # of an RC7 parent: not ours
        with patch.object(cli, 'pid_alive', lambda pid: False):
            cli.forget_ended_parent(self.svc.instance)
        self.assertTrue(self.state.exists())


if __name__ == '__main__':
    unittest.main()
