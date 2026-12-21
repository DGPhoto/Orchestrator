"""V18: macOS (Darwin) process identity and group lifetime, simulated kernel reads.

Every Darwin kernel read goes through procs._darwin_sysctl / _darwin_sysctlbyname;
the tests inject fakes, so they run unchanged on Linux, macOS and Windows.
"""
import ctypes
import errno
import os
import struct
import sys
import tempfile
from pathlib import Path
from unittest import TestCase, skipUnless
from unittest.mock import patch

from helpers import write_json
from orchestrator.core import procs
from orchestrator.core.procs import ProcessRegistryError

BOOT = '0F1E2D3C-4B5A-6978-8796-A5B4C3D2E1F0'
OTHER_BOOT = '11111111-2222-3333-4444-555555555555'
SRUN, SSLEEP, SZOMB = 2, 3, 5


def kinfo(pid, stat=SRUN, sec=1_700_000_000, usec=123456):
    rec = bytearray(procs._KINFO_PROC_SIZE)
    struct.pack_into('<qi', rec, 0, sec, usec)
    struct.pack_into('<b', rec, 36, stat)
    struct.pack_into('<i', rec, 40, pid)
    return bytes(rec)


class FakeKernel:
    """Process table: pid -> dict(pgid, stat, sec, usec). killpg empties a group."""

    def __init__(self, boot=BOOT):
        self.boot = boot
        self.procs = {}
        self.killed = []
        self.fail = False

    def add(self, pid, pgid, stat=SRUN, sec=1_700_000_000, usec=123456):
        self.procs[pid] = dict(pgid=pgid, stat=stat, sec=sec, usec=usec)

    def sysctl(self, mib):
        if self.fail:
            return None
        self.mib = list(mib)
        assert mib[:2] == [1, 14], mib
        if mib[2] == 1:
            p = self.procs.get(mib[3])
            return kinfo(mib[3], p['stat'], p['sec'], p['usec']) if p else b''
        if mib[2] == 2:
            return b''.join(kinfo(pid, p['stat'], p['sec'], p['usec'])
                            for pid, p in self.procs.items() if p['pgid'] == mib[3])
        raise AssertionError(mib)

    def sysctlbyname(self, name):
        assert name == 'kern.bootsessionuuid', name
        return None if self.boot is None else self.boot.encode() + b'\0'

    def killpg(self, pgid, sig):
        self.killed.append(pgid)
        for p in self.procs.values():
            if p['pgid'] == pgid:
                p['stat'] = SZOMB


class DarwinCase(TestCase):
    def setUp(self):
        self.k = FakeKernel()
        for target, value in (('_is_darwin', lambda: True), ('_darwin_sysctl', self.k.sysctl),
                              ('_darwin_sysctlbyname', self.k.sysctlbyname)):
            p = patch.object(procs, target, value)
            p.start()
            self.addCleanup(p.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.registry = self.root / 'processes'
        self.registry.mkdir()

    def kill_patch(self):
        return patch.object(procs.os, 'killpg', self.k.killpg, create=True)


class ParsingTests(DarwinCase):
    def test_identity_from_kinfo_proc(self):
        self.k.add(4321, 4321, sec=1_700_000_123, usec=42)
        self.assertEqual(procs.process_identity(4321),
                         {'start_time': '1700000123.000042', 'boot_session': BOOT})
        self.assertEqual(self.k.mib, [1, 14, 1, 4321])

    def test_missing_process_or_bad_layout_is_unknown(self):
        self.assertIsNone(procs.darwin_identity(999))           # kernel returned nothing
        self.k.add(5, 5)
        bad = [kinfo(5)[:-8], kinfo(6), kinfo(5, stat=9), kinfo(5, usec=1_000_000), kinfo(5, sec=0),
               kinfo(5) + kinfo(5), None]
        for data in bad:
            with self.subTest(size=None if data is None else len(data)), \
                    patch.object(procs, '_darwin_sysctl', lambda mib, d=data: d):
                self.assertIsNone(procs.darwin_identity(5))
        self.assertIsNone(procs.darwin_identity(0))
        self.assertIsNone(procs.darwin_identity('5'))

    def test_boot_session_parsing(self):
        for raw, expected in ((BOOT.encode() + b'\0', BOOT), (BOOT.lower().encode(), BOOT.lower()),
                              (b'', None), (None, None), (b'not a uuid\0', None)):
            with self.subTest(raw=raw), patch.object(procs, '_darwin_sysctlbyname', lambda n, r=raw: r):
                self.assertEqual(procs.darwin_boot_session(), expected)

    def test_identity_needs_boot_session(self):
        self.k.add(77, 77)
        self.k.boot = None
        self.assertIsNone(procs.process_identity(77))

    def test_group_live_with_exited_leader_and_zombies(self):
        self.assertIs(procs.group_live(300), False)                 # empty group
        self.k.add(300, 300, stat=SZOMB)                             # unreaped leader only
        self.assertIs(procs.group_live(300), False)
        self.k.add(301, 300, stat=SSLEEP)                            # live descendant
        self.assertIs(procs.group_live(300), True)
        self.assertEqual(self.k.mib, [1, 14, 2, 300])
        del self.k.procs[300]                                        # leader gone entirely
        self.assertIs(procs.group_live(300), True)
        self.k.fail = True
        self.assertIsNone(procs.group_live(300))                    # unknown, never "ended"
        self.assertIsNone(procs.darwin_group_live(0))

    def test_linux_branch_unchanged(self):
        with patch.object(procs, '_is_darwin', lambda: False), \
                patch.object(procs, 'linux_identity', lambda pid: {'start_ticks': '1', 'boot_id': 'b'}), \
                patch.object(procs, 'linux_group_live', lambda pid: 'linux'):
            self.assertEqual(procs.process_identity(1), {'start_ticks': '1', 'boot_id': 'b'})
            self.assertEqual(procs.group_live(1), 'linux')


class SysctlCallTests(TestCase):
    def test_retries_when_table_grows_and_reports_errors(self):
        calls = []

        def fn(*args):
            buf, size = args[-4], args[-3]._obj
            calls.append(buf is None)
            if buf is None:
                size.value = 648
                return 0
            if len(calls) == 2:
                ctypes.set_errno(errno.ENOMEM)
                return -1
            ctypes.memmove(buf, b'x' * 648, 648)
            size.value = 648
            return 0
        self.assertEqual(procs._darwin_call(fn), b'x' * 648)
        self.assertEqual(calls, [True, False, True, False])

        def empty(*args):
            args[-3]._obj.value = 0
            return 0
        self.assertEqual(procs._darwin_call(empty), b'')

        def denied(*args):
            if args[-4] is None:
                args[-3]._obj.value = 648
                return 0
            ctypes.set_errno(errno.EPERM)
            return -1
        self.assertIsNone(procs._darwin_call(denied))
        self.assertIsNone(procs._darwin_call(lambda *a: -1))


@skipUnless(os.name != 'nt', 'Darwin branch is POSIX-only')
class RecoveryTests(DarwinCase):
    def marker(self, name, pid, identity, owner='T1'):
        write_json(self.registry / name, {'owner': owner, 'pid': pid, 'cwd': str(self.root),
                                          'containment': 'linux-gated', 'identity': identity})
        return self.registry / name

    def ident(self, sec=1_700_000_000, usec=123456, boot=BOOT):
        return {'start_time': f'{sec}.{usec:06d}', 'boot_session': boot}

    def test_reboot_means_recorded_group_is_not_ours(self):
        self.k.add(500, 500)                       # same PID, live, after a reboot
        m = self.marker('a.json', 500, self.ident(boot=OTHER_BOOT))
        with self.kill_patch():
            self.assertEqual(procs.scan_processes(self.registry, recover=True), [])
        self.assertFalse(m.exists())
        self.assertEqual(self.k.killed, [])        # never signalled

    def test_live_group_is_kept_until_recovered(self):
        self.k.add(600, 600)
        m = self.marker('b.json', 600, self.ident())
        with self.kill_patch():
            self.assertEqual([r['marker'] for r in procs.scan_processes(self.registry)], ['b.json'])
            self.assertEqual(self.k.killed, [])
            self.assertEqual(procs.scan_processes(self.registry, recover=True), [])
        self.assertEqual(self.k.killed, [600])
        self.assertFalse(m.exists())

    def test_ended_group_is_released(self):
        self.k.add(610, 610, stat=SZOMB)
        m = self.marker('c.json', 610, self.ident())
        self.assertEqual(procs.scan_processes(self.registry), [])
        self.assertFalse(m.exists())

    def test_reused_pid_is_never_signalled(self):
        self.k.add(700, 700, sec=1_700_000_999)    # different start time: another process
        m = self.marker('d.json', 700, self.ident())
        with self.kill_patch():
            self.assertEqual(len(procs.scan_processes(self.registry, recover=True)), 1)
        self.assertEqual(self.k.killed, [])
        self.assertTrue(m.exists())

    def test_exited_leader_with_live_descendant_stays_unresolved(self):
        self.k.add(801, 800)                       # leader 800 gone, child alive in its group
        m = self.marker('e.json', 800, self.ident())
        with self.kill_patch():
            self.assertEqual(len(procs.scan_processes(self.registry, recover=True)), 1)
            self.assertTrue(m.exists())
            with self.assertRaises(ProcessRegistryError):
                procs.confirm_ended(self.registry, 'e.json', self.root / 'arch', 'human', 'operator check')
        self.assertTrue(m.exists())
        self.assertEqual(self.k.killed, [])

    def test_drain_kills_group_whose_leader_exited(self):
        self.k.add(901, 900)
        with self.kill_patch():
            self.assertTrue(procs._drain_group(900, self.ident(), grace=0, timeout=1))
        self.assertEqual(self.k.killed, [900])

    def test_unknown_evidence_keeps_record(self):
        cases = {'f.json': (920, self.ident(), lambda: setattr(self.k, 'boot', None)),
                 'g.json': (921, {'start_ticks': '1', 'boot_id': 'linux'}, lambda: None),
                 'h.json': (922, self.ident(), lambda: setattr(self.k, 'fail', True))}
        for name, (pid, identity, breakit) in cases.items():
            with self.subTest(name):
                self.k.fail, self.k.boot = False, BOOT
                self.marker(name, pid, identity)          # pid absent from the table
                breakit()
                with self.kill_patch():
                    left = [r['marker'] for r in procs.scan_processes(self.registry, recover=True)]
                self.assertIn(name, left)
                self.assertTrue((self.registry / name).exists())
        self.assertEqual(self.k.killed, [])

    def test_pending_gated_record_recovers(self):
        m = self.marker('p.json', None, None)
        self.assertEqual(procs.scan_processes(self.registry, recover=True), [])
        self.assertFalse(m.exists())


@skipUnless(sys.platform.startswith('linux'), 'real child processes; kernel table simulated from /proc')
class LaunchTests(DarwinCase):
    """The finding: on macOS the engine could not authorise the first tracked subprocess."""

    def setUp(self):
        super().setUp()
        p = patch.object(procs, '_darwin_sysctl', self.proc_backed)
        p.start()
        self.addCleanup(p.stop)

    def proc_backed(self, mib):
        if self.k.fail:
            return None
        if mib[2] == 1:
            ident = procs.linux_identity(mib[3])
            return kinfo(mib[3], sec=1_000 + int(ident['start_ticks'])) if ident else b''
        live = procs.linux_group_live(mib[3])
        return None if live is None else (kinfo(mib[3]) if live else b'')

    def run_child(self, code):
        with procs.process_scope(self.registry, 'T1'):
            return procs.run_process([sys.executable, '-c', code], self.root, self.root / 'logs', 'child', timeout=30)

    def test_first_subprocess_is_authorised_and_cleaned(self):
        flag = self.root / 'ran'
        r = self.run_child(f'import pathlib; pathlib.Path({str(flag)!r}).touch(); print("OK")')
        self.assertEqual((r.returncode, r.stdout.strip()), (0, 'OK'), r.stderr)
        self.assertTrue(flag.exists())
        self.assertEqual(list(self.registry.glob('*.json')), [])

    def test_unverifiable_identity_still_blocks_before_launch(self):
        flag = self.root / 'ran'
        self.k.boot = None
        with self.assertRaises(ProcessRegistryError):
            self.run_child(f'import pathlib; pathlib.Path({str(flag)!r}).touch()')
        self.assertFalse(flag.exists())                  # payload never executed

    def test_background_descendant_is_drained(self):
        pidfile = self.root / 'child.pid'
        r = self.run_child('import subprocess,sys,pathlib; p=subprocess.Popen([sys.executable,"-c","import time;time.sleep(30)"]);'
                           f' pathlib.Path({str(pidfile)!r}).write_text(str(p.pid)); print("DONE")')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(list(self.registry.glob('*.json')), [])
        stat = Path(f'/proc/{int(pidfile.read_text())}/stat')
        if stat.exists():
            self.assertEqual(stat.read_text().rsplit(')', 1)[1].split()[0], 'Z')


@skipUnless(sys.platform == 'darwin', 'native macOS kernel')
class NativeDarwinTests(TestCase):
    def test_own_process_identity_and_group(self):
        ident = procs.process_identity(os.getpid())
        self.assertIsNotNone(ident)
        self.assertEqual(ident, procs.process_identity(os.getpid()))
        self.assertIs(procs.group_live(os.getpgrp()), True)
