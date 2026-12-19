import json
import tempfile
import unittest
from pathlib import Path

from orchestrator.core.eventlog import EventLog, format_event, read_events
from orchestrator.core.reports import dashboard_html, progress_md
from orchestrator.core.util import FakeClock, read_json


class TimestampTests(unittest.TestCase):
    def test_log_and_replay(self):
        with tempfile.TemporaryDirectory() as directory:
            log = EventLog(directory, clock=FakeClock(0), echo=False)
            old = {'ts': '1970-01-01 00:00:00', 'message': 'old'}
            log.json_path.write_text(json.dumps(old) + '\n', encoding='utf-8')
            log.info('TEST', 'new')
            line = log.text_path.read_text(encoding='utf-8').strip()
            self.assertTrue(line.startswith('1970-01-01T00:00:00Z INFO'))
            first, second = read_events(directory)
            self.assertTrue(format_event(first).startswith('1970-01-01T00:00:00Z '))
            self.assertEqual(format_event(second), line)
            self.assertTrue(format_event({'ts': '1970-01-01T01:00:00+01:00'}).startswith(
                '1970-01-01T00:00:00Z '))

    def test_reports_from_persisted_state(self):
        plan = {'tasks': [{'id': 'A', 'title': 'A', 'integration_branch': 'main'}]}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'A.json'
            for ts in ('2025-01-01T00:00:00', '2025-01-01T00:00:00Z',
                       '2025-01-01T01:00:00+01:00'):
                with self.subTest(ts=ts):
                    path.write_text(json.dumps({'status': 'DONE', 'done_at': ts}), encoding='utf-8')
                    args = ({}, plan, {'A': read_json(path)}, {'A': ('DONE', '')}, [], {})
                    progress = progress_md(*args, 0)
                    status = dashboard_html(*args, [{'ts': ts}], 0, {})
                    for report in (progress, status):
                        self.assertIn('1970-01-01T00:00:00Z', report)
                        self.assertIn('2025-01-01T00:00:00Z', report)
