"""V10A: damaged files, rotation, readers holding the files open, concurrent writers, write failures."""
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import patch

import helpers  # noqa: F401  (test home folder and guard against reading the real one)
from helpers import ROOT
from orchestrator.core import history
from orchestrator.core.util import FakeClock


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.instance = Path(tmp.name) / 'inst'
        self.instance.mkdir()
        self.jsonl = self.instance / 'history.jsonl'
        self.clock = FakeClock()
        self.clock.t = 1797861600.0
        history._warned.clear()

    def open(self, options=None, **kw):
        return history.open_session(self.instance, options or {}, self.clock, home='/h', boot=1.0, **kw)

    def rec(self, session, kind='command', **fields):
        return history.record(self.instance, session, kind, clock=self.clock, **fields)


class DamagedFileTests(Base):
    def test_truncated_last_line_is_skipped_reported_and_not_glued_to_the_next(self):
        sid = self.open({'coders': 2})
        self.rec(sid, argv=['pause'])
        with open(self.jsonl, 'ab') as f:              # a write cut short by a crash
            f.write(b'{"v": 1, "ts": "2026-12-21T14:00:00Z", "session": "' + sid.encode() + b'", "kind": "comm')
        result = history.query(self.instance)
        self.assertEqual(len(result.groups[0]['events']), 2)
        self.assertEqual(result.warnings, [{'file': 'history.jsonl', 'line': 3, 'tail': True,
                                            'reason': 'truncated'}])
        self.assertEqual(history.format_query(result)[0],
                         ('WARN', 'The last line of the history was incomplete and was skipped '
                                  '(history.jsonl, line 3).'))
        self.assertEqual(history.last_session(self.instance)['options'], {'coders': 2})
        # The next write starts on a new line: the new entry is readable, the old fragment stays skipped.
        self.assertTrue(history.close_session(self.instance, sid, clock=self.clock))
        entries, warnings = history.read_entries(self.instance)
        self.assertEqual([e['kind'] for e in entries], ['session_open', 'command', 'session_close'])
        self.assertEqual([(w['line'], w['tail']) for w in warnings], [(3, False)])
        self.assertEqual(history.format_warning(warnings[0]),
                         'A damaged line of the history was skipped (history.jsonl, line 3).')
        self.assertEqual(history.last_session(self.instance)['outcome'], 'stopped')

    def test_garbage_in_the_middle_and_invalid_utf8(self):
        sid = self.open()
        with open(self.jsonl, 'ab') as f:
            f.write(b'\xff\xfe not json\n[1, 2]\n"text"\n{"no_kind": true}\n\n')
        self.rec(sid, argv=['status'])
        entries, warnings = history.read_entries(self.instance)
        self.assertEqual([e['kind'] for e in entries], ['session_open', 'command'])
        self.assertEqual([w['line'] for w in warnings], [2, 3, 4, 5])
        self.assertFalse(any(w['tail'] for w in warnings))

    def test_windows_line_endings_and_byte_order_mark(self):
        lines = [{'v': 1, 'ts': '2026-12-21T14:00:00Z', 'session': 'S-20261221-140000-abcd',
                  'kind': 'session_open', 'data': {'options': {'coders': 1}}},
                 {'v': 1, 'ts': '2026-12-21T14:01:00Z', 'session': 'S-20261221-140000-abcd', 'kind': 'answer',
                  'data': {'question': 'Q-1', 'text': 'è'}}]
        self.jsonl.write_bytes(b'\xef\xbb\xbf' + b''.join(json.dumps(x, ensure_ascii=False).encode('utf-8')
                                                          + b'\r\n' for x in lines))
        entries, warnings = history.read_entries(self.instance)
        self.assertEqual(warnings, [])
        self.assertEqual(entries[1]['data']['text'], 'è')
        self.assertEqual(history.last_session(self.instance)['options'], {'coders': 1})

    def test_tolerant_reading_of_other_versions(self):
        rows = [
            {'v': 2, 'ts': '2026-12-21T14:00:00Z', 'session': 'S-1', 'kind': 'session_open',
             'data': {'options': {'coders': 2}, 'new_field': [1]}, 'extra': True},
            {'ts': 'not a time', 'session': 'S-1', 'kind': 'future_kind', 'data': 'not a dict'},
            {'session': 'S-1', 'kind': 'session_close', 'data': {'outcome': 'something_new'}},
            {'ts': '2026-12-21T14:05:00', 'session': None, 'kind': 'command', 'data': {'argv': 'start'}},
        ]
        self.jsonl.write_text(''.join(json.dumps(r) + '\n' for r in rows), encoding='utf-8')
        last = history.last_session(self.instance)
        self.assertEqual((last['id'], last['outcome'], last['options']), ('S-1', 'unexpected', {'coders': 2}))
        lines = history.format_query(history.query(self.instance))
        self.assertTrue(any('unknown time' in text and 'Future kind.' in text for _, text in lines))
        self.assertTrue(any(text.endswith('Command: ork start.') for _, text in lines))

    def test_duplicate_close_keeps_the_first(self):
        sid = self.open()
        history.close_session(self.instance, sid, 'stopped', clock=self.clock)
        with open(self.jsonl, 'a', encoding='utf-8') as f:
            f.write(json.dumps({'v': 1, 'ts': 'x', 'session': sid, 'kind': 'session_close',
                                'data': {'outcome': 'crash'}}) + '\n')
        self.assertEqual(history.last_session(self.instance)['outcome'], 'stopped')


class RotationTests(Base):
    def test_rotation_keeps_sessions_readable(self):
        sid = self.open({'coders': 3}, max_bytes=600)
        for n in range(12):
            self.clock.t += 1
            history.record(self.instance, sid, 'command', argv=['status', str(n)], clock=self.clock, max_bytes=600)
        archive = self.instance / 'logs' / 'archive'
        jsonl_archives = sorted(archive.glob('history-*.jsonl'))
        self.assertGreaterEqual(len(jsonl_archives), 2)
        self.assertEqual(len(sorted(archive.glob('history-*.log'))), len(jsonl_archives))
        self.assertTrue(history.close_session(self.instance, sid, clock=self.clock, max_bytes=600))
        last = history.last_session(self.instance)
        self.assertEqual((last['id'], last['options'], last['outcome']), (sid, {'coders': 3}, 'stopped'))
        self.assertEqual(last['started'], '2026-12-21T14:00:00Z')
        self.assertEqual(len(history.query(self.instance).groups[0]['events']), 14)
        self.assertLessEqual(self.jsonl.stat().st_size, 600 + 300)

    def test_keep_archives_and_limits_from_project_settings(self):
        (self.instance / 'project.json').write_text(json.dumps({'logging': {'max_bytes': 300, 'keep_archives': 2}}),
                                                    encoding='utf-8')
        for n in range(20):
            self.clock.t += 1
            self.rec(None, argv=['status', str(n)])
        archive = self.instance / 'logs' / 'archive'
        self.assertEqual(len(list(archive.glob('history-*.jsonl'))), 2)
        self.assertEqual(len(list(archive.glob('history-*.log'))), 2)

    def test_reader_holding_the_file_open_does_not_stop_writing(self):
        sid = self.open(max_bytes=400)
        real_replace = os.replace
        calls = []

        def busy(src, dst):          # Windows refuses to move a file another program has open
            calls.append(src)
            raise PermissionError(13, 'The process cannot access the file', str(src))
        with patch('orchestrator.core.history.os.replace', busy):
            for n in range(6):
                self.assertIsNotNone(history.record(self.instance, sid, 'command', argv=['status', str(n)],
                                                    clock=self.clock, max_bytes=400))
        self.assertTrue(calls)
        self.assertEqual(len(history.read_entries(self.instance)[0]), 7)
        with patch('orchestrator.core.history.os.replace', real_replace):
            history.record(self.instance, sid, 'command', argv=['status'], clock=self.clock, max_bytes=400)
        self.assertEqual(len(history.read_entries(self.instance)[0]), 8)
        self.assertTrue(list((self.instance / 'logs' / 'archive').glob('history-*.jsonl')))

    def test_open_reader_sees_new_lines(self):
        sid = self.open()
        with open(self.jsonl, 'rb') as reader, open(self.instance / 'history.log', 'rb') as log_reader:
            reader.read()
            log_reader.read()
            self.rec(sid, argv=['status'])
            self.assertEqual(json.loads(reader.read())['kind'], 'command')
            self.assertTrue(log_reader.read().endswith(b'Command: ork status.\n'))


class ConcurrencyAndFailureTests(Base):
    def test_threads_write_whole_lines(self):
        sid = self.open()

        def work(k):
            for n in range(25):
                history.record(self.instance, sid, 'command', argv=['status', f'{k}-{n}', 'x' * 300],
                               clock=FakeClock())
        threads = [threading.Thread(target=work, args=(k,)) for k in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        entries, warnings = history.read_entries(self.instance)
        self.assertEqual(warnings, [])
        self.assertEqual(len(entries), 101)
        self.assertEqual(len((self.instance / 'history.log').read_text(encoding='utf-8').splitlines()), 101)

    def test_processes_write_whole_lines(self):
        script = ('import sys; sys.path.insert(0, sys.argv[1]); from orchestrator.core import history\n'
                  'for n in range(30): history.record(sys.argv[2], None, "command", argv=["status", str(n), "y" * 500],'
                  ' home="/h", clock=lambda: 1797861600.0)\n')
        procs = [subprocess.Popen([sys.executable, '-c', script, str(ROOT), str(self.instance)]) for _ in range(3)]
        for p in procs:
            self.assertEqual(p.wait(timeout=60), 0)
        entries, warnings = history.read_entries(self.instance)
        self.assertEqual((len(entries), warnings), (90, []))

    def test_write_failure_never_raises(self):
        blocked = self.instance / 'file-not-folder'
        blocked.write_text('x')
        err = io.StringIO()
        with redirect_stderr(err):
            sid = history.open_session(blocked, {}, self.clock, boot=1.0)
            self.assertIsNone(history.record(blocked, sid, 'command', argv=['x'], clock=self.clock))
            self.assertFalse(history.close_session(blocked, sid, clock=self.clock))
        self.assertRegex(sid, r'^S-20261221-140000-[0-9a-f]{4}$')
        self.assertIn('Could not write the history', err.getvalue())
        self.assertEqual(err.getvalue().count('Could not write the history'), 1)   # shown once

    def test_readable_log_failure_keeps_the_machine_history(self):
        err = io.StringIO()
        with redirect_stderr(err), patch('orchestrator.core.history.format_entry', side_effect=RuntimeError):
            sid = self.open()
        self.assertEqual(history.last_session(self.instance)['id'], sid)
        self.assertIn('Could not write history.log', err.getvalue())

    def test_concurrent_detection_closes_once(self):
        self.open()
        results = []

        def detect():
            results.append(history.detect_unclean(self.instance, self.clock, engine_running=lambda i: False,
                                                  boot=1.0))
        threads = [threading.Thread(target=detect) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sorted(len(r) for r in results), [0, 0, 0, 1])
        closes = [e for e in history.read_entries(self.instance)[0] if e['kind'] == 'session_close']
        self.assertEqual(len(closes), 1)


if __name__ == '__main__':
    unittest.main()
