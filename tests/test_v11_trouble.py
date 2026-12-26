"""V11: files that cannot be written, and versions installed while no project works.

An error on a file never ends the parent of a project and never keeps the project from working; a version is
confirmed only by a project that worked with it. Same world as test_v11_parent.py: real parents, journal and
locks, fake engines, versions and clock."""
import contextlib
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from test_v11_parent import UTC, World  # noqa: I001  (sets up the test environment first)
from orchestrator import cli
from orchestrator.ui import updates as ui
from supervisor_runtime import parent as parent_module
from supervisor_runtime.local import Lock, read, write
from supervisor_runtime.updates import pointer_record, read_journal

OLD, NEW = '4.0.0-rc1', '4.0.0'


class Trouble(World):
    names = ()

    @contextlib.contextmanager
    def locks_denied(self, *names):
        """The locks in the folder of the updates cannot be opened (all, or those with these names)."""
        real = Lock.acquire

        def acquire(lock):
            if self.root in lock.path.parents and (not names or lock.path.name in names):
                raise PermissionError(13, 'denied', str(lock.path))
            return real(lock)
        with patch.object(Lock, 'acquire', acquire):
            yield

    @contextlib.contextmanager
    def parent_cannot_write(self, wrong):
        """wrong(file name, content) says which files of manager/ the parent cannot write."""
        def writing(path, data):
            if Path(path).parent.name == 'manager' and wrong(Path(path).name, data):
                raise OSError(28, 'No space left on device')
            return write(path, data)
        with patch.object(parent_module, 'write', writing):
            yield

    def no_message(self, phase):
        return self.parent_cannot_write(lambda name, data: name == 'state.json' and data['phase'] == phase)

    def person_updates(self):
        """``ork update`` in another window."""
        projects = ui.Projects(self.base, env={}, settings=self.base / 'none.json', clock=lambda: self.now,
                               pid_alive=lambda pid: pid == os.getpid())
        updater = ui.make_updater(self.base, ui.read_policy(self.base), projects, source=self.source,
                                  clock=lambda: self.now, tz=UTC)
        updater.request_check()
        return [r for _ in range(2) for r in updater.step()]

    def busy_turns(self, times):
        """Turns in which every step ends at once."""
        for _ in range(times):
            self.turn()
            for engine in self.engines.values():
                engine.step = None

    def install(self, version, n):
        self.publish(version, n)
        self.until(lambda: 'Updated to %s.' % version in self.log('alpha'))


class FolderOfTheUpdates(Trouble):
    def test_a_folder_that_cannot_be_used_does_not_keep_the_engine_from_starting(self):
        self.root.write_text('not a folder', encoding='utf-8')
        self.work = {'alpha': ['a1', 'a2']}
        self.start('alpha')
        self.busy_turns(30)
        self.assertEqual(self.steps, [('alpha', 'a1', OLD), ('alpha', 'a2', OLD)])
        self.assertEqual(self.starts, [('alpha', OLD)])
        self.assertEqual(self.log('alpha').count('WARN'), 1, self.log('alpha'))
        self.assertRegex(self.log('alpha'), r'WARN .*Will try again at \d\d:\d\d')

    def test_no_permission_keeps_the_confirmed_version_and_does_not_restart_it(self):
        self.start('alpha')
        self.install(NEW, 1)
        self.engines['alpha'].step = None
        self.engines['alpha'].end(0)
        self.locks['alpha'].release()
        with self.locks_denied():
            self.start('alpha')
            before = len(self.starts)
            self.source.tag('4.0.1', 2)
            self.turn(300, seconds=20)
            self.assertEqual(self.versions(), {'alpha': NEW})
            self.assertEqual(len(self.starts), before)
        self.now += 3600
        self.until(lambda: 'Updated to 4.0.1.' in self.log('alpha'))

    def test_a_version_not_tried_yet_waits_for_the_folder(self):
        self.source.tag(NEW, 1)
        self.person_updates()
        with self.locks_denied('switch.lock'):
            self.start('alpha')
            self.turn(20)
            self.assertEqual(self.versions(), {'alpha': OLD})
        self.now += parent_module.POSTPONE_SECONDS
        self.engines['alpha'].save()
        self.until(lambda: 'Updated to 4.0.0.' in self.log('alpha'))
        self.assertEqual(self.versions(), {'alpha': NEW})

    def test_an_installation_that_becomes_impossible_does_not_keep_the_engine_stopped(self):
        self.start('alpha')
        self.start('beta')
        self.work = {'beta': ['b1']}
        self.turn(3)
        self.publish(NEW, 1)
        self.until(lambda: self.parents['alpha'].phase == 'PARKED')
        with self.locks_denied('update.lock'):
            self.until(lambda: self.parents['alpha'].phase == 'ACTIVE', 20)
            self.turn(20)
            self.assertEqual(self.parents['alpha'].phase, 'ACTIVE')
            self.assertEqual(self.engines['beta'].step, 'b1')
        self.engines['beta'].step = None
        self.now += parent_module.POSTPONE_SECONDS
        for engine in self.engines.values():
            engine.save()
        self.until(lambda: self.versions() == {'alpha': NEW, 'beta': NEW})


class Messages(Trouble):
    def test_active_written_late(self):
        with self.no_message('ACTIVE'):
            self.start('alpha')
            self.turn(5)
            self.assertEqual(self.parents['alpha'].phase, 'STARTING')
        self.until(lambda: self.parents['alpha'].phase == 'ACTIVE', 5)
        self.assertEqual(self.starts, [('alpha', OLD)])

    def test_active_never_written_the_project_works_all_the_same(self):
        self.work = {'alpha': ['a1']}
        with self.no_message('ACTIVE'):
            self.start('alpha')
            self.until(lambda: self.steps, 60)
        self.assertEqual(self.starts, [('alpha', OLD)] * 2)
        self.assertNotIn('--parent-token', self.engines['alpha'].command)
        self.assertEqual(self.log('alpha').count('works without automatic updates'), 1)
        self.engines['alpha'].step = None
        self.engines['alpha'].end(1)                       # still supervised, and linked again
        self.until(lambda: self.parents['alpha'].phase == 'ACTIVE' and self.parents['alpha'].linked)

    def test_drain_written_late(self):
        self.start('alpha')
        self.turn(3)
        with self.no_message('DRAIN'):
            self.publish(NEW, 1)
            self.turn(20)
            self.assertEqual(self.parents['alpha'].phase, 'ACTIVE')
            self.assertEqual(self.versions(), {'alpha': OLD})
        self.until(lambda: 'Updated to 4.0.0.' in self.log('alpha'))

    def wrong_version(self):
        """A new version that says it is another one: the parent gives it up."""
        self.modes[NEW] = 'wrong version'
        self.start('alpha')
        self.publish(NEW, 1)
        self.until(lambda: self.versions() == {'alpha': NEW})
        self.work = {'alpha': ['a1']}

    def gone_back(self):
        return 'Went back to version ' + OLD in self.log('alpha') and self.versions() == {'alpha': OLD}

    def test_abort_written_late(self):
        with self.no_message('ABORT'):
            self.wrong_version()
            self.turn(4)
            self.assertEqual(self.parents['alpha'].phase, 'STARTING')
        self.until(self.gone_back)
        self.until(lambda: self.steps)
        self.assertEqual(self.steps, [('alpha', 'a1', OLD)])

    def test_abort_never_written_the_version_is_ended_before_it_works(self):
        with self.no_message('ABORT'):
            self.wrong_version()
            self.until(self.gone_back, 60)
            self.until(lambda: self.steps)
        self.assertEqual(self.steps, [('alpha', 'a1', OLD)])

    def test_manager_folder_that_cannot_be_written(self):
        self.source.tag(NEW, 1)
        self.person_updates()                              # a version to try: not in these conditions
        self.work = {'alpha': ['a1']}
        with self.parent_cannot_write(lambda name, data: True):
            self.start('alpha')
            self.busy_turns(100)
        self.assertEqual(self.steps, [('alpha', 'a1', OLD)])
        self.assertEqual(self.starts, [('alpha', OLD)])
        self.assertEqual(self.log('alpha').count('WARN'), 1, self.log('alpha'))

    def test_an_unexpected_file_error_does_not_end_the_parent(self):
        parent = self.make_parent('alpha')
        calls = []

        def step():
            calls.append(1)
            if len(calls) < 3:
                raise PermissionError(13, 'denied')
            parent.result = 0
        with patch.object(parent, 'begin'), patch.object(parent, 'step', step):
            self.assertEqual(parent.run(), 0)


class InstalledWhileNobodyWorks(Trouble):
    def setUp(self):
        super().setUp()
        self.source.tag(NEW, 1)

    def test_not_confirmed_until_a_project_works_with_it(self):
        results = self.person_updates()
        self.assertEqual([r.kind for r in results], ['available', 'installing', 'untried'])
        self.now += 90 * 86400                             # however long
        self.assertEqual([r.kind for r in self.person_updates()], ['untried'] * 2)
        self.assertEqual(read_journal(self.root)['phase'], 'TRIAL')
        self.start('alpha')
        self.assertTrue(self.parents['alpha'].trial)
        self.until(lambda: 'Updated to 4.0.0.' in self.log('alpha'))
        self.assertEqual(self.starts, [('alpha', NEW)])

    def test_first_start_that_crashes_goes_back(self):
        """Also with the stop of an earlier day still in service.json."""
        self.modes[NEW] = 'crash'
        self.person_updates()
        write(self.instance('alpha') / 'state' / 'service.json',
              {'started': 1, 'stopped_at': 2, 'stop_requested': True, 'stopped_by_operator': True})

        def crash_before_the_state(engine, code, **svc):
            engine.lock.release()
            engine.code = code
        with patch('test_v11_parent.Engine.end', crash_before_the_state):
            self.start('alpha')
            self.until(lambda: 'ERROR' in self.log('alpha'))
        self.until(lambda: self.parents['alpha'].phase == 'ACTIVE')
        self.assertIn('The update to 4.0.0 did not work', self.log('alpha'))
        self.assertIn('Went back to version ' + OLD, self.log('alpha'))
        self.assertNotIn('Updated to', self.log('alpha'))
        self.assertEqual(self.starts, [('alpha', NEW), ('alpha', OLD)])
        self.assertEqual(read_journal(self.root)['failed'], ['engine/4.0.0'])
        self.assertIsNone(pointer_record(self.root))
        self.assertEqual([r.kind for r in self.person_updates()][:1], ['up_to_date'])

    def test_the_approval_of_the_plan_is_not_lost_with_the_new_version(self):
        self.modes[NEW] = 'crash'
        self.person_updates()
        real = self.make_parent

        def make(name):
            parent = real(name)
            parent.approve_by = 'human'
            return parent
        commands = []
        spawn = self.spawn
        with patch.object(self, 'make_parent', make), \
                patch.object(self, 'spawn', lambda command, cwd, env: commands.append(command) or spawn(command, cwd, env)):
            self.start('alpha')
            self.until(lambda: self.versions() == {'alpha': OLD} and self.parents['alpha'].phase == 'ACTIVE')
        self.assertEqual(['--approve-plan' in c for c in commands], [True, True])
        self.assertIsNone(self.parents['alpha'].approve_by)

    def pause(self, value):
        path = self.instance('alpha') / 'state' / 'service.json'
        write(path, {**read(path, {}), 'paused': value})

    def test_a_paused_project_does_not_confirm_it(self):
        self.source.records.clear()
        self.start('alpha')
        self.turn(3)
        self.pause({'by': 'human'})
        self.source.tag(NEW, 1)
        self.now += 3600
        self.engines['alpha'].save()
        self.turn(100)
        self.assertEqual(self.versions(), {'alpha': OLD})
        self.assertEqual(read_journal(self.root)['phase'], 'TRIAL')
        self.assertNotIn('Updated to', self.log('alpha'))
        self.assertEqual(self.log('alpha').count('will be tried as soon as a project works'), 1)
        self.modes[NEW] = 'crash'
        self.pause(None)
        self.until(lambda: 'Went back to version ' + OLD in self.log('alpha'))

    def test_a_pause_during_the_trial_is_not_work(self):
        self.person_updates()
        self.start('alpha')
        self.until(lambda: self.parents['alpha'].phase == 'ACTIVE')
        self.pause({'by': 'human'})
        self.turn(100)
        self.pause(None)
        self.turn(5)
        self.assertNotIn('Updated to', self.log('alpha'))
        self.until(lambda: 'Updated to 4.0.0.' in self.log('alpha'))


class EngineCannotAnswer(unittest.TestCase):
    """cli.join_parent when manager/ready.json cannot be written."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.svc = SimpleNamespace(instance=Path(tmp.name), manager_token=None)
        self.now, self.wrong = 0.0, True

    def join(self, until):
        real = cli.write_json

        def write_json(path, data):
            if self.now < until:
                raise OSError(28, 'No space left on device')
            real(path, data)
            write(self.svc.instance / 'manager' / 'state.json', {'nonce': 'n', 'phase': 'ACTIVE'})

        def sleep(seconds):
            self.now += seconds
        with patch.object(cli, 'write_json', write_json):
            return cli.join_parent(self.svc, 'n', sleep=sleep, monotonic=lambda: self.now)

    def test_for_a_moment(self):
        self.assertTrue(self.join(until=5))
        self.assertEqual(self.svc.manager_token, 'n')

    def test_never_it_does_not_work_unseen(self):
        self.assertFalse(self.join(until=10_000))


if __name__ == '__main__':
    unittest.main()
