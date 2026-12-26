"""V21 (V4RC12-X13, X14): a process registry record is released only with proof.

X13: a malformed boot identifier (current or persisted) is not proof of a reboot.
X14: a failed read of the group leader is not proof that the leader is gone.

Every kernel read is injected (Darwin sysctl, Linux /proc files), so the tests
run unchanged on Linux, macOS and Windows. killpg is always a recorder.
"""
import os
import struct
import tempfile
from pathlib import Path
from unittest import TestCase, skipUnless
from unittest.mock import patch

from helpers import write_json
from orchestrator.core import procs

BOOT = '0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0'
OTHER_BOOT = '11111111-2222-3333-4444-555555555555'
SRUN, SZOMB = 2, 5


def kinfo(pid, stat=SRUN, sec=1_700_000_000, usec=123456):
    rec = bytearray(procs._KINFO_PROC_SIZE)
    struct.pack_into('<qi', rec, 0, sec, usec)
    struct.pack_into('<b', rec, 36, stat)
    struct.pack_into('<i', rec, 40, pid)
    return bytes(rec)


class Kills:
    def __init__(self):
        self.calls = []

    def __call__(self, pgid, sig):
        self.calls.append(pgid)


class Base(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.registry = self.root / 'processes'
        self.registry.mkdir()
        self.kills = Kills()
        p = patch.object(procs.os, 'killpg', self.kills, create=True)
        p.start()
        self.addCleanup(p.stop)

    def marker(self, identity, pid=42, name='m.json'):
        write_json(self.registry / name, {'owner': 'T1', 'pid': pid, 'cwd': str(self.root),
                                          'containment': 'linux-gated', 'identity': identity})
        return self.registry / name


# --- Darwin -------------------------------------------------------------------

class DarwinBase(Base):
    """Group 42: leader 42 (as recorded) plus a live descendant 47."""

    def setUp(self):
        super().setUp()
        self.boot = BOOT.encode() + b'\0'
        self.leader = kinfo(42)
        self.group = kinfo(42) + kinfo(47)
        for target, value in (('_is_darwin', lambda: True), ('_darwin_sysctl', self.sysctl),
                              ('_darwin_sysctlbyname', lambda name: self.boot)):
            p = patch.object(procs, target, value)
            p.start()
            self.addCleanup(p.stop)

    def sysctl(self, mib):
        if mib[2] == procs._KERN_PROC_PID:
            return self.leader() if callable(self.leader) else self.leader
        if self.kills.calls:
            return b''      # a signal really empties the group
        return self.group

    def ident(self, **over):
        return dict({'start_time': '1700000000.123456', 'boot_session': BOOT}, **over)


@skipUnless(os.name != 'nt', 'POSIX process groups')
class DarwinBootEvidence(DarwinBase):
    """X13: only a well-formed, different boot session proves a reboot."""

    def test_malformed_current_boot_session_keeps_live_group(self):
        for raw in (b'-' * 36 + b'\0', b'0' * 32 + b'\0', b'0F1E2D3C4B5A69788796A5B4C3D2E1F0\0',
                    b'0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0-\0', b'{0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0}\0',
                    b'00000000-0000-0000-0000-000000000000\0', b'0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1g0\0'):
            with self.subTest(raw=raw):
                self.boot = raw
                self.assertIsNone(procs.darwin_boot_session())
                m = self.marker(self.ident())
                for recover in (False, True):
                    left = procs.scan_processes(self.registry, recover=recover)
                    self.assertEqual([r['marker'] for r in left], ['m.json'])
                    self.assertTrue(m.exists())
        self.assertEqual(self.kills.calls, [])

    def test_malformed_persisted_identity_keeps_live_group(self):
        bad = [self.ident(boot_session=''), self.ident(boot_session='-' * 36),
               self.ident(boot_session='not-a-uuid'), self.ident(boot_session=BOOT + ' '),
               self.ident(boot_session='00000000-0000-0000-0000-000000000000'),
               self.ident(boot_session=None), self.ident(boot_session=7),
               self.ident(start_time=''), self.ident(start_time='0.000000'),
               self.ident(start_time='1700000000'), self.ident(start_time='1700000000.1234567'),
               self.ident(start_time='-1.000000'), self.ident(start_time=1700000000.123456),
               {'boot_session': OTHER_BOOT}, {'start_time': '1700000000.123456'},
               {'start_ticks': '1', 'boot_id': OTHER_BOOT}, ['x'], 'identity']
        for identity in bad:
            with self.subTest(identity=identity):
                m = self.marker(identity)
                for recover in (False, True):
                    left = procs.scan_processes(self.registry, recover=recover)
                    self.assertEqual([r['marker'] for r in left], ['m.json'])
                    self.assertTrue(m.exists())
        self.assertEqual(self.kills.calls, [])

    def test_well_formed_different_boot_still_releases_without_signal(self):
        m = self.marker(self.ident(boot_session=OTHER_BOOT))
        self.assertEqual(procs.scan_processes(self.registry, recover=True), [])
        self.assertFalse(m.exists())
        self.assertEqual(self.kills.calls, [])

    def test_case_of_the_uuid_is_not_a_difference(self):
        self.boot = BOOT.upper().encode() + b'\0'
        m = self.marker(self.ident())
        self.assertEqual(len(procs.scan_processes(self.registry)), 1)
        self.assertTrue(m.exists())

    def test_malformed_identity_is_never_created(self):
        self.boot = b'-' * 36 + b'\0'
        self.assertIsNone(procs.process_identity(42))


@skipUnless(os.name != 'nt', 'POSIX process groups')
class DarwinLeaderReadError(DarwinBase):
    """X14: an unreadable leader is unknown, not gone: no signal, record kept."""

    def test_recovery_second_leader_read_fails(self):
        for i, failure in enumerate((None, b'bad', kinfo(43), kinfo(42) * 2)):
            with self.subTest(case=i):
                reads = iter([kinfo(42), failure])
                self.leader = lambda: next(reads)
                m = self.marker(self.ident())
                left = procs.scan_processes(self.registry, recover=True)
                self.assertEqual([r['marker'] for r in left], ['m.json'])
                self.assertTrue(m.exists())
        self.assertEqual(self.kills.calls, [])

    def test_recovery_boot_session_unreadable_during_drain(self):
        # Valid for the boot check and the recovery match, unreadable inside the drain.
        reads = iter([BOOT.encode() + b'\0'] * 2 + [None] * 10)
        with patch.object(procs, '_darwin_sysctlbyname', lambda name: next(reads)):
            m = self.marker(self.ident())
            left = procs.scan_processes(self.registry, recover=True)
        self.assertEqual([r['marker'] for r in left], ['m.json'])
        self.assertTrue(m.exists())
        self.assertEqual(self.kills.calls, [])

    def test_drain_with_unreadable_leader_never_signals(self):
        self.leader = None
        self.assertFalse(procs._drain_group(42, self.ident(), grace=0, timeout=0))
        self.assertEqual(self.kills.calls, [])

    def test_leader_certainly_gone_still_drains_the_group(self):
        self.leader = b''                     # kernel: no such process
        self.assertTrue(procs._drain_group(42, self.ident(), grace=0, timeout=0))
        self.assertEqual(self.kills.calls, [42])

    def test_matching_leader_is_recovered(self):
        m = self.marker(self.ident())
        self.assertEqual(procs.scan_processes(self.registry, recover=True), [])
        self.assertFalse(m.exists())
        self.assertEqual(self.kills.calls, [42])

    def test_lookup_states(self):
        self.leader = b''
        self.assertEqual(procs.process_lookup(42), ('absent', None))
        self.leader = None
        self.assertEqual(procs.process_lookup(42), ('unknown', None))
        self.leader = kinfo(42)
        self.assertEqual(procs.process_lookup(42), ('present', self.ident()))
        self.boot = None
        self.assertEqual(procs.process_lookup(42), ('unknown', None))
        self.assertEqual(procs.process_lookup(0), ('unknown', None))
        self.assertEqual(procs.process_lookup(True), ('unknown', None))


@skipUnless(os.name != 'nt', 'POSIX process groups')
class VerifierScenarioC(Base):
    """The independent verifier's Darwin script C, step by step (mock kernel and killpg)."""

    def test_script_c(self):
        from unittest import mock
        reg_marker = self.registry / 'owner.json'
        boot = b'01234567-aaaa-bbbb-cccc-123456789012'
        fail = []
        with patch.object(procs, '_is_darwin', lambda: True), \
                patch.object(procs, '_darwin_sysctlbyname', return_value=boot + b'\0') as sysboot, \
                patch.object(procs, '_darwin_sysctl', return_value=kinfo(42, sec=1730000000, usec=1234)) as read, \
                patch.object(procs.os, 'killpg', create=True) as kill:
            raw = lambda pid, stat=SRUN: kinfo(pid, stat, sec=1730000000, usec=1234)  # noqa: E731
            ident = procs.process_identity(42)
            self.assertEqual(ident['start_time'], '1730000000.001234')
            rec = dict(pid=42, identity=ident, containment='linux-gated')
            for label, value, retained in [('missing', None, True), ('short', b'bad', True),
                                           ('new boot', b'11234567-aaaa-bbbb-cccc-123456789012', False),
                                           ('invalid', b'-' * 36, True)]:
                read.side_effect = lambda mib: raw(47) if mib[2] == 2 else raw(42)
                sysboot.return_value = value
                write_json(reg_marker, rec)
                procs.scan_processes(self.registry)
                if reg_marker.exists() != retained:
                    fail.append(label)
            sysboot.return_value = boot
            write_json(reg_marker, dict(rec, identity=dict(ident, boot_session='')))
            procs.scan_processes(self.registry)
            if not reg_marker.exists():
                fail.append('empty stored boot')
            read.side_effect = lambda mib: raw(47) if mib[2] == 2 and not kill.called else (None if mib[2] == 1 else b'')
            procs._drain_group(42, ident, grace=0)
            if kill.called:
                fail.append('signal unknown')
            kill.reset_mock()
            pidreads = iter([raw(42), None])
            read.side_effect = lambda mib: (raw(47) if not kill.called else b'') if mib[2] == 2 else next(pidreads)
            write_json(reg_marker, rec)
            procs.scan_processes(self.registry, recover=True)
            if kill.called:
                fail.append('recovery signal')
            if not reg_marker.exists():
                fail.append('recovery released')
            self.assertIsInstance(kill, mock.MagicMock)
        self.assertEqual(fail, [])


# --- Linux (/proc simulated through a temporary tree) ---------------------------

class FakeProc:
    """Minimal /proc: self/stat, sys/kernel/random/boot_id, <pid>/stat."""

    def __init__(self, root, boot):
        self.root = root
        (root / 'self').mkdir(parents=True)
        (root / 'self' / 'stat').write_text('1 (x) S 0')
        (root / 'sys/kernel/random').mkdir(parents=True)
        self.set_boot(boot)
        self.unreadable = set()

    def set_boot(self, boot):
        (self.root / 'sys/kernel/random/boot_id').write_text(boot + '\n')

    def add(self, pid, pgid, state='S', start=555):
        d = self.root / str(pid)
        d.mkdir(exist_ok=True)
        fields = [state, '1', str(pgid)] + ['0'] * 16 + [str(start)]
        (d / 'stat').write_text(f'{pid} (cmd) ' + ' '.join(fields) + ' 0 0\n')

    def remove(self, pid):
        (self.root / str(pid) / 'stat').unlink()
        (self.root / str(pid)).rmdir()

    def read(self, path):
        if path in {self.root / str(p) / 'stat' for p in self.unreadable}:
            raise PermissionError(13, 'denied', str(path))
        return path.read_text()


@skipUnless(os.name != 'nt', 'POSIX process groups')
class LinuxBase(Base):
    def setUp(self):
        super().setUp()
        self.proc = FakeProc(self.root / 'proc', BOOT)
        self.proc.add(42, 42)
        self.proc.add(47, 42)
        for target, value in (('_is_darwin', lambda: False), ('_PROC', self.proc.root),
                              ('_proc_read', self.proc.read)):
            p = patch.object(procs, target, value)
            p.start()
            self.addCleanup(p.stop)

        def killpg(pgid, sig):
            self.kills.calls.append(pgid)
            for d in list(self.proc.root.iterdir()):
                if d.name.isdigit():
                    self.proc.add(int(d.name), pgid, state='Z')
        p = patch.object(procs.os, 'killpg', killpg, create=True)
        p.start()
        self.addCleanup(p.stop)

    def ident(self, **over):
        return dict({'start_ticks': '555', 'boot_id': BOOT}, **over)


class LinuxBootEvidence(LinuxBase):
    def test_fixture_reads_the_fake_tree(self):
        self.assertEqual(procs.process_identity(42), self.ident())
        self.assertIs(procs.group_live(42), True)

    def test_malformed_current_boot_id_keeps_live_group(self):
        for boot in ('-' * 36, '', 'garbage', '00000000-0000-0000-0000-000000000000'):
            with self.subTest(boot=boot):
                self.proc.set_boot(boot)
                m = self.marker(self.ident())
                for recover in (False, True):
                    left = procs.scan_processes(self.registry, recover=recover)
                    self.assertEqual([r['marker'] for r in left], ['m.json'])
                    self.assertTrue(m.exists())
                self.assertIsNone(procs.process_identity(42))
        self.assertEqual(self.kills.calls, [])

    def test_malformed_persisted_identity_keeps_live_group(self):
        for identity in (self.ident(boot_id=''), self.ident(boot_id='-' * 36), self.ident(boot_id=None),
                         self.ident(start_ticks=''), self.ident(start_ticks='x'), self.ident(start_ticks=555),
                         {'boot_id': OTHER_BOOT}, {'start_time': '1.000000', 'boot_session': OTHER_BOOT},
                         'identity'):
            with self.subTest(identity=identity):
                m = self.marker(identity)
                for recover in (False, True):
                    left = procs.scan_processes(self.registry, recover=recover)
                    self.assertEqual([r['marker'] for r in left], ['m.json'])
                    self.assertTrue(m.exists())
        self.assertEqual(self.kills.calls, [])

    def test_well_formed_different_boot_releases_without_signal(self):
        m = self.marker(self.ident(boot_id=OTHER_BOOT))
        self.assertEqual(procs.scan_processes(self.registry, recover=True), [])
        self.assertFalse(m.exists())
        self.assertEqual(self.kills.calls, [])

    def test_record_written_by_previous_version_still_recovers(self):
        m = self.marker({'start_ticks': '555', 'boot_id': BOOT})
        self.assertEqual(procs.scan_processes(self.registry, recover=True), [])
        self.assertFalse(m.exists())
        self.assertEqual(self.kills.calls, [42])


class LinuxLeaderReadError(LinuxBase):
    def test_recovery_second_leader_read_fails(self):
        real = procs.process_lookup
        calls = []

        def lookup(pid):
            calls.append(pid)
            if len(calls) == 1:
                return real(pid)
            self.proc.unreadable.add(42)
            return real(pid)
        with patch.object(procs, 'process_lookup', lookup):
            m = self.marker(self.ident())
            left = procs.scan_processes(self.registry, recover=True)
        self.assertGreaterEqual(len(calls), 2)
        self.assertEqual([r['marker'] for r in left], ['m.json'])
        self.assertTrue(m.exists())
        self.assertEqual(self.kills.calls, [])

    def test_drain_with_unreadable_leader_never_signals(self):
        self.proc.unreadable.add(42)
        self.assertEqual(procs.process_lookup(42), ('unknown', None))
        self.assertFalse(procs._drain_group(42, self.ident(), grace=0, timeout=0))
        self.assertEqual(self.kills.calls, [])

    def test_drain_without_proc_never_signals(self):
        (self.proc.root / 'self' / 'stat').unlink()
        self.assertEqual(procs.process_lookup(42), ('unknown', None))

    def test_leader_certainly_gone_still_drains_the_group(self):
        self.proc.remove(42)
        self.assertEqual(procs.process_lookup(42), ('absent', None))
        self.assertTrue(procs._drain_group(42, self.ident(), grace=0, timeout=0))
        self.assertEqual(self.kills.calls, [42])

    def test_malformed_stat_is_unknown(self):
        (self.proc.root / '42' / 'stat').write_text('42 (cmd) S 1')
        self.assertEqual(procs.process_lookup(42), ('unknown', None))
        self.assertFalse(procs._drain_group(42, self.ident(), grace=0, timeout=0))
        self.assertEqual(self.kills.calls, [])
