"""V11: the parent with a console on a full disk, and starts of the engine that an error stops halfway.

The parent never ends because of a line it cannot print, and never waits for an engine that is not there.
Same world as test_v11_parent.py."""
import contextlib
import io
import unittest
from unittest.mock import patch

from test_v11_trouble import NEW, OLD, Trouble  # noqa: I001  (sets up the test environment first)
from orchestrator.core.recovery import recovery_denial
from supervisor_runtime.local import write
from supervisor_runtime.parent import ProjectParent


class FullDisk(io.StringIO):
    """engine-console.log, the output of the parent of ``ork start``, on a full disk."""

    def write(self, text):
        raise OSError(28, 'No space left on device')


class ConsoleOnAFullDisk(Trouble):
    def setUp(self):
        super().setUp()
        console = contextlib.redirect_stdout(FullDisk())
        console.__enter__()
        self.addCleanup(console.__exit__, None, None, None)

    def supervisor_log(self):
        return (self.instance('alpha') / 'logs' / 'supervisor.log').read_text(encoding='utf-8')

    def test_a_line_that_cannot_be_printed_is_still_in_the_log(self):
        self.make_parent('alpha').note('one line')
        self.assertIn('one line', self.supervisor_log())
        closed = io.StringIO()
        closed.close()
        with contextlib.redirect_stdout(closed):
            self.make_parent('alpha').note('another line')
        self.assertIn('another line', self.supervisor_log())

    def test_neither_console_nor_log(self):
        (self.instance('alpha') / 'logs' / 'supervisor.log').mkdir(parents=True)
        self.make_parent('alpha').note('one line')

    def test_messages_and_parent_state_not_written(self):
        self.start('alpha')
        self.turn(3)
        parent = self.parents['alpha']
        with self.parent_cannot_write(lambda name, data: True):
            parent.save()
            self.publish(NEW, 1)
            self.turn(20)
            self.assertEqual((parent.phase, parent.result), ('ACTIVE', None))
            self.assertEqual(self.versions(), {'alpha': OLD})
        self.until(lambda: 'Updated to 4.0.0.' in self.log('alpha'))

    def test_folder_of_the_updates_denied_at_the_start(self):
        with self.locks_denied():
            self.start('alpha')
            self.turn(5)
            self.assertEqual(self.parents['alpha'].phase, 'ACTIVE')
        self.assertEqual(self.starts, [('alpha', OLD)])
        self.assertEqual(self.log('alpha').count('WARN'), 1, self.log('alpha'))

    def test_a_crash_is_still_followed_by_a_restart(self):
        self.start('alpha')
        self.turn(3)
        self.engines['alpha'].end(1)
        self.until(lambda: len(self.starts) == 2 and self.parents['alpha'].phase == 'ACTIVE')


class StoppedHalfway(Trouble):
    @contextlib.contextmanager
    def failing(self, name, times=1):
        """A piece of the parent that raises the first ``times`` times."""
        real, calls = getattr(ProjectParent, name), []

        def piece(parent, *args, **kw):
            calls.append(1)
            if len(calls) <= times:
                raise PermissionError(13, 'in use')
            return real(parent, *args, **kw)
        with patch.object(ProjectParent, name, piece):
            yield calls

    def turns_of_run(self, times):
        """run() goes on after an OSError of a step."""
        for _ in range(times):
            with contextlib.suppress(PermissionError):
                self.turn()

    def working(self):
        return self.parents['alpha'].phase == 'ACTIVE' and bool(self.versions()) and bool(self.steps)

    def end_project(self):
        self.engines['alpha'].step = None
        self.engines['alpha'].end(0, stopped_by_operator=True)
        self.turn()
        self.assertEqual(self.parents['alpha'].result, 0)

    def first_start(self, piece):
        """Tried again as the start of the person: with the approval, and not refused for an old stop."""
        self.work = {'alpha': ['a1']}
        write(self.instance('alpha') / 'state' / 'service.json', {'stopped_by_operator': True})
        real = self.make_parent

        def make(name):
            parent = real(name)
            parent.approve_by, parent.denial = 'human', recovery_denial
            return parent
        with patch.object(self, 'make_parent', make), self.failing(piece):
            self.start('alpha')
            self.assertEqual(self.parents['alpha'].phase, 'BACKOFF')
            self.until(self.working, 60)
        self.assertIn('--approve-plan', self.engines['alpha'].command)
        self.assertNotIn('--recover-only', self.engines['alpha'].command)
        self.assertEqual(self.log('alpha').count('WARN'), 1, self.log('alpha'))
        self.end_project()

    def test_first_start_use_of_the_version(self):
        self.first_start('register')

    def test_first_start_files_of_the_project(self):
        self.first_start('stop_seen')

    def test_first_start_phase_already_changed(self):
        self.first_start('_forget')

    def test_many_times_with_pauses_and_said_once(self):
        self.work = {'alpha': ['a1']}
        with self.failing('register', times=9) as calls:
            self.start('alpha')
            self.turn(3)
            self.assertEqual(len(calls), 1, 'tried without a pause')
            self.until(self.working, 3000)
        self.assertEqual(self.log('alpha').count('could not start working'), 1)

    def after_a_crash(self, piece):
        self.start('alpha')
        self.turn(3)
        self.engines['alpha'].end(1)
        self.work = {'alpha': ['a1']}
        with self.failing(piece):
            self.turns_of_run(60)
        self.assertTrue(self.working(), self.parents['alpha'].phase)
        self.assertIn('--recover-only', self.engines['alpha'].command)

    def test_error_while_looking_at_how_the_engine_ended(self):
        self.after_a_crash('stopped_by_person')

    def test_error_while_starting_after_a_crash(self):
        self.after_a_crash('register')

    def test_leaving_the_wait_for_the_other_project(self):
        self.start('alpha')
        self.start('beta')
        self.work = {'beta': ['b1']}
        self.turn(3)
        self.publish(NEW, 1)
        self.until(lambda: self.parents['alpha'].phase == 'PARKED')
        self.engines['beta'].step = None
        with self.failing('start_engine'):
            self.until(lambda: self.versions() == {'alpha': NEW, 'beta': NEW})
        self.until(lambda: 'Updated to 4.0.0.' in self.log('alpha'))

    def test_a_stop_is_obeyed_while_the_engine_cannot_start(self):
        with self.failing('register', times=10 ** 6):
            self.start('alpha')
            self.turn(2)
            self.ask('alpha')
            self.until(lambda: self.parents['alpha'].result is not None, 5)
        self.assertEqual(self.parents['alpha'].result, 0)
        self.assertTrue((self.instance('alpha') / 'control' / 'inbox' / 'stop.json').exists(), 'request lost')

    def test_an_error_of_the_updates_does_not_hide_a_crash(self):
        self.start('alpha')
        self.turn(3)
        self.engines['alpha'].end(1)
        with self.failing('update', times=10 ** 6):
            self.until(lambda: len(self.starts) == 2, 60)

    def test_an_error_before_the_first_start(self):
        """run(): begin() fails before it starts anything."""
        parent = self.make_parent('alpha')
        self.parents['alpha'] = parent

        def sleep(seconds):
            self.now += 2
            for engine in list(self.engines.values()):
                engine.tick()
                if engine.active:
                    parent.result = 0
        parent.sleep = sleep
        with patch.object(parent.updater, 'request_check', side_effect=PermissionError(13, 'denied')):
            self.assertEqual(parent.run(), 0)
        self.assertEqual(self.starts, [('alpha', OLD)])
        self.assertNotIn('--recover-only', self.engines['alpha'].command)


class StateNotReadable(Trouble):
    """The engine ends with exit 2 while service.json cannot be read."""

    def unreadable(self, error):
        self.start('alpha')
        self.turn(3)
        self.wrong = True

        def denial(instance):
            if self.wrong:
                raise error
        self.parents['alpha'].denial = denial
        self.engines['alpha'].end(2)
        self.turn(100)
        parent = self.parents['alpha']
        self.assertEqual((parent.phase, parent.result, len(self.starts)), ('BACKOFF', None, 1))
        self.assertEqual(self.log('alpha').count('cannot be read now'), 1, self.log('alpha'))
        return parent

    def test_file_in_use_for_a_while(self):
        parent = self.unreadable(PermissionError(13, 'in use'))
        self.wrong = False
        self.until(lambda: parent.phase == 'ACTIVE', 10)

    def test_damaged_file(self):
        parent = self.unreadable(ValueError('damaged'))
        self.wrong = False
        self.until(lambda: parent.phase == 'ACTIVE', 10)

    def test_a_stop_is_obeyed(self):
        parent = self.unreadable(PermissionError(13, 'in use'))
        self.ask('alpha')
        self.until(lambda: parent.result is not None, 5)
        self.assertEqual(parent.result, 0)


if __name__ == '__main__':
    unittest.main()
