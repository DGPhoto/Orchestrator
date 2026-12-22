"""V17 / V4RC11-X09: a slow activity.log never holds the audit lock or the caller.

The slow write is a write that blocks on an event the test opens itself: no timing is measured.
"""
import io
import tempfile
import threading
import unittest
from contextlib import redirect_stderr
from datetime import timezone
from pathlib import Path
from unittest.mock import patch

import helpers  # noqa: F401  (audit guard: no real AI tools, no real home)
from orchestrator.core import eventlog
from orchestrator.core.util import FakeClock


class SlowActivity(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.log = eventlog.EventLog(self.root, clock=FakeClock(0), echo=False, activity_tz=timezone.utc)
        self.gate = threading.Event()
        self.blocked = threading.Event()
        self.finished = []
        original = eventlog._write_all

        def slow(path, *args):
            if Path(path) == self.log.activity_path:
                self.blocked.set()
                self.gate.wait(2)  # bounded only so that the old code fails instead of hanging
                self.finished.append(path)
            return original(path, *args)

        mock = patch.object(eventlog, '_write_all', slow)
        mock.start()
        self.addCleanup(mock.stop)
        self.addCleanup(self.log.flush)
        self.addCleanup(self.gate.set)

    def activity(self):
        return self.log.activity_path.read_text(encoding='utf-8').splitlines()

    def test_audit_and_caller_do_not_wait_for_a_stuck_activity_write(self):
        for name in ('start', 'stopped', 'resumed'):
            self.log.info('X', 'internal', event=name)
        # All three calls returned while the first activity write is still blocked.
        self.assertTrue(self.blocked.is_set())
        self.assertEqual(self.finished, [])
        self.assertEqual(len(list(eventlog.read_events(self.root))), 3)
        # The audit lock is free: another writer takes it at once.
        eventlog._locked(self.log.lock_path, lambda: None)
        self.assertFalse(self.log.flush(0))
        self.gate.set()
        self.assertTrue(self.log.flush())
        self.assertEqual([line.split('  ', 2)[2].strip() for line in self.activity()],
                         ['Orchestrator started.', 'Orchestrator stopped.', 'Work resumed.'])

    def test_full_queue_drops_lines_with_one_warning(self):
        errors = io.StringIO()
        with patch.object(eventlog, 'ACTIVITY_QUEUE_LINES', 2), redirect_stderr(errors):
            for _ in range(5):
                self.log.info('X', 'internal', event='start')
            self.assertEqual(self.log.activity_dropped, 3)
            self.gate.set()
            self.assertTrue(self.log.flush())
        self.assertEqual(len(list(eventlog.read_events(self.root))), 5)
        self.assertEqual(len(self.activity()), 2)
        self.assertEqual(errors.getvalue().count('activity.log'), 1)

    def test_failed_activity_write_after_the_wait_still_warns_once(self):
        def failing(path, *args):
            raise OSError('disk')
        errors = io.StringIO()
        with redirect_stderr(errors):
            with patch.object(eventlog, '_write_all', failing):
                # The audit itself fails here too: the activity line is not queued at all.
                self.log.info('X', 'internal', event='start')
            self.log.activity_path.mkdir()
            self.gate.set()
            for _ in range(3):
                self.log.info('X', 'internal', event='start')
            self.assertTrue(self.log.flush())
        self.assertEqual(errors.getvalue().count('Could not write activity.log'), 1)
        self.assertEqual(self.log.failures, 0)


class Healthy(unittest.TestCase):
    def test_lines_in_order_and_drained_at_stop(self):
        with tempfile.TemporaryDirectory() as root:
            log = eventlog.EventLog(root, clock=FakeClock(0), echo=False, activity_tz=timezone.utc)
            for i in range(50):
                log.info('X', 'internal', event='start')
            self.assertTrue(log.flush())
            self.assertEqual(len(log.activity_path.read_text(encoding='utf-8').splitlines()), 50)
            self.assertIsNone(log._activity_writer)


if __name__ == '__main__':
    unittest.main()
