import ast
import io
import os
import struct
import tempfile
import unittest
from contextlib import redirect_stderr
from datetime import timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

from orchestrator.core.eventlog import EventLog, read_events
from orchestrator.core.util import FakeClock
from orchestrator.ui.activity import CATALOG, describe, format_activity
from orchestrator.ui.term import COLORS


class ActivityTests(unittest.TestCase):
    def test_engine_catalog(self):
        events = set()
        for path in (Path(__file__).resolve().parents[1] / 'orchestrator').rglob('*.py'):
            tree = ast.parse(path.read_text(encoding='utf-8'))
            for call in ast.walk(tree):
                if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Attribute):
                    continue
                method = call.func.attr
                if method not in ('debug', 'info', 'warn', 'error', 'critical', 'emit'):
                    continue
                if path.name == 'eventlog.py' and method == 'emit':
                    continue  # forwarding methods
                receiver = call.func.value
                event = next((kw.value for kw in call.keywords if kw.arg == 'event'), None)
                if event is None:
                    if getattr(receiver, 'attr', getattr(receiver, 'id', None)) != 'log':
                        continue
                    component = call.args[int(method == 'emit')]
                    events.add(ast.literal_eval(component).lower())
                else:
                    events.add(ast.literal_eval(event))
        self.assertTrue({'scheduler', 'blocked', 'gate', 'integrated'} <= events)
        self.assertFalse(events - CATALOG.keys(), events - CATALOG.keys())
        for event in events:
            level, phrase = describe({'event': event})
            self.assertIn(level, COLORS)
            self.assertGreater(len(phrase.split()), 1)
            self.assertNotIn('Activity recorded', phrase)
            if level == 'QUESTION':
                self.assertIn('option 4', phrase)

    def test_offsets_and_legacy_utc(self):
        for minutes, expected in [(345, '1970-01-01 05:45:00 +05:45'),
                                  (-210, '1969-12-31 20:30:00 -03:30')]:
            record = {'ts': '1970-01-01 00:00:00', 'event': 'integrated',
                      'task': 'T03', 'data': {'title': 'Login page'}}
            self.assertEqual(format_activity(record, timezone(timedelta(minutes=minutes))),
                             expected + '  OK        Task T03 "Login page" finished and merged.')

    def test_dst_and_retry(self):
        # Minimal TZif v1. At epoch 3600 the clock jumps from +01 to +02.
        header = b'TZif' + bytes(16) + struct.pack('>6i', 0, 0, 0, 1, 2, 8)
        transition = struct.pack('>iB', 3600, 1)
        types = struct.pack('>iBBiBB', 3600, 0, 0, 7200, 1, 4)
        tz = ZoneInfo.from_file(io.BytesIO(header + transition + types + b'STD\0DST\0'))
        clock = FakeClock(3599)
        with tempfile.TemporaryDirectory() as root:
            log = EventLog(root, clock=clock, echo=False, activity_tz=tz)
            log.info('AI', 'internal', event='service_wait', status='WAITING_QUOTA',
                     next_attempt='1970-01-01T01:00:00Z')
            clock.advance(1)
            log.info('AI', 'internal', event='service_available')
            lines = (Path(root) / 'activity.log').read_text(encoding='utf-8').splitlines()
            self.assertEqual(lines, [
                '1970-01-01 01:59:59 +01:00  WARN      The AI subscription limit was reached.'
                ' Next attempt at 1970-01-01 03:00:00 +02:00.',
                '1970-01-01 03:00:00 +02:00  OK        The AI service is available again.'])
            self.assertEqual([r['ts'] for r in read_events(root)],
                             ['1970-01-01T00:59:59Z', '1970-01-01T01:00:00Z'])

    def test_levels_and_actions(self):
        self.assertEqual(describe({'event': 'gate', 'data': {'verdict': 'APPROVED'}}),
                         ('OK', 'The reviewer approved the changes.'))
        self.assertEqual(describe({'event': 'gate', 'data': {'verdict': 'REJECTED'}}),
                         ('WARN', 'The reviewer requested changes.'))
        level, message = describe({'event': 'blocked', 'data': {'question': 'Q-007'}})
        self.assertEqual(level, 'QUESTION')
        self.assertIn('Answer with: orch answer Q-007', message)
        for event, expected in [('validation_ok', 'OK'), ('validation_failed', 'WARN'),
                                ('start', 'INFO'), ('config_reload_rejected', 'ERROR')]:
            self.assertEqual(describe({'event': event})[0], expected)

    @patch.dict(os.environ, {'TEST_SECRET': 'dummy-value'}, clear=True)
    def test_one_plain_redacted_line(self):
        with tempfile.TemporaryDirectory() as root:
            log = EventLog(root, clock=FakeClock(0), activity_tz=timezone.utc, echo=False)
            log.critical('X', 'internal', event='future_event', task='A\n\033[31mdummy-value')
            line = log.activity_path.read_text(encoding='utf-8')
            self.assertEqual(line.splitlines(), [
                '1970-01-01 00:00:00 +00:00  ERROR     Task A *** — Activity recorded (future event).'])

    def test_failure_isolated_and_recovery(self):
        with tempfile.TemporaryDirectory() as root, redirect_stderr(io.StringIO()) as errors:
            log = EventLog(root, clock=FakeClock(0), activity_tz=timezone.utc, echo=False)
            log.activity_path.mkdir()
            with patch('orchestrator.core.eventlog.time.sleep') as sleep:
                for _ in range(2):
                    log.info('X', 'internal', event='start')
                sleep.assert_not_called()
            self.assertEqual(errors.getvalue().count('activity.log'), 1)
            self.assertEqual(log.failures, 0)
            log.activity_path.rmdir()
            log.info('X', 'internal', event='stopped')
            self.assertEqual(len(list(read_events(root))), 3)
            self.assertIn('stopped', log.activity_path.read_text(encoding='utf-8'))
