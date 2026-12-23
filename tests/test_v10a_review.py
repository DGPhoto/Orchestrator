"""V10A, review fixes: partial rotation, detection that never raises, secrets in common forms, odd entries."""
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import patch

import helpers  # noqa: F401  (test home folder and guard against reading the real one)
from orchestrator.core import history
from orchestrator.core.util import FakeClock, ProcessLock

VALUE = 'Zx9-plain/value+7'
AT = '@'  # built at run time: the identifier scan of V22 must not read the sample addresses as real ones


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.instance = Path(tmp.name) / 'inst'
        self.instance.mkdir()
        self.jsonl = self.instance / 'history.jsonl'
        self.log = self.instance / 'history.log'
        self.archive = self.instance / 'logs' / 'archive'
        self.clock = FakeClock()
        self.clock.t = 1797861600.0
        history._warned.clear()

    def open(self, options=None, **kw):
        return history.open_session(self.instance, options or {}, self.clock, home='/h', boot=1.0, **kw)

    def detect(self, **kw):
        return history.detect_unclean(self.instance, self.clock, engine_running=lambda i: False, boot=1.0, **kw)


class PartialRotationTests(Base):
    LIMITS = {'max_bytes': 3000, 'keep_archives': 2}

    def refuse(self, name):
        """Windows: another program keeps only the file ``name`` open, so it cannot be moved."""
        real = os.replace

        def replace(src, dst):
            if Path(src).name == name:
                raise PermissionError(13, 'The process cannot access the file', str(src))
            return real(src, dst)
        return patch('orchestrator.core.history.os.replace', replace)

    def write(self, sid, n):
        self.clock.t += 1
        self.assertIsNotNone(history.record(self.instance, sid, 'command', argv=['status', str(n)],
                                            clock=self.clock, **self.LIMITS))

    def numbers(self):
        entries, warnings = history.read_entries(self.instance)
        self.assertEqual(warnings, [])
        self.assertEqual(entries[0]['kind'], 'session_open')
        return [int(e['data']['argv'][1]) for e in entries[1:]]

    def test_locked_readable_log_does_not_archive_the_machine_history_at_each_event(self):
        sid = self.open({'coders': 3}, **self.LIMITS)
        n = extra = 0
        with self.refuse('history.log'):
            while extra < 10:                   # ten events more after the locked log is over the limit
                self.write(sid, n)
                n += 1
                extra += self.log.stat().st_size >= 3000 and bool(list(self.archive.glob('*.jsonl')))
                self.assertLess(n, 200)
        archives = list(self.archive.glob('history-*.jsonl'))
        self.assertLessEqual(len(archives), 2)
        for path in archives:                   # only full files are archived
            self.assertGreaterEqual(path.stat().st_size, 3000)
        self.assertEqual(self.numbers(), list(range(n)))
        self.write(sid, n)                      # the other program closed the log
        self.assertEqual(len(list(self.archive.glob('history-*.log'))), 1)
        self.assertLess(self.log.stat().st_size, 3000)
        self.assertEqual(self.numbers(), list(range(n + 1)))
        self.assertEqual(history.last_session(self.instance)['options'], {'coders': 3})

    def test_locked_machine_history_does_not_archive_the_log_at_each_event(self):
        sid = self.open(**self.LIMITS)
        with self.refuse('history.jsonl'):
            for n in range(35):
                self.write(sid, n)
        self.assertGreaterEqual(self.jsonl.stat().st_size, 3000)
        for path in self.archive.glob('history-*.log'):
            self.assertGreaterEqual(path.stat().st_size, 3000)
        self.assertEqual(self.numbers(), list(range(35)))

    def test_archives_of_the_same_instant_are_read_in_order(self):
        for n in range(15):                     # the clock does not move: names X, X-1, ..., X-14
            history.record(self.instance, None, 'command', argv=['status', str(n)], clock=self.clock, max_bytes=1)
        self.assertEqual(len(list(self.archive.glob('history-*.jsonl'))), 14)
        self.assertEqual([e['data']['argv'][1] for e in history.read_entries(self.instance)[0]],
                         [str(n) for n in range(15)])

    def test_rotation_while_reading_hides_nothing(self):
        sid = self.open({'coders': 4})
        real, done = history._read_file, []

        def read(path, warnings):
            if path.name == 'history.jsonl' and not done:
                done.append(True)               # another process rotates after the archives were listed
                self.archive.mkdir(parents=True)
                os.replace(self.jsonl, self.archive / 'history-20261221T140000000000Z.jsonl')
            return real(path, warnings)
        with patch('orchestrator.core.history._read_file', read):
            self.assertEqual(history.last_session(self.instance)['id'], sid)


class DetectionFailureTests(Base):
    def test_failed_write_still_returns_the_sessions(self):
        sid = self.open({'coders': 2})
        err = io.StringIO()
        with redirect_stderr(err), patch('orchestrator.core.history._append',
                                         side_effect=OSError(28, 'No space left on device')):
            found = self.detect()
        self.assertEqual([(s['id'], s['outcome']) for s in found], [(sid, 'crash')])
        self.assertIn('Could not write the history', err.getvalue())
        self.assertIn('free disk space', err.getvalue())
        self.assertEqual([s['id'] for s in self.detect()], [sid])       # not marked: reported again
        self.assertEqual(self.detect(), [])

    def test_busy_lock_still_returns_the_sessions(self):
        sid = self.open()
        lock = ProcessLock(self.instance / '.history.lock')
        self.assertTrue(lock.try_acquire())
        self.addCleanup(lock.release)
        err = io.StringIO()
        with redirect_stderr(err), patch('orchestrator.core.history.LOCK_WAIT_SECONDS', 0):
            found = self.detect()
        self.assertEqual([s['id'] for s in found], [sid])
        self.assertIn('the history is busy', err.getvalue())

    def test_unusable_folder_never_raises(self):
        blocked = self.instance / 'file-not-folder'
        blocked.write_text('x')
        with redirect_stderr(io.StringIO()):
            self.assertEqual(history.detect_unclean(blocked, self.clock, boot=1.0), [])
            self.assertEqual(history.detect_unclean(blocked, self.clock, boot=1.0, mark=False), [])


class SecretFormsTests(Base):
    def clean(self, value):
        return history.sanitize(value, home='/srv/person')

    def test_option_with_equal_sign(self):
        for name in ('--access-key', '--private-key', '--credential', '--db-password', '--client-secret', '--key'):
            with self.subTest(name=name):
                self.assertEqual(self.clean(['start', f'{name}={VALUE} with spaces', '--coders', '2']),
                                 ['start', f'{name}=***', '--coders', '2'])
                self.assertEqual(self.clean(f'run {name}={VALUE} --coders 2'), f'run {name}=*** --coders 2')

    def test_assignments_in_arguments_and_text(self):
        for name in ('AWS_SECRET_ACCESS_KEY', 'STRIPE_KEY', 'accessKey', 'DB_PASS', 'my.private-key'):
            with self.subTest(name=name):
                self.assertEqual(self.clean([f'{name}={VALUE}']), [f'{name}=***'])
                self.assertEqual(self.clean(f'use {name}={VALUE} now'), f'use {name}=*** now')
                self.assertEqual(self.clean(f'{name}: "two words" now'), f'{name}: *** now')
                self.assertNotIn(VALUE, self.clean(json.dumps({'a': 1, name: VALUE})))

    def test_values_the_shared_filter_cuts_short(self):
        self.assertEqual(self.clean('password="secretpart two" end'), 'password=*** end')
        self.assertEqual(self.clean('password=abcdef,ghi end'), 'password=*** end')
        self.assertEqual(self.clean('token=abc end'), 'token=*** end')

    def test_value_after_an_option_even_if_it_starts_with_a_dash(self):
        self.assertEqual(self.clean(['x', '--token', '-abc123', '--coders', '2']),
                         ['x', '--token', '***', '--coders', '2'])
        self.assertEqual(self.clean(['--token', '--password', VALUE]), ['--token', '***', '***'])
        self.assertEqual(self.clean(['--password', 123456]), ['--password', '***'])
        self.assertEqual(self.clean('start --token -abc123 --coders 2'), 'start --token *** --coders 2')

    def test_headers(self):
        self.assertEqual(self.clean(['-H', f'Authorization: Basic {VALUE}']), ['-H', 'Authorization: ***'])
        self.assertEqual(self.clean(f'Cookie: a=1; b={VALUE}'), 'Cookie: ***')

    def test_login_in_addresses(self):
        self.assertEqual(self.clean(f'clone https://person:pa{AT}ss{AT}host/repo.git now'),
                         f'clone https://***{AT}host/repo.git now')
        self.assertEqual(self.clean([f'https://{VALUE.replace("/", "")}{AT}host/x']), [f'https://***{AT}host/x'])
        self.assertEqual(self.clean(f'postgres://u:p{AT}db:5432/x'), f'postgres://***{AT}db:5432/x')
        for plain in (f'ssh://git{AT}host/repo', f'https://host:8080/a{AT}b', f'git{AT}host:team/repo.git',
                      f'https://host/?q=a{AT}b'):
            self.assertEqual(self.clean(plain), plain)

    def test_environment_value_with_spaces(self):
        with patch.dict('os.environ', {'MY_SERVICE_TOKEN': 'first second third'}):
            self.assertEqual(self.clean('x MY_KEY=first second third y'), 'x MY_KEY=*** y')

    def test_ordinary_values_are_kept(self):
        for value in ({'max_tokens': 4000, 'token_limit': 10, 'use_token': True, 'keyboard': 'it'},
                      ['--max-tokens', '4000', '--max-tokens=4000', '--keyboard', 'it'],
                      ['- rename the token', 'next'],
                      'The key: use the blue button', 'monkey=1 author: person', 'ratio=0.5 --coders 2'):
            self.assertEqual(self.clean(value), value)

    def test_nothing_reaches_the_files(self):
        sid = self.open({'remote': f'https://person:{VALUE.replace("/", "")}{AT}host/r'},
                        command=['start', f'--access-key={VALUE}', '--token', '-' + VALUE])
        history.record(self.instance, sid, 'answer', question='Q-1', text=f'AWS_SECRET_ACCESS_KEY={VALUE}',
                       clock=self.clock)
        history.record(self.instance, sid, 'settings', changes={f'STRIPE_KEY={VALUE}': 'on'}, clock=self.clock)
        text = self.jsonl.read_text(encoding='utf-8') + self.log.read_text(encoding='utf-8')
        self.assertNotIn('Zx9', text)

    def test_home_in_addresses_and_glued_options(self):
        self.assertEqual(self.clean(['file:///srv/person/a', '-C/srv/person/b', 'See /srv/person.',
                                     '/srv/person.old/x']),
                         ['file://~/a', '-C~/b', 'See ~.', '/srv/person.old/x'])
        self.assertEqual(self.clean({'/srv/person/a': 1}), {'~/a': 1})
        self.assertEqual(history.sanitize('file:///C:/Profiles/Person/a', home=r'C:\Profiles\Person'), 'file:///~/a')


class OddEntriesTests(Base):
    def test_valid_lines_with_unexpected_types_do_not_stop_the_reading(self):
        rows = [
            {'ts': 5, 'session': 'S-1', 'kind': 'session_open', 'data': {'argv': 7, 'options': [1]}},
            {'ts': '2026-12-21T14:00:00Z', 'session': 'S-1', 'kind': 'settings', 'data': {'changes': {'a': {}}}},
            {'ts': [], 'session': 'S-1', 'kind': 'session_close',
             'data': {'outcome': ['x'], 'detected': True, 'last_seen': 'never', 'summary': [3]}},
            {'ts': '2026-12-21T14:00:00Z', 'session': 'S-2', 'kind': 'session_close',
             'data': {'outcome': {}, 'detected': True, 'last_seen': 'never'}},
        ]
        self.jsonl.write_text(''.join(json.dumps(r) + '\n' for r in rows), encoding='utf-8')
        self.assertEqual(history.last_session(self.instance)['outcome'], 'unexpected')
        text = history.render(history.query(self.instance), stream=io.StringIO())
        self.assertIn('Session open (some details are not readable).', text)
        self.assertIn('Last activity at unknown time.', text)
        self.assertEqual(len(history.query(self.instance, grep='session').groups), 2)

    def test_argument_that_is_not_valid_utf8_is_recorded(self):
        name = 'caf\udce9.txt'                  # how Python shows such a file name on Linux
        sid = self.open(command=['start', name])
        self.assertIsNotNone(history.record(self.instance, sid, 'command', argv=[name], clock=self.clock))
        entries, warnings = history.read_entries(self.instance)
        self.assertEqual(warnings, [])
        self.assertEqual(entries[0]['data']['argv'], ['start', name])
        self.assertEqual(entries[1]['data']['argv'], [name])
        self.assertEqual(len(self.log.read_text(encoding='utf-8').splitlines()), 2)


if __name__ == '__main__':
    unittest.main()
