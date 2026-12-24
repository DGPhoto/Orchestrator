"""V42: a process that is not ours never makes a step fail (Linux process registry).

The scan of /proc answered "unknown" as soon as the stat of any process of the computer could not be
interpreted (dead process with group -1, name that is not UTF-8), and _drain_group gave up at once.
Now such a process is recognized as unrelated, and "unknown" means "look again" up to the timeout.
A process of our group that is alive or cannot be read still blocks.

/proc is a temporary tree (fixture of test_v21_process_evidence), the clock and killpg are fake.
Only EndToEnd starts a real Python process; what its scan reads about this test process is injected.
"""
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest import skipUnless
from unittest.mock import patch

from test_v21_process_evidence import BOOT, Base, FakeProc
from orchestrator.core import procs

DEAD = b'90 (git) X 0 -1 -1 0 -1 4228300 0 0 0 0 0 0 0 0 20 0 0 0 555 0 0\n'  # as captured from the kernel
CUT_NAME = 'validation-job\u00e9'.encode()[:15]       # Linux keeps 15 bytes: half a character at the end


def stat_line(pid, pgid, name=b'cmd', state=b'S'):
    return b'%d (%s) %s 1 %d ' % (pid, name, state, pgid) + b'0 ' * 16 + b'555 0 0\n'


class Clock:
    """Replaces the time module inside procs: sleeping is the only thing that moves the time."""

    def __init__(self):
        self.now = 1000.0
        self.at = []        # (time, action): things that happen while the engine waits

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds
        for item in [i for i in self.at if i[0] <= self.now]:
            self.at.remove(item)
            item[1]()


@skipUnless(os.name != 'nt', 'POSIX process groups')
class Scan(Base):
    def setUp(self):
        super().setUp()
        self.assertRaises(UnicodeDecodeError, CUT_NAME.decode)
        self.proc = FakeProc(self.root / 'proc', BOOT)
        self.errors = {}
        self.pgids = {}     # what the kernel answers for a PID; missing: no answer
        self.clock = Clock()
        for target, value in (('_is_darwin', lambda: False), ('_PROC', self.proc.root),
                              ('_proc_read', self.read), ('_kernel_pgid', self.pgids.get),
                              ('time', self.clock)):
            p = patch.object(procs, target, value)
            p.start()
            self.addCleanup(p.stop)

    def read(self, path):
        if path in self.errors:
            raise self.errors[path]
        return path.read_bytes()

    def put(self, pid, data):
        folder = self.proc.root / str(pid)
        folder.mkdir(exist_ok=True)
        if isinstance(data, Exception):
            self.errors[folder / 'stat'] = data
            data = b''
        (folder / 'stat').write_bytes(data)

    def drop(self, pid):
        self.errors.pop(self.proc.root / str(pid) / 'stat', None)
        self.proc.remove(pid)

    def ident(self):
        return {'start_ticks': '555', 'boot_id': BOOT}


class UnrelatedProcesses(Scan):
    def test_dead_process_without_group(self):
        self.put(90, DEAD)
        self.assertIs(procs.group_live(42), False)

    def test_process_already_out_of_its_group(self):
        """The kernel can still show the previous state when the group is already -1."""
        self.put(90, DEAD.replace(b' X ', b' R '))
        self.assertIs(procs.group_live(42), False)

    def test_dead_and_zombie_members_are_not_live(self):
        for state in (b'X', b'Z'):
            with self.subTest(state=state):
                self.put(47, stat_line(47, 42, state=state))
                self.assertIs(procs.group_live(42), False)

    def test_name_that_is_not_utf8(self):
        self.put(90, stat_line(90, 90, CUT_NAME))
        self.assertIs(procs.group_live(42), False)

    def test_name_that_looks_like_a_stat(self):
        self.put(90, stat_line(90, 90, b'a) S 1 42 (b'))
        self.assertIs(procs.group_live(42), False)

    def test_process_that_vanishes_during_the_reading(self):
        for error in (FileNotFoundError(2, 'gone'), ProcessLookupError(3, 'gone')):
            with self.subTest(error=error):
                self.put(90, error)
                self.assertIs(procs.group_live(42), False)

    def test_unreadable_process_of_another_group(self):
        for data in (PermissionError(13, 'denied'), OSError(5, 'I/O error'), b'', b'90 (cmd) S 1'):
            for pgid in (90, 0):    # 0: the kernel says that it is gone
                with self.subTest(data=data, pgid=pgid):
                    self.errors.clear()
                    self.put(90, data)
                    self.pgids[90] = pgid
                    self.assertIs(procs.group_live(42), False)

    def test_all_of_them_do_not_hide_a_live_member(self):
        self.put(90, DEAD)
        self.put(91, stat_line(91, 91, CUT_NAME))
        self.put(47, stat_line(47, 42, CUT_NAME))
        self.assertIs(procs.group_live(42), True)


class OurProcesses(Scan):
    def test_leader_with_a_name_that_is_not_utf8_is_identified(self):
        self.put(42, stat_line(42, 42, CUT_NAME))
        self.assertEqual(procs.linux_lookup(42), ('present', self.ident()))

    def test_unreadable_member_is_unknown(self):
        for data in (PermissionError(13, 'denied'), OSError(5, 'I/O error'), b'', b'47 (cmd) S 1'):
            for pgid in (42, None):     # None: nobody can tell the group
                with self.subTest(data=data, pgid=pgid):
                    self.errors.clear()
                    self.put(47, data)
                    self.pgids[47] = pgid
                    self.assertIsNone(procs.group_live(42))

    def test_unreadable_member_blocks_until_the_timeout(self):
        self.put(47, PermissionError(13, 'denied'))
        self.pgids[47] = 42
        self.assertFalse(procs._drain_group(42, self.ident(), timeout=3))
        self.assertAlmostEqual(self.clock.now - 1000, 3, delta=.1)
        self.assertEqual(self.kills.calls, [])

    def test_live_member_that_survives_blocks_until_the_timeout(self):
        self.put(47, stat_line(47, 42))
        self.assertFalse(procs._drain_group(42, self.ident(), grace=.15, timeout=3))
        self.assertAlmostEqual(self.clock.now - 1000, 3.15, delta=.1)
        self.assertEqual(self.kills.calls, [42])

    def test_unreadable_after_the_signal_blocks_until_the_timeout(self):
        self.put(47, stat_line(47, 42))
        self.clock.at.append((1000.2, lambda: self.put(47, PermissionError(13, 'denied'))))
        self.assertFalse(procs._drain_group(42, self.ident(), grace=.15, timeout=3))
        self.assertAlmostEqual(self.clock.now - 1000, 3.15, delta=.1)


class UnknownMeansLookAgain(Scan):
    def setUp(self):
        super().setUp()
        self.put(47, PermissionError(13, 'denied'))

    def test_member_that_ends_while_waiting(self):
        self.clock.at.append((1002, lambda: self.drop(47)))
        self.assertTrue(procs._drain_group(42, self.ident(), timeout=3))
        self.assertAlmostEqual(self.clock.now - 1000, 2, delta=.1)
        self.assertEqual(self.kills.calls, [])

    def test_member_that_becomes_readable_is_ended(self):
        def readable():
            self.errors.clear()
            self.put(47, stat_line(47, 42))

        def killpg(pgid, sig):
            self.kills.calls.append(pgid)
            self.drop(47)
        self.clock.at.append((1001, readable))
        with patch.object(procs.os, 'killpg', killpg):
            self.assertTrue(procs._drain_group(42, self.ident(), timeout=3))
        self.assertEqual(self.kills.calls, [42])

    def test_unknown_just_after_the_signal(self):
        self.errors.clear()
        self.put(47, stat_line(47, 42))

        def killpg(pgid, sig):
            self.put(47, OSError(5, 'I/O error'))
            self.clock.at.append((self.clock.now + 1, lambda: self.drop(47)))
        with patch.object(procs.os, 'killpg', killpg):
            self.assertTrue(procs._drain_group(42, self.ident(), timeout=3))


@skipUnless(os.name != 'nt', 'POSIX process groups')
class KernelGroup(Base):
    def test_answers(self):
        for answer, expected in ((77, 77), (ProcessLookupError(3, 'gone'), 0), (PermissionError(1, 'denied'), None)):
            with self.subTest(answer=answer), \
                    patch.object(procs.os, 'getpgid', side_effect=[answer]):
                self.assertEqual(procs._kernel_pgid(90), expected)

    def test_never_asked_about_another_proc(self):
        with patch.object(procs, '_PROC', self.root), patch.object(procs.os, 'getpgid') as getpgid:
            self.assertIsNone(procs._kernel_pgid(90))
        getpgid.assert_not_called()


@skipUnless(sys.platform.startswith('linux'), 'needs /proc')
class EndToEnd(Base):
    """A real command, while the scan finds an entry it cannot interpret: this test process."""

    def run_with(self, line):
        mine, real = Path('/proc') / str(os.getpid()) / 'stat', procs._proc_read
        with patch.object(procs, '_proc_read', lambda path: line if path == mine else real(path)), \
                procs.process_scope(self.registry, 'T1'):
            return procs.run_process([sys.executable, '-c', 'print("ok")'], self.root, self.root / 'logs', 'cmd')

    def test_command_succeeds(self):
        # Text, not bytes, also where the previous version read text: it failed for the group -1.
        for line in (DEAD.decode(), stat_line(90, 90, CUT_NAME), ''):
            with self.subTest(line=line):
                result = self.run_with(line)
                self.assertEqual((result.returncode, result.stdout.strip()), (0, 'ok'))
                self.assertEqual(list(self.registry.iterdir()), [])

    def test_error_says_how_long_it_waited(self):
        clock = Clock()
        fake = SimpleNamespace(monotonic=clock.monotonic, sleep=clock.sleep)
        with patch.object(procs, 'group_live', lambda pid: None), patch.object(procs, 'time', fake):
            with self.assertRaisesRegex(procs.ProcessRegistryError, r'dopo 3\.0 s di attesa'):
                self.run_with(DEAD)
        self.assertEqual(len(list(self.registry.iterdir())), 1)     # the record is kept
        self.assertEqual(self.kills.calls, [])
