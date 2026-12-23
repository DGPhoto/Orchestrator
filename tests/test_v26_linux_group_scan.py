"""V26 / V4RC13-X03: on Linux a process registry record is never released because a read failed.

The group scan (procs.linux_group_live) skipped every /proc/PID/stat it could not read. When the
unreadable file was the only member of the group, the scan answered "no member" (False), and
_ended released the record before looking at the leader. Now the scan has three outcomes: True
(live member), False (every process read, none is a member; one that disappeared during the scan
is not a member) and None (some stat could not be read or was malformed: no proof of absence).

/proc is a temporary tree (the fixture of test_v21_process_evidence) and killpg is a recorder:
no real process is signalled, nothing is read from the real /proc.
"""
import os
from pathlib import Path
from unittest import skipUnless
from unittest.mock import patch

from test_v21_process_evidence import BOOT, OTHER_BOOT, Base, FakeProc
from helpers import write_json
from orchestrator.core import procs


@skipUnless(os.name != 'nt', 'POSIX process groups')
class LinuxScan(Base):
    def setUp(self):
        super().setUp()
        self.proc = FakeProc(self.root / 'proc', BOOT)
        self.broken = {}
        for target, value in (('_is_darwin', lambda: False), ('_PROC', self.proc.root),
                              ('_proc_read', self.read)):
            p = patch.object(procs, target, value)
            p.start()
            self.addCleanup(p.stop)

    def read(self, path):
        if path in self.broken:
            error = self.broken[path]
            if isinstance(error, str):
                return error
            raise error
        return self.proc.read(path)

    def stat(self, pid):
        return self.proc.root / str(pid) / 'stat'

    def ident(self):
        return {'start_ticks': '555', 'boot_id': BOOT}

    def assertKept(self, marker):
        for recover in (False, True):
            left = procs.scan_processes(self.registry, recover=recover)
            self.assertEqual([r['marker'] for r in left], [marker.name])
            self.assertTrue(marker.exists())
        self.assertEqual(self.kills.calls, [])

    # --- the verifier's proof G ------------------------------------------------------------------

    def test_verifier_proof_g(self):
        """Leader is the only member; its stat becomes unreadable (PermissionError) while
        self/stat and boot_id stay readable. Before: lookup unknown, live False, retained False."""
        self.proc.add(42, 42)
        identity = procs.linux_identity(42)
        self.assertEqual(identity, self.ident())
        rec = {'pid': 42, 'identity': identity, 'containment': 'linux-gated'}
        self.assertIs(procs.group_live(42), True)
        self.assertFalse(procs._ended(rec))
        marker = self.registry / 'owner.json'
        write_json(marker, rec)
        self.broken[self.stat(42)] = PermissionError(13, 'denied')
        self.assertEqual(procs.linux_lookup(42), ('unknown', None))
        self.assertIsNone(procs.group_live(42))
        procs.scan_processes(self.registry, recover=True)
        self.assertTrue(marker.exists())
        self.assertEqual(self.kills.calls, [])

    # --- variants of the same class ------------------------------------------------------------

    def test_only_descendant_unreadable_after_leader_exit(self):
        """Leader certainly gone, the only remaining member (a descendant) cannot be read."""
        self.proc.add(47, 42)
        self.broken[self.stat(47)] = PermissionError(13, 'denied')
        self.assertEqual(procs.linux_lookup(42), ('absent', None))
        self.assertIsNone(procs.group_live(42))
        self.assertKept(self.marker(self.ident()))

    def test_other_read_errors_and_malformed_stat(self):
        cases = [OSError(5, 'I/O error'), UnicodeDecodeError('utf-8', b'\xff', 0, 1, 'bad'),
                 '', '47 (cmd', '47 (cmd) S 1', '47 (cmd) S 1 x 0', '47 (cmd) SS 1 42 0',
                 '47 (cmd) S 1 -42 0']
        for error in cases:
            with self.subTest(error=error):
                self.proc.add(47, 42)
                self.broken = {self.stat(47): error}
                self.assertIsNone(procs.group_live(42))
                self.assertKept(self.marker(self.ident()))

    def test_unreadable_leader_with_readable_unrelated_processes(self):
        self.proc.add(42, 42)
        self.proc.add(90, 90)
        self.broken[self.stat(42)] = PermissionError(13, 'denied')
        self.assertKept(self.marker(self.ident()))

    def test_proc_listing_fails(self):
        self.proc.add(42, 42)
        with patch.object(Path, 'iterdir', side_effect=PermissionError(13, 'denied')):
            self.assertIsNone(procs.group_live(42))
        self.assertIsNone(procs.group_live(0))
        self.assertIsNone(procs.group_live('42'))

    def test_unreadable_leader_never_released_even_if_group_scan_is_empty(self):
        """_ended checks the leader before trusting an empty group (order of the checks)."""
        self.proc.add(42, 42)
        with patch.object(procs, 'group_live', return_value=False), \
                patch.object(procs, 'process_lookup', return_value=('unknown', None)):
            self.assertKept(self.marker(self.ident()))

    # --- guards: positive evidence still releases ----------------------------------------------

    def test_process_that_vanishes_during_the_scan_is_not_a_member(self):
        self.proc.add(47, 42)
        for error in (FileNotFoundError(2, 'gone'), ProcessLookupError(3, 'gone')):
            with self.subTest(error=error):
                self.broken = {self.stat(47): error}
                self.assertIs(procs.group_live(42), False)
        m = self.marker(self.ident())
        self.assertEqual(procs.scan_processes(self.registry, recover=True), [])
        self.assertFalse(m.exists())
        self.assertEqual(self.kills.calls, [])

    def test_group_gone_and_leader_gone_releases(self):
        self.proc.add(90, 90)
        self.proc.add(91, 42, state='Z')  # a zombie owns no files
        m = self.marker(self.ident())
        self.assertIs(procs.group_live(42), False)
        self.assertEqual(procs.scan_processes(self.registry), [])
        self.assertFalse(m.exists())
        self.assertEqual(self.kills.calls, [])

    def test_pid_reused_by_another_group_releases(self):
        self.proc.add(42, 77, start=999)
        m = self.marker(self.ident())
        self.assertEqual(procs.scan_processes(self.registry, recover=True), [])
        self.assertFalse(m.exists())
        self.assertEqual(self.kills.calls, [])

    def test_well_formed_other_boot_still_releases(self):
        self.proc.add(47, 42)
        self.broken[self.stat(47)] = PermissionError(13, 'denied')
        m = self.marker({'start_ticks': '555', 'boot_id': OTHER_BOOT})
        self.assertEqual(procs.scan_processes(self.registry, recover=True), [])
        self.assertFalse(m.exists())

    def test_confirm_ended_refuses_without_proof(self):
        self.proc.add(47, 42)
        self.broken[self.stat(47)] = PermissionError(13, 'denied')
        self.marker(self.ident())
        with patch('orchestrator.core.util.pid_alive', return_value=False):
            with self.assertRaises(procs.ProcessRegistryError):
                procs.confirm_ended(self.registry, 'm.json', self.root / 'archive', 'human', 'checked')
        self.assertTrue((self.registry / 'm.json').exists())
