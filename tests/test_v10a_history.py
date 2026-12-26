"""V10A: sessions, user actions, --resume data, queries and readable text of the history."""
import io
import json
import re
import tempfile
import unittest
from datetime import date, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import helpers  # noqa: F401  (test home folder and guard against reading the real one)
from orchestrator.core import history
from orchestrator.core.util import FakeClock
from orchestrator.ui.commands import LEVEL_NAMES, _level

PLUS1 = timezone(timedelta(hours=1))
MINUS5 = timezone(timedelta(hours=-5))
T0 = 1797861600.0           # 2026-12-21 14:00:00 UTC


def NOT_RUNNING(instance):
    return False


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.instance = Path(tmp.name) / 'inst'
        self.instance.mkdir()
        self.home = Path(tmp.name) / 'home'
        self.clock = FakeClock()
        self.clock.t = T0

    def open(self, options=None, boot=1000.0, **kw):
        return history.open_session(self.instance, options or {}, self.clock, tz=PLUS1, home=self.home,
                                    boot=boot, **kw)

    def rec(self, session, kind, **fields):
        return history.record(self.instance, session, kind, clock=self.clock, tz=PLUS1, home=self.home,
                              **fields)

    def lines(self, name='history.jsonl'):
        return (self.instance / name).read_text(encoding='utf-8').splitlines()


class WritingTests(Base):
    def test_session_and_actions_are_written_to_both_files(self):
        sid = self.open({'autonomy': 'balanced', 'coders': 2, 'log_window': False},
                        command=['start', '--autonomy', 'balanced', '--coders', '2'])
        self.assertRegex(sid, r'^S-20261221-140000-[0-9a-f]{4}$')
        self.clock.t += 61
        self.rec(sid, 'command', argv=['answer', 'Q-007', 'yes please'])
        self.rec(sid, 'settings', changes={'autonomy': ['balanced', 'supervised']})
        self.rec(sid, 'task_added', task='T05', title='Login page')
        self.rec(sid, 'answer', question='Q-007', text='yes please')
        self.rec(sid, 'approval', task='T03', stage='start')
        self.rec(sid, 'approval', task='T04', stage='integrate', approved=False)
        self.assertTrue(history.close_session(self.instance, sid, 'stopped',
                                              {'finished': 3, 'blocked': ['T04'], 'questions': 1},
                                              clock=self.clock, tz=PLUS1))
        entries = [json.loads(line) for line in self.lines()]
        self.assertEqual([e['kind'] for e in entries],
                         ['session_open', 'command', 'settings', 'task_added', 'answer', 'approval', 'approval',
                          'session_close'])
        self.assertTrue(all(e['v'] == 1 and e['session'] == sid for e in entries))
        self.assertEqual(entries[0]['ts'], '2026-12-21T14:00:00Z')        # files stay in UTC
        self.assertEqual(entries[0]['data']['options'], {'autonomy': 'balanced', 'coders': 2, 'log_window': False})
        log = self.lines('history.log')
        self.assertEqual(len(log), len(entries))
        self.assertEqual(log[0], '2026-12-21 15:00:00 +01:00  INFO      Session ' + sid + ' started, options: '
                         'autonomy balanced, coders 2, log window no. Command: ork start --autonomy balanced '
                         '--coders 2.')
        self.assertIn('INFO      Command: ork answer Q-007 "yes please".', log[1])
        self.assertIn('Settings changed: autonomy from balanced to supervised.', log[2])
        self.assertIn('OK        Task added: T05 "Login page".', log[3])
        self.assertIn('OK        Answer given to Q-007: "yes please".', log[4])
        self.assertIn('OK        Approved: T03 (start).', log[5])
        self.assertIn('WARN      Not approved: T04 (integrate).', log[6])
        self.assertIn(f'OK        Session {sid} ended normally. Summary: 3 tasks finished, 1 task blocked (T04), '
                      '1 question open.', log[7])
        for line in log:        # same layout and levels as activity.log, so `ork log` colours apply
            self.assertIn(_level(line), LEVEL_NAMES)
            self.assertNotIn('\x1b', line)

    def test_local_time_follows_the_injected_time_zone(self):
        history.open_session(self.instance, {}, self.clock, tz=MINUS5, boot=1.0)
        self.assertTrue(self.lines('history.log')[0].startswith('2026-12-21 09:00:00 -05:00  INFO'))
        entry = history.read_entries(self.instance)[0][0]
        self.assertTrue(history.format_entry(entry, PLUS1)[1].startswith('2026-12-21 15:00:00 +01:00'))

    def test_unknown_kind_and_actions_outside_a_session(self):
        self.rec(None, 'plan_imported', file_count=4, ok=True)
        entry = json.loads(self.lines()[0])
        self.assertIsNone(entry['session'])
        self.assertIn('INFO      Plan imported: file count 4, ok yes.', self.lines('history.log')[0])
        self.assertIsNone(history.last_session(self.instance))

    def test_invalid_calls(self):
        sid = self.open()
        with self.assertRaises(ValueError):
            history.close_session(self.instance, sid, 'exploded', clock=self.clock)
        with self.assertRaises(ValueError):
            self.rec(sid, 'session_close')
        with self.assertRaises(ValueError):
            self.rec(sid, '')

    def test_close_only_once(self):
        sid = self.open()
        self.assertTrue(history.close_session(self.instance, sid, clock=self.clock))
        self.assertFalse(history.close_session(self.instance, sid, 'crash', clock=self.clock))
        self.assertFalse(history.close_session(self.instance, 'S-unknown', clock=self.clock))
        self.assertEqual(sum('session_close' in line for line in self.lines()), 1)
        self.assertEqual(history.last_session(self.instance)['outcome'], 'stopped')

    def test_session_ids_are_unique(self):
        ids = {self.open() for _ in range(20)}            # same clock second
        self.assertEqual(len(ids), 20)


class ResumeTests(Base):
    def test_no_session(self):
        self.assertIsNone(history.last_session(self.instance))
        self.assertEqual(history.detect_unclean(self.instance, self.clock, engine_running=NOT_RUNNING), [])

    def test_last_session_after_normal_stop_has_options(self):
        first = self.open({'autonomy': 'autonomous'})
        history.close_session(self.instance, first, clock=self.clock)
        self.clock.t += 3600
        sid = self.open({'autonomy': 'supervised', 'coders': 3, 'log_window': True,
                         'folder': str(self.home / 'Projects' / 'library')})
        self.rec(sid, 'task_added', task='T01', title='First')
        self.clock.t += 600
        history.close_session(self.instance, sid, 'stopped', {'finished': ['T01'], 'questions': 0},
                              clock=self.clock)
        last = history.last_session(self.instance)
        self.assertEqual(last['id'], sid)
        self.assertFalse(last['open'])
        self.assertEqual(last['outcome'], 'stopped')
        self.assertEqual(last['options']['coders'], 3)
        self.assertEqual(last['options']['autonomy'], 'supervised')
        self.assertIs(last['options']['log_window'], True)
        folder = last['options']['folder']
        self.assertEqual(folder.replace('\\', '/'), '~/Projects/library')
        self.assertEqual(last['started'], '2026-12-21T15:00:00Z')
        self.assertEqual(last['ended'], '2026-12-21T15:10:00Z')
        self.assertEqual(last['summary'], {'finished': ['T01'], 'questions': 0})

    def test_crash_is_detected_once(self):
        sid = self.open({'coders': 2}, boot=1000.0)
        self.clock.t += 120
        self.rec(sid, 'command', argv=['pause'])
        self.clock.t += 3600
        found = history.detect_unclean(self.instance, self.clock, engine_running=NOT_RUNNING, boot=1030.0,
                                       tz=PLUS1)
        self.assertEqual([(s['id'], s['outcome']) for s in found], [(sid, 'crash')])
        self.assertEqual(found[0]['ended'], '2026-12-21T14:02:00Z')     # last thing known about it
        self.assertEqual(found[0]['options'], {'coders': 2})
        last = history.last_session(self.instance)
        self.assertEqual((last['outcome'], last['detected'], last['open']), ('crash', True, False))
        self.assertEqual(last['ended'], '2026-12-21T14:02:00Z')
        self.assertIn('ERROR     Session ' + sid + ' ended unexpectedly (the program stopped without closing '
                      'the session). Found when Orkestrator started again. Last activity at 2026-12-21 '
                      '15:02:00 +01:00.', self.lines('history.log')[-1])
        self.assertEqual(history.detect_unclean(self.instance, self.clock, engine_running=NOT_RUNNING,
                                                boot=1030.0), [])

    def test_computer_turned_off(self):
        sid = self.open(boot=1000.0)
        found = history.detect_unclean(self.instance, self.clock, engine_running=NOT_RUNNING, boot=T0 + 50)
        self.assertEqual([(s['id'], s['outcome']) for s in found], [(sid, 'power_off')])
        self.assertIn('WARN      Session ' + sid + ' ended unexpectedly: the computer was turned off or restarted.',
                      self.lines('history.log')[-1])

    def test_cause_unknown_without_boot_time(self):
        self.open(boot=lambda: None)
        found = history.detect_unclean(self.instance, self.clock, engine_running=NOT_RUNNING, boot=lambda: None)
        self.assertEqual(found[0]['outcome'], 'unexpected')

    def test_running_engine_keeps_its_session_open(self):
        old = self.open()
        self.clock.t += 10
        current = self.open()
        found = history.detect_unclean(self.instance, self.clock, engine_running=lambda i: True, boot=1000.0)
        self.assertEqual([s['id'] for s in found], [old])
        last = history.last_session(self.instance)
        self.assertEqual((last['id'], last['open']), (current, True))

    def test_default_engine_check_uses_the_engine_lock(self):
        from orchestrator.core.util import ProcessLock
        sid = self.open()
        lock = ProcessLock(self.instance / 'instance.lock')
        self.assertTrue(lock.try_acquire())
        try:
            self.assertEqual(history.detect_unclean(self.instance, self.clock, boot=1000.0), [])
        finally:
            lock.release()
        self.assertEqual([s['id'] for s in history.detect_unclean(self.instance, self.clock, boot=1000.0)], [sid])
        self.assertFalse((self.instance / 'supervisor.lock').exists())   # checking creates no lock file

    def test_detect_without_marking_writes_nothing(self):
        self.open()
        before = self.lines()
        found = history.detect_unclean(self.instance, self.clock, engine_running=NOT_RUNNING, boot=1000.0,
                                       mark=False)
        self.assertEqual(len(found), 1)
        self.assertEqual(self.lines(), before)


class QueryTests(Base):
    def make(self):
        self.s1 = self.open({'coders': 1})
        self.rec(self.s1, 'task_added', task='T01', title='Login page')
        history.close_session(self.instance, self.s1, clock=self.clock)
        self.clock.t += 9.5 * 3600                     # 23:30 UTC = 00:30 the next day at +01:00
        self.rec(None, 'command', argv=['settings', '--coders', '2'])
        self.s2 = self.open({'coders': 2})
        self.rec(self.s2, 'answer', question='Q-002', text='Use the BLUE theme')
        self.clock.t += 86400
        self.s3 = self.open({'coders': 2})

    def ids(self, result):
        return [g['id'] for g in result.groups]

    def test_all_and_session(self):
        self.make()
        result = history.query(self.instance, tz=PLUS1)
        self.assertEqual(self.ids(result), [self.s1, None, self.s2, self.s3])
        self.assertEqual([g['id'] for g in result.sessions], [self.s1, self.s2, self.s3])
        one = history.query(self.instance, session=self.s2.lower(), tz=PLUS1)
        self.assertEqual(self.ids(one), [self.s2])
        self.assertEqual([e['kind'] for e in one.groups[0]['events']], ['session_open', 'answer'])
        self.assertEqual(history.query(self.instance, session='S-none').groups, [])

    def test_last(self):
        self.make()
        self.assertEqual(self.ids(history.query(self.instance, last=1)), [self.s3])
        self.assertEqual(self.ids(history.query(self.instance, last=2)), [self.s2, self.s3])
        self.assertEqual(self.ids(history.query(self.instance, last=3)), [self.s1, None, self.s2, self.s3])
        self.assertEqual(self.ids(history.query(self.instance, last=0)), [])
        with self.assertRaises(ValueError):
            history.query(self.instance, last=-1)

    def test_since_uses_the_local_day(self):
        self.make()
        self.assertEqual(self.ids(history.query(self.instance, since='2026-12-22', tz=PLUS1)),
                         [None, self.s2, self.s3])
        # The same moment is still 21 December at -05:00.
        self.assertEqual(self.ids(history.query(self.instance, since=date(2026, 12, 22), tz=MINUS5)), [self.s3])
        with self.assertRaisesRegex(ValueError, 'Use a date like 2026-12-21'):
            history.query(self.instance, since='22/12/2026')

    def test_grep(self):
        self.make()
        result = history.query(self.instance, grep='blue THEME', tz=PLUS1)
        self.assertEqual(self.ids(result), [self.s2])
        self.assertEqual([e['kind'] for e in result.groups[0]['events']], ['answer'])
        self.assertEqual(self.ids(history.query(self.instance, grep='login', since='2026-12-22', tz=PLUS1)), [])
        self.assertEqual(self.ids(history.query(self.instance, grep='T01')), [self.s1])

    def test_readable_output(self):
        self.make()
        lines = history.format_query(history.query(self.instance, last=1, tz=PLUS1), tz=PLUS1)
        self.assertEqual(lines[0], ('INFO', f'Session {self.s3} — started 2026-12-23 00:30:00 +01:00, still open'))
        self.assertTrue(lines[1][1].startswith('2026-12-23 00:30:00 +01:00  INFO      Session'))
        closed = history.format_query(history.query(self.instance, session=self.s1, tz=PLUS1), tz=PLUS1)
        self.assertEqual(closed[0], ('OK', f'Session {self.s1} — started 2026-12-21 15:00:00 +01:00, ended '
                                           'normally at 2026-12-21 15:00:00 +01:00'))
        self.assertEqual(history.format_query(history.query(self.instance, grep='nothing-like-this')),
                         [('INFO', 'No history found.')])

    def test_render_colours_only_on_a_colour_terminal(self):
        sid = self.open()
        history.close_session(self.instance, sid, 'crash', clock=self.clock)
        result = history.query(self.instance, tz=PLUS1)

        class Tty(io.StringIO):
            def isatty(self):
                return True
        with patch.dict('os.environ', {}, clear=False) as env:
            env.pop('NO_COLOR', None)
            with patch('orchestrator.ui.term.sys.platform', 'linux'):
                coloured = history.render(result, tz=PLUS1, stream=Tty())
            plain = history.render(result, tz=PLUS1, stream=io.StringIO())
        self.assertIn('\x1b[31m', coloured)        # ERROR in red, as in activity.log
        self.assertNotIn('\x1b', plain)
        self.assertEqual(re.sub(r'\x1b\[[0-9;]*m', '', coloured), plain)
        with patch.dict('os.environ', {'NO_COLOR': '1'}):
            self.assertNotIn('\x1b', history.render(result, tz=PLUS1, stream=Tty()))


if __name__ == '__main__':
    unittest.main()
