"""V38: the process registry never loses a live group, also when a process is born during the scan.

V4RC15-X06: the PIDs of /proc are listed first and their stat is read later. A leader that starts a
child and exits in between made the scan answer "no member": the record was released while the child
was running. Now the kernel is asked about the whole group at once (signal 0, nothing is delivered),
and a scan counts as proof only if no process of the computer was born during it.

HiddenMembers: the kernel says that the group has a process, /proc does not show it (mount option hidepid).
What is not shown is never taken for ended.

Variants of the same class: a stat cut inside a number, a leader that is missing at the first read and
present at the second, a group of zombies only, and a very busy computer, which is not an error.

RealGroups and HiddenMembers use real processes started by the test (killpg is a recorder, except where it is said);
the other classes use the temporary /proc of test_v21_process_evidence.
"""
import os
import signal
import subprocess
import sys
import threading
from pathlib import Path
from unittest import skipUnless
from unittest.mock import patch

from test_v21_process_evidence import BOOT, SRUN, SZOMB, Base, DarwinBase, FakeProc, kinfo
from helpers import write_json
from orchestrator.core import procs

LINUX = sys.platform.startswith('linux')

# Waits for a byte, starts a child that waits for the end of the same pipe, and exits. With more
# generations each child does the same at once. The last one says its PID.
LEADER = '''
import os, sys
os.read(0, 1)
for _ in range(int(sys.argv[1])):
    if os.fork():
        os._exit(0)
os.write(1, str(os.getpid()).encode() + os.linesep.encode())
os.read(0, 1)
'''


class RealBase(Base):
    def leader(self, generations=1):
        p = subprocess.Popen([sys.executable, '-I', '-S', '-c', LEADER, str(generations)], stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, start_new_session=True)
        self.addCleanup(self.end, p)
        self.identity = procs.linux_identity(p.pid)
        self.assertIsNotNone(self.identity)
        return p

    @staticmethod
    def end(p):
        p.stdin.close()             # every process of the group ends at the end of the pipe
        p.stdout.read()
        p.stdout.close()
        p.wait()

    def record(self, leader):
        write_json(self.registry / 'm.json', {'owner': 'T1', 'pid': leader.pid, 'cwd': str(self.root),
                                              'containment': 'linux-gated', 'identity': self.identity})
        return self.registry / 'm.json'


@skipUnless(LINUX, 'needs the /proc of Linux')
class RealGroups(RealBase):
    def scan_hook(self, leader, reap=True):
        """At the first read of the leader's stat, when the PIDs are already listed: child born, leader ended."""
        real, stat = procs._proc_read, Path('/proc') / str(leader.pid) / 'stat'
        self.child = None

        def read(path):
            if path == stat and self.child is None:
                leader.stdin.write(b'x')
                leader.stdin.flush()
                self.child = int(leader.stdout.readline())
                if reap:
                    leader.wait()
                else:
                    os.waitid(os.P_PID, leader.pid, os.WEXITED | os.WNOWAIT)
            return real(path)
        p = patch.object(procs, '_proc_read', read)
        p.start()
        self.addCleanup(p.stop)
        return p

    def test_child_born_during_the_scan_keeps_the_record(self):
        """The proof of the verifier, also with the leader left as a zombie and with a chain of births."""
        for generations, reap in ((1, True), (1, False), (3, True)):
            with self.subTest(generations=generations, reap=reap):
                leader = self.leader(generations)
                marker = self.record(leader)
                hook = self.scan_hook(leader, reap)
                # The first look is without recovery: a zombie leader still has its identity.
                left = procs.scan_processes(self.registry, recover=reap)
                hook.stop()
                self.assertEqual(os.getpgid(self.child), leader.pid)    # really alive, really of the group
                self.assertEqual([r['marker'] for r in left], ['m.json'])
                self.assertTrue(marker.exists())
                self.assertEqual(self.kills.calls, [])

    def test_group_scan_sees_the_child(self):
        leader = self.leader()
        self.scan_hook(leader)
        self.assertIs(procs.group_live(leader.pid), True)

    def test_drain_ends_the_child(self):
        """The same race at the end of a command: the child is found and ended (real signal, own group)."""
        leader = self.leader()
        self.scan_hook(leader)

        def killpg(pgid, sig):
            self.kills.calls.append(pgid)
            os.kill(-pgid, sig)
        with patch.object(procs.os, 'killpg', killpg):
            self.assertTrue(procs._drain_group(leader.pid, self.identity, grace=0))
        self.assertEqual(self.kills.calls, [leader.pid])

    def test_record_released_when_the_group_has_ended(self):
        leader = self.leader()
        marker = self.record(leader)
        os.kill(leader.pid, signal.SIGKILL)
        leader.wait()
        self.assertEqual(procs.scan_processes(self.registry), [])
        self.assertFalse(marker.exists())

    def test_zombies_only(self):
        """A group of zombies is over, but only a scan without births proves it."""
        leader = self.leader()
        os.kill(leader.pid, signal.SIGKILL)
        os.waitid(os.P_PID, leader.pid, os.WEXITED | os.WNOWAIT)
        births = iter(range(10 ** 6))
        with patch.object(procs, '_linux_births', lambda: next(births)):
            self.assertIsNone(procs.group_live(leader.pid))
        with patch.object(procs, '_linux_births', lambda: None):
            self.assertIsNone(procs.group_live(leader.pid))
        with patch.object(procs, '_linux_births', lambda: 7):
            self.assertIs(procs.group_live(leader.pid), False)
            marker = self.record(leader)
            self.assertEqual(procs.scan_processes(self.registry), [])
            self.assertFalse(marker.exists())

    def test_births_counter(self):
        before = procs._linux_births()
        subprocess.run([sys.executable, '-I', '-S', '-c', ''], check=True)
        self.assertGreater(procs._linux_births(), before)
        for text in (b'cpu 1\nprocesses 0\n', b'cpu 1\n', b'processes x\n'):      # 0: nobody counts
            with self.subTest(text=text), patch.object(procs, '_proc_read', lambda path: text):
                self.assertIsNone(procs._linux_births())

    def test_kernel_answers(self):
        for answer, expected in ((None, True), (ProcessLookupError(3, 'x'), False), (PermissionError(1, 'x'), True),
                                 (OSError(5, 'x'), None), (OverflowError('x'), None)):
            with self.subTest(answer=answer), patch.object(procs.os, 'kill', side_effect=[answer]) as kill:
                self.assertIs(procs._kernel_group(4242), expected)
                kill.assert_called_once_with(-4242, 0)


MOUNT = '117 85 0:61 / /proc rw,nosuid shared:16 - proc proc rw'


@skipUnless(LINUX, 'needs the /proc of Linux')
class HiddenMembers(RealBase):
    """A real live member is taken out of the list of /proc; no process is born during the scan."""

    def setUp(self):
        super().setUp()
        self.hidden, self.mounts = set(), MOUNT
        real_list, real_read = Path.iterdir, procs._proc_read

        def iterdir(path):
            return (p for p in real_list(path) if path != Path('/proc') or p.name not in self.hidden)

        def read(path):
            if path.parent.name in self.hidden:
                raise FileNotFoundError(2, 'hidden')
            return self.mounts.encode() if path.name == 'mountinfo' else real_read(path)
        for target, name, value in ((Path, 'iterdir', iterdir), (procs, '_proc_read', read),
                                    (procs, '_linux_births', lambda: 7)):
            p = patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)

    def group(self, reap):
        """A group whose leader has ended (collected or zombie) and whose only live member is a child."""
        leader = self.leader()
        leader.stdin.write(b'x')
        leader.stdin.flush()
        self.child = int(leader.stdout.readline())
        if reap:
            leader.wait()
        else:
            os.waitid(os.P_PID, leader.pid, os.WEXITED | os.WNOWAIT)
        return leader

    def assertUnknown(self, leader):
        marker = self.record(leader)
        self.assertIsNone(procs.group_live(leader.pid))
        self.assertIs(procs._drain_group(leader.pid, self.identity, grace=0, timeout=.1), False)
        with patch.object(procs, '_drain_group', return_value=False):      # it waits 3 seconds; checked just above
            for recover in (False, True):
                self.assertEqual(len(procs.scan_processes(self.registry, recover=recover)), 1)
        self.assertTrue(marker.exists())
        self.assertEqual(self.kills.calls, [])
        self.assertEqual(os.getpgid(self.child), leader.pid)               # it was alive all the time

    def test_no_member_shown(self):
        """The mount looks plain: the kernel and the list disagree, and this alone is enough."""
        leader = self.group(reap=True)
        self.assertIs(procs.group_live(leader.pid), True)
        self.hidden = {str(self.child)}
        self.assertUnknown(leader)

    def test_only_a_zombie_leader_shown(self):
        leader = self.group(reap=False)
        self.hidden = {str(self.child)}
        for option in ('2', 'invisible', '4', 'ptraceable', 'something-new'):
            with self.subTest(option=option):
                self.mounts = f'{MOUNT},gid=4,hidepid={option}'
                self.assertUnknown(leader)

    def test_released_when_the_hidden_member_has_ended(self):
        """The kernel alone is a proof: a hidden process does not keep a record for ever."""
        self.mounts = MOUNT + ',hidepid=invisible'
        leader = self.group(reap=True)
        self.hidden = {str(self.child)}
        marker = self.record(leader)
        self.assertEqual(len(procs.scan_processes(self.registry)), 1)
        with patch.object(procs, '_kernel_group', lambda pgid: False):
            self.assertEqual(procs.scan_processes(self.registry), [])
        self.assertFalse(marker.exists())

    def test_which_mounts_show_every_process(self):
        other = '90 85 0:40 / /home rw - ext4 /dev/sda rw'
        cases = [(MOUNT, True), (MOUNT + '\n' + other, True), (MOUNT + ',hidepid=off', True),
                 (MOUNT + ',hidepid=1', True), (MOUNT + ',hidepid=noaccess', True),
                 (MOUNT.replace('nosuid', 'hidepid=2'), False), (MOUNT + ',hidepid=2\n' + MOUNT, False),
                 (MOUNT + '\n' + MOUNT.replace('- proc', '- tmpfs'), False), (other, False), ('', False),
                 (MOUNT + '\n117 85 0:61', False), (MOUNT.partition(' - ')[0], False)]
        for self.mounts, expected in cases:
            with self.subTest(mounts=self.mounts):
                self.assertIs(procs._linux_lists_all(), expected)
        self.mounts = MOUNT
        with patch.object(procs.os, 'readlink', return_value=str(os.getpid() + 1)):
            self.assertIs(procs._linux_lists_all(), False)      # the /proc of another PID namespace
        with patch.object(procs, '_proc_read', side_effect=PermissionError(13, 'denied')):
            self.assertIs(procs._linux_lists_all(), False)


@skipUnless(LINUX, 'needs the /proc of Linux')
class BusyComputer(Base):
    """Commands that end well are never an error, whatever the other processes of the computer do."""

    def command(self):
        with procs.process_scope(self.registry, 'T1'):
            result = procs.run_process([sys.executable, '-I', '-S', '-c', 'print("ok")'], self.root,
                                       self.root / 'logs', 'cmd')
        self.assertEqual((result.returncode, result.stdout.strip()), (0, 'ok'))
        self.assertEqual(list(self.registry.iterdir()), [])

    def test_foreign_process_that_nobody_can_read(self):
        """A foreign entry unreadable for the whole time, no answer from getpgid, births all the time."""
        mine, real = Path('/proc') / str(os.getpid()) / 'stat', procs._proc_read
        births = iter(range(10 ** 6))

        def read(path):
            if path == mine:
                raise PermissionError(13, 'denied')
            return real(path)
        with patch.object(procs, '_proc_read', read), patch.object(procs, '_kernel_pgid', lambda pid: None), \
                patch.object(procs, '_linux_births', lambda: next(births)):
            self.command()

    def test_foreign_name_cut_in_the_middle_of_a_character(self):
        """V4RC15-X07: one more numeric folder in the list of /proc, 14 letters and the byte C3."""
        folder = self.root / '999999999'
        folder.mkdir()
        line = Path('/proc/self/stat').read_bytes()
        (folder / 'stat').write_bytes(b'999999999 (abcdefghijklmn\xc3) ' + line.rpartition(b') ')[2])
        real = Path.iterdir

        def iterdir(path):
            yield from real(path)
            if path == Path('/proc'):
                yield folder
        with patch.object(Path, 'iterdir', iterdir):
            self.command()
            self.assertIs(procs._linux_scan(2 ** 22 + 5), False)

    def test_many_processes_start_and_end(self):
        stop = threading.Event()

        def churn():
            while not stop.is_set():
                subprocess.run([sys.executable, '-I', '-S', '-c', ''], check=False)
        threads = [threading.Thread(target=churn) for _ in range(6)]
        for t in threads:
            t.start()
        try:
            for _ in range(15):
                self.command()
        finally:
            stop.set()
            for t in threads:
                t.join()


@skipUnless(os.name != 'nt', 'POSIX process groups')
class ReadsThatDisagree(Base):
    """Simulated /proc: a partial or contradictory reading is never a proof."""

    def setUp(self):
        super().setUp()
        self.proc = FakeProc(self.root / 'proc', BOOT)
        self.first = {}         # path -> error raised only by its first read
        for target, value in (('_is_darwin', lambda: False), ('_PROC', self.proc.root), ('_proc_read', self.read)):
            p = patch.object(procs, target, value)
            p.start()
            self.addCleanup(p.stop)

    def read(self, path):
        if path in self.first:
            raise self.first.pop(path)
        return path.read_bytes()

    def assertKept(self):
        marker = self.marker({'start_ticks': '555', 'boot_id': BOOT})
        for recover in (False, True):
            self.assertEqual(len(procs.scan_processes(self.registry, recover=recover)), 1)
            self.assertTrue(marker.exists())
        self.assertEqual(self.kills.calls, [])

    def test_stat_cut_at_any_point(self):
        """Verifier: a child of group 42, cut after the first digit, was read as a member of group 4."""
        self.proc.add(47, 42)
        stat = self.proc.root / '47' / 'stat'
        whole = stat.read_bytes()
        for size in range(whole.index(b' 555')):
            with self.subTest(cut=whole[:size]):
                stat.write_bytes(whole[:size])
                self.assertIsNone(procs.group_live(42))
        stat.write_bytes(b'47 (child) S 1 4')
        self.assertKept()

    def test_first_thread_ended_but_others_work(self):
        """State Z with more than one thread: the process is alive."""
        for pid in (42, 47):
            with self.subTest(pid=pid):
                self.proc.add(pid, 42, state='Z')
                stat = self.proc.root / str(pid) / 'stat'
                fields = stat.read_text().split(' ')
                fields[2 + 17] = '3'
                stat.write_text(' '.join(fields))
                self.assertIs(procs.group_live(42), True)
                self.proc.remove(pid)

    def test_fields_that_are_not_numbers(self):
        self.proc.add(47, 4)
        stat = self.proc.root / '47' / 'stat'
        stat.write_bytes(stat.read_bytes().replace(b' 555 ', b' 5x5 '))
        self.assertIsNone(procs.group_live(42))

    def test_leader_missing_only_at_the_first_read(self):
        self.proc.add(42, 42)
        for recover in (False, True):
            with self.subTest(recover=recover):
                self.first[self.proc.root / '42' / 'stat'] = FileNotFoundError(2, 'gone')
                marker = self.marker({'start_ticks': '555', 'boot_id': BOOT})
                with patch.object(procs, '_drain_group', return_value=False) as drain:
                    self.assertEqual(len(procs.scan_processes(self.registry, recover=recover)), 1)
                self.assertTrue(marker.exists())
                # The second read finds our leader, so a recovery ends it instead of forgetting it.
                self.assertEqual(drain.called, recover)

    def test_zombie_leader_is_released(self):
        """Guard: the leader is still listed with its identity, but it has ended."""
        self.proc.add(42, 42, state='Z')
        marker = self.marker({'start_ticks': '555', 'boot_id': BOOT})
        self.assertEqual(procs.scan_processes(self.registry), [])
        self.assertFalse(marker.exists())


@skipUnless(os.name != 'nt', 'POSIX process groups')
class MacGroups(DarwinBase):
    """The list of a group can be old on macOS too: the kernel must say that the group is gone."""

    def test_empty_list_needs_the_answer_of_the_kernel(self):
        self.group = b''
        for answer, expected in ((True, None), (None, None), (False, False)):
            with self.subTest(answer=answer), patch.object(procs, '_kernel_group', lambda pgid: answer), \
                    patch.object(procs, '_simulated', lambda: False):
                self.assertIs(procs.group_live(42), expected)

    def test_live_member(self):
        self.group = kinfo(47)
        with patch.object(procs, '_kernel_group', lambda pgid: True), patch.object(procs, '_simulated', lambda: False):
            self.assertIs(procs.group_live(42), True)

    def test_leader_missing_only_in_the_group(self):
        self.group = b''
        self.leader = kinfo(42, SRUN)
        marker = self.marker(self.ident())
        self.assertEqual(len(procs.scan_processes(self.registry)), 1)
        self.leader = kinfo(42, SZOMB)
        self.assertEqual(procs.scan_processes(self.registry), [])
        self.assertFalse(marker.exists())
