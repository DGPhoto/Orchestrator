"""V25 (V4RC13-X01, V4RC12-X09): the installation lock has one holder at a time, and an engine started by
``supervise`` stays protected when the supervisor ends first.

* X01 (review proof G): A gives the lock back, B enters completely, A finishes its exit; B must still
  hold the file that is at the path, so a start (and a third installer) is refused. Also the passage
  among three contenders when B opened the old file before A removed it.
* X09 (review proof S, and the variant that showed the fix was partial): the ``start`` launched by
  ``supervise`` registers a use of its own; after the supervisor alone is ended, the installation is
  refused while that engine runs. Proven in process and with real processes (no real engine, no CLI).

Temporary folders only; real operating-system locks; no clock (the wait is an injected function).
"""
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest.mock import patch

from test_v07_support import installer  # noqa: I001  (sets up the test environment first)
from orchestrator.core import util
from orchestrator.core.util import (INSTALL_GATE, INSTALL_MANIFEST, INSTALL_USE_ENV, InstallationBusy,
                                    InstallationUse, ProcessLock, acquire_stable, installation_users)


def release_removing(lock):
    return util.release_removing(lock)             # looked up when used (absent before V25)

ROOT = Path(__file__).resolve().parents[1]
POSIX = os.name != 'nt'


class Folder(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / 'engine'
        self.root.mkdir()
        (self.root / INSTALL_MANIFEST).write_text('{}', encoding='utf-8')

    def held(self, lock):
        """The file locked by ``lock`` is the one at the path."""
        return os.path.samestat(os.fstat(lock.fd), os.stat(lock.path))


@unittest.skipUnless(POSIX, 'Windows cannot remove a lock file that is open')
class OneHolderAtATime(Folder):
    """X01."""

    def test_review_proof_g(self):
        a = installer.InstallLock(self.root)
        a.__enter__()
        release = a.lock.release
        b = installer.InstallLock(self.root)

        def switch():                                   # A unlocks, B enters completely
            release()
            b.__enter__()
        a.lock.release = switch
        a.__exit__()                                    # ... and A finishes its own exit
        self.addCleanup(b.__exit__)
        self.assertIsNotNone(b.lock)
        self.assertTrue(self.held(b.lock), 'B holds the file that is at the path')
        with self.assertRaises(InstallationBusy):       # an engine start cannot register meanwhile
            InstallationUse(self.root, '/projects/a').acquire()
        with self.assertRaises(installer.Refused) as caught:
            installer.InstallLock(self.root).__enter__()
        self.assertEqual(caught.exception.code, installer.EXIT_BUSY)
        self.assertEqual(installation_users(self.root), [])
        b.__exit__()
        self.assertFalse((self.root / INSTALL_GATE).exists(), 'B removed it while holding it')
        with InstallationUse(self.root, '/projects/a') as use:
            self.assertIsNotNone(use.path)

    def test_three_contenders(self):
        """B opens the file of A before A removes it and locks it after A ended; C comes meanwhile."""
        import fcntl
        path = self.root / INSTALL_GATE
        a = installer.InstallLock(self.root)
        a.__enter__()
        real = ProcessLock.try_acquire
        first = []

        def racing(lock):
            if first:
                return real(lock)
            first.append(1)
            fd = os.open(lock.path, os.O_RDWR | os.O_CREAT)     # B opens A's file
            a.__exit__()                                      # A ends
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)      # B locks the old file
            lock.fd = fd
            return True
        with patch.object(ProcessLock, 'try_acquire', racing):
            b = acquire_stable(path, make_parent=False)
        self.addCleanup(release_removing, b)
        self.assertTrue(self.held(b))
        self.assertIsNone(acquire_stable(path), 'C is refused while B holds')
        with self.assertRaises(InstallationBusy):
            InstallationUse(self.root, '/projects/a').acquire()
        release_removing(b)
        c = acquire_stable(path)
        self.addCleanup(release_removing, c)
        self.assertTrue(self.held(c))

    def test_the_file_of_someone_else_is_never_removed(self):
        path = self.root / INSTALL_GATE
        a = acquire_stable(path)
        path.unlink()                                   # not by the rules, but never remove another one
        other = acquire_stable(path)
        self.addCleanup(release_removing, other)
        release_removing(a)
        self.assertTrue(path.exists())
        self.assertTrue(self.held(other))


class StartOfSupervise(Folder):
    """X09 in process."""

    def use(self, instance, **kw):
        use = InstallationUse(self.root, instance, **kw).acquire()
        self.addCleanup(use.release)
        return use

    def test_engine_keeps_the_installation_when_the_supervisor_ends(self):
        parent = self.use('/projects/external', what='supervise')
        child = self.use('/projects/external', what='start', env={INSTALL_USE_ENV: str(parent.path)})
        parent.release()                                # the supervisor alone was ended
        self.assertIsNotNone(child.path)
        with self.assertRaises(installer.Refused) as caught:
            installer.InstallLock(self.root).__enter__()
        self.assertEqual(caught.exception.code, installer.EXIT_BUSY)
        self.assertIn('/projects/external (process {})'.format(os.getpid()), str(caught.exception))
        child.release()
        with installer.InstallLock(self.root):
            pass

    def test_waits_for_an_installer_about_to_refuse(self):
        parent = self.use('/projects/a', what='supervise')
        gate = ProcessLock(self.root / INSTALL_GATE)
        self.assertTrue(gate.try_acquire())
        waits = []

        def wait(seconds):                              # the installer sees the supervisor and gives up
            waits.append(seconds)
            gate.release()
        child = self.use('/projects/a', what='start', env={INSTALL_USE_ENV: str(parent.path)}, sleep=wait)
        self.assertEqual(len(waits), 1)
        self.assertIsNotNone(child.path)
        self.assertEqual(len(installation_users(self.root)), 2)

    def test_refused_once_the_supervisor_is_gone(self):
        parent = self.use('/projects/a', what='supervise')
        gate = ProcessLock(self.root / INSTALL_GATE)
        self.assertTrue(gate.try_acquire())
        self.addCleanup(gate.release)
        waits = []

        def wait(seconds):                              # the supervisor ends while the gate is held
            waits.append(seconds)
            parent.release()
        child = InstallationUse(self.root, '/projects/a', 'start', env={INSTALL_USE_ENV: str(parent.path)},
                                sleep=wait)
        with self.assertRaises(InstallationBusy):
            child.acquire()
        self.assertEqual(len(waits), 1)
        self.assertIsNone(child.path)

    def test_start_without_a_supervisor_does_not_wait(self):
        gate = ProcessLock(self.root / INSTALL_GATE)
        self.assertTrue(gate.try_acquire())
        self.addCleanup(gate.release)
        with self.assertRaises(InstallationBusy):
            InstallationUse(self.root, '/projects/a', sleep=lambda s: self.fail('no wait')).acquire()

    def test_installation_removed_meanwhile(self):
        """The manifest was there at the first look and is gone once the gate is ours: no use is
        registered in a removed installation."""
        first = []
        real_gate = InstallationUse._gate

        def gate_after_removal(use):
            if not first:
                first.append(1)
                (self.root / INSTALL_MANIFEST).unlink()
            return real_gate(use)
        with patch.object(InstallationUse, '_gate', gate_after_removal):
            with self.assertRaises(InstallationBusy):
                InstallationUse(self.root, '/projects/a').acquire()
        self.assertFalse((self.root / util.INSTALL_USERS).exists())


PARENT = '''
import subprocess, sys
from pathlib import Path
from unittest.mock import patch
from orchestrator import cli
engine, child = Path(sys.argv[1]), sys.argv[2]
def run(a, instance, p):
    # like supervise: launch the engine process, with the environment of this process
    return subprocess.Popen([sys.executable, '-B', child, str(engine), str(instance)]).wait()
with patch.object(cli, 'ENGINE_ROOT', engine), patch.object(cli, '_engine', run):
    sys.exit(cli.main(['--instance', sys.argv[3], 'supervise']))
'''

CHILD = '''
import sys
from pathlib import Path
from unittest.mock import patch
from orchestrator import cli
engine = Path(sys.argv[1])
def run(a, instance, p):
    print('engine running', flush=True)
    sys.stdin.readline()                                # until the test says stop
    return 0
with patch.object(cli, 'ENGINE_ROOT', engine), patch.object(cli, '_engine', run):
    sys.exit(cli.main(['--instance', sys.argv[2], 'start']))
'''


class RealProcesses(Folder):
    """X09 with real processes: the supervisor alone is ended, its engine goes on."""

    def test_update_refused_after_the_supervisor_alone_ended(self):
        scripts = self.root.parent / 'scripts'
        scripts.mkdir()
        (scripts / 'parent.py').write_text(textwrap.dedent(PARENT), encoding='utf-8')
        (scripts / 'child.py').write_text(textwrap.dedent(CHILD), encoding='utf-8')
        project = self.root.parent / 'external'
        project.mkdir()
        env = {k: v for k, v in os.environ.items() if k not in (INSTALL_USE_ENV, 'ORCH_INSTANCE')}
        env['PYTHONPATH'] = str(ROOT)
        env['PYTHONDONTWRITEBYTECODE'] = '1'
        sup = subprocess.Popen([sys.executable, '-B', str(scripts / 'parent.py'), str(self.root),
                                str(scripts / 'child.py'), str(project)],
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE, cwd=str(self.root.parent),
                               env=env, text=True)
        self.addCleanup(sup.stdout.close)
        try:
            self.assertEqual(sup.stdout.readline().strip(), 'engine running')
            self.assertEqual(sorted(u['what'] for u in installation_users(self.root, remove_stale=False)),
                             ['start', 'supervise'])
            sup.kill()                                  # the supervisor alone
            sup.wait()
            users = installation_users(self.root)
            self.assertEqual([(u['what'], u['instance']) for u in users], [('start', str(project))])
            with self.assertRaises(installer.Refused) as caught:
                installer.InstallLock(self.root).__enter__()
            self.assertEqual(caught.exception.code, installer.EXIT_BUSY)
            self.assertIn(str(project), str(caught.exception))
        finally:
            if sup.poll() is None:
                sup.kill()
                sup.wait()
            sup.stdin.write('stop\n')                   # the engine reads the same input
            sup.stdin.close()
            self.assertEqual(sup.stdout.read(), '')     # it ends: its end of the output closes
        with installer.InstallLock(self.root):
            self.assertEqual(installation_users(self.root), [])


if __name__ == '__main__':
    unittest.main()
