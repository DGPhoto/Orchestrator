"""V44 (question Q-020): the operator's commands are applied in the order they were sent, even if the system
clock goes back.

The clock is simulated and goes back at every reading. Senders in parallel are real processes, but no
result depends on who comes first: the checks hold for every interleaving. No real AI tool, no real home.
"""
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from test_v03_support import ROOT, V03Case  # noqa: I001  (sets up the test environment first)
from helpers import Env
from orchestrator import cli
from orchestrator.core import controlauth
from orchestrator.core.util import ProcessLock, read_json, write_json
from orchestrator.ui import menu

START = 1_800_000_000.0
# Names given by the versions before V44: time of sending and a random part.
OLD_FIRST, OLD_SECOND = '20270115T080000000001Z-ffffffff', '20270115T080000000002Z-00000000'


class BackwardClock:
    """Every reading is one hour before the previous one."""

    def __init__(self, start=START):
        self.t = start

    def __call__(self):
        self.t -= 3600
        return self.t


def queue(instance):
    """Requests in the order used by the engine (Service.process_control)."""
    return [json.loads(p.read_text(encoding='utf-8')) for p in sorted((instance / 'control' / 'inbox').glob('*.json'))]


def number(rid):
    return int(cli.SEQUENCE_NAME.fullmatch(rid + '.json').group(1))


def put_old(instance, rid, cmd, by='human'):
    write_json(instance / 'control' / 'inbox' / f'{rid}.json',
               controlauth.sign(instance, {'id': rid, 'cmd': cmd, 'by': by, 'args': {}, 'ts': '2027-01-15T08:00:00Z'}))


class Posting(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.instance = self.root / 'instance'
        self.instance.mkdir()
        self.control = self.instance / 'control'
        env = patch.dict(os.environ, {'ORCH_KEY_DIR': str(self.root / 'keys')})
        env.start()
        self.addCleanup(env.stop)

    def post(self, cmd='pause'):
        return cli.post(self.instance, cmd, 'human', {})

    def commands(self):
        return [r['cmd'] for r in queue(self.instance)]

    def apply_all(self):
        """What the engine does with a request: result in processed, file removed from the queue."""
        for path in (self.control / 'inbox').glob('*.json'):
            write_json(self.control / 'processed' / path.name, {'request': read_json(path), 'result': {'ok': True}})
            path.unlink()


class ClockGoesBack(Posting):
    def test_order_is_the_order_of_sending(self):
        sent = [f'cmd-{i}' for i in range(12)]
        with patch('time.time', BackwardClock()):
            ids = [self.post(cmd) for cmd in sent]
        self.assertEqual(self.commands(), sent)
        self.assertEqual([number(rid) for rid in ids], list(range(1, 13)))
        # The time is still there for the reader, and is the (wrong) one of the computer.
        times = [r['ts'] for r in queue(self.instance)]
        self.assertEqual(times, sorted(times, reverse=True))
        self.assertTrue(all(controlauth.verify(self.instance, r) for r in queue(self.instance)))

    def test_same_instant(self):
        sent = [f'cmd-{i}' for i in range(12)]
        with patch('time.time', return_value=START):
            for cmd in sent:
                self.post(cmd)
        self.assertEqual(self.commands(), sent)


class QueueOfThePreviousVersion(Posting):
    def test_old_requests_first_in_their_order(self):
        put_old(self.instance, OLD_SECOND, 'old-2')
        put_old(self.instance, OLD_FIRST, 'old-1')
        with patch('time.time', BackwardClock()):       # also before the time of the old requests
            self.post('new-1')
            self.post('new-2')
        self.assertEqual(self.commands(), ['old-1', 'old-2', 'new-1', 'new-2'])
        self.assertEqual([r['cmd'] for r in menu.queued(self.instance)], self.commands())


class Restart(Posting):
    def test_numbers_continue_after_the_queue_was_applied(self):
        self.post()
        self.apply_all()
        self.assertEqual(number(self.post()), 2)

    def test_missing_or_damaged_counter(self):
        for text in (None, '', '{', 'null', '[]', '{}', '{"last": null}', '{"last": "7"}', '{"last": true}',
                     '{"last": -5}', '{"last": 1.5}', '{"last": 1' + '0' * 40 + '}', '\x00\x00'):
            for applied in (False, True):
                with self.subTest(text=text, applied=applied):
                    previous = number(self.post())
                    if applied:
                        self.apply_all()
                    if text is None:
                        (self.control / cli.SEQUENCE_FILE).unlink()
                    else:
                        (self.control / cli.SEQUENCE_FILE).write_text(text, encoding='utf-8')
                    self.assertEqual(number(self.post()), previous + 1)

    def test_counter_older_than_the_queue(self):
        for cmd in ('a', 'b', 'c'):
            self.post(cmd)
        write_json(self.control / cli.SEQUENCE_FILE, {'last': 1})
        self.post('d')
        self.assertEqual(self.commands(), ['a', 'b', 'c', 'd'])

    def test_a_file_with_an_absurd_number_does_not_use_up_the_sequence(self):
        self.post('a')
        write_json(self.control / 'inbox' / ('r' + '9' * cli.SEQUENCE_DIGITS + '-x.json'), {'cmd': 'x'})
        self.assertEqual(number(self.post('b')), 2)
        self.assertEqual(number(self.post('c')), 3)

    def test_crash_between_number_and_request_leaves_only_a_gap(self):
        self.post('a')
        real = cli.write_json

        def crash(path, data, **kw):
            if path.parent.name == 'inbox':
                raise OSError(28, 'No space left on device')
            return real(path, data, **kw)
        with patch.object(cli, 'write_json', crash), self.assertRaises(OSError):
            self.post('lost')
        self.post('b')                                  # the lock was given back
        self.assertEqual(self.commands(), ['a', 'b'])


SENDER = '''
import sys, time
from pathlib import Path
from unittest.mock import patch
from orchestrator import cli
readings = iter(range(10 ** 6))
start = float(sys.argv[3])
print('ready', flush=True)
sys.stdin.readline()
with patch('time.time', lambda: start - 3600 * next(readings)):
    for i in range(int(sys.argv[4])):
        print(cli.post(Path(sys.argv[1]), 'pause', 'human', {'sender': sys.argv[2], 'n': i}), flush=True)
'''


class SeveralProcesses(Posting):
    SENDERS, EACH = 6, 10

    def test_parallel_senders(self):
        put_old(self.instance, OLD_FIRST, 'old')
        env = dict(os.environ, PYTHONPATH=str(ROOT), PYTHONDONTWRITEBYTECODE='1')
        procs = []
        for s in range(self.SENDERS):                   # every process has its own wrong clock
            proc = subprocess.Popen(
                [sys.executable, '-c', SENDER, str(self.instance), str(s), str(START - s * 1e6), str(self.EACH)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=env, cwd=self.root)
            self.addCleanup(proc.wait)
            self.addCleanup(proc.kill)
            procs.append(proc)
        for proc in procs:
            self.assertEqual(proc.stdout.readline().strip(), 'ready')
        for proc in procs:
            proc.stdin.write('go\n')
            proc.stdin.flush()
        returned = [proc.communicate()[0].split() for proc in procs]
        self.assertEqual([proc.returncode for proc in procs], [0] * self.SENDERS)

        old, *new = queue(self.instance)
        self.assertEqual(old['cmd'], 'old')
        total = self.SENDERS * self.EACH
        self.assertEqual([number(r['id']) for r in new], list(range(1, total + 1)))     # no duplicates, none lost
        for s in range(self.SENDERS):
            own = [r for r in new if r['args']['sender'] == str(s)]
            self.assertEqual([r['args']['n'] for r in own], list(range(self.EACH)))
            self.assertEqual([r['id'] for r in own], returned[s])
        self.assertEqual(number(self.post()), total + 1)

    def test_waits_for_the_sender_that_holds_the_lock(self):
        self.post('first')
        lock = ProcessLock(self.control / cli.SEQUENCE_LOCK)
        self.assertTrue(lock.try_acquire())
        self.addCleanup(lock.release)

        def other_sender_ends(seconds):
            write_json(self.control / cli.SEQUENCE_FILE, {'last': 7})
            lock.release()
        with patch('orchestrator.cli.time.sleep', side_effect=other_sender_ends) as sleep:
            rid = self.post('second')
        self.assertEqual(sleep.call_count, 1)
        self.assertEqual(number(rid), 8)

    def test_nothing_is_taken_or_published_outside_the_lock(self):
        held = []
        real = cli.write_json

        def spy(path, data, **kw):
            probe = ProcessLock(self.control / cli.SEQUENCE_LOCK)
            free = probe.try_acquire()
            probe.release()
            held.append((path.parent.name, not free))
            return real(path, data, **kw)
        with patch.object(cli, 'write_json', spy):
            self.post()
        self.assertEqual(held, [('control', True), ('inbox', True)])


class CommandLines(V03Case):
    def legacy(self, *args):
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(out):
            code = cli.main(['--instance', str(self.instance), *args])
        return code, out.getvalue()

    def test_both_command_lines_keep_the_order(self):
        lock = ProcessLock(self.instance / 'instance.lock')
        self.assertTrue(lock.try_acquire())
        self.addCleanup(lock.release)
        with patch('time.time', BackwardClock()):
            self.assertEqual(self.ork('stop', '--wait', '0'), 0, self.text)
            self.assertEqual(self.legacy('resume')[0], 0)
            self.assertEqual(self.ork('pause'), 0, self.text)
            self.assertEqual(self.legacy('stop', '--now')[0], 0)
        self.assertEqual([r['cmd'] for r in queue(self.instance)], ['stop', 'resume', 'pause', 'stop'])

    def test_blocked_sender_is_explained(self):
        control = self.instance / 'control'
        lock = ProcessLock(control / cli.SEQUENCE_LOCK)
        self.assertTrue(lock.try_acquire())
        self.addCleanup(lock.release)
        for run in (lambda: (self.ork('pause'), self.text), lambda: self.legacy('pause')):
            ticks = iter(range(0, 10 ** 6, 10))
            with patch('orchestrator.cli.time.monotonic', lambda: next(ticks)), patch('orchestrator.cli.time.sleep'):
                code, text = run()
            self.assertEqual(code, 2, text)
            self.assertIn('Your request was not sent', text)
            self.assertNotIn('Traceback', text)
        self.assertEqual(queue(self.instance), [])


class EngineAppliesInOrder(Env):
    def send(self, *commands):
        for cmd in commands:
            cli.post(self.instance, cmd, 'op', {})

    def results(self):
        folder = self.instance / 'control' / 'processed'
        return [(d['request']['cmd'], d['result']['ok']) for d in (read_json(p) for p in sorted(folder.glob('*.json')))]

    def test_last_command_wins_with_the_clock_going_back(self):
        svc = self.service()
        with patch('time.time', BackwardClock()):
            self.send('pause', 'resume')
            svc.process_control()
            self.assertFalse(svc.svc.get('paused'))
            self.send('resume', 'pause')
            svc.process_control()
        self.assertTrue(svc.svc.get('paused'))
        self.assertEqual(self.results(), [('pause', True), ('resume', True), ('resume', True), ('pause', True)])

    def test_restart_with_a_queue_of_both_formats(self):
        put_old(self.instance, OLD_SECOND, 'resume', by='op')
        put_old(self.instance, OLD_FIRST, 'pause', by='op')
        with patch('time.time', BackwardClock()):
            self.send('resume', 'pause')                # sent while the engine is stopped
            svc = self.service()                        # the engine starts and finds them
            svc.process_control()
        self.assertEqual(self.results(), [('pause', True), ('resume', True), ('resume', True), ('pause', True)])
        self.assertTrue(svc.svc.get('paused'))
        self.assertEqual(queue(self.instance), [])


if __name__ == '__main__':
    unittest.main()
