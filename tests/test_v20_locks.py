"""V20 (X09 complete, and icons asked on a fresh installation).

* X09: every engine start (``ork start``, ``start``, ``supervise``, any ``--instance``, also a project the
  installation cannot know) holds a shared use of the installation it runs from; several projects share it
  (V14); install, update and removal take the installation lock exclusively, refuse while any use is
  held and say who holds it; no engine can start while they run.
* Icons: a fresh installation asks ``[Y/n]`` (Enter accepts, end of input or no adds none), the answer is
  kept for updates; --yes and --no-shortcuts still work.

Temporary folders only; nothing is run (recorded executor, fake processes); locks are the real ones.
"""
import os
import unittest
from unittest.mock import patch

from test_v20_data import Base, installer  # noqa: I001  (sets up the test environment first)
from test_v03_support import V03Case
from orchestrator import cli
from orchestrator.core import util
from orchestrator.core.util import (INSTALL_GATE, INSTALL_USE_ENV, INSTALL_USERS, InstallationBusy,
                                    InstallationUse, ProcessLock, installation_users)
from orchestrator.ui import commands


class Uses(unittest.TestCase):
    """The shared use itself."""

    def setUp(self):
        import tempfile
        from pathlib import Path
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / 'engine'
        self.root.mkdir()
        (self.root / util.INSTALL_MANIFEST).write_text('{}', encoding='utf-8')

    def use(self, instance, **kw):
        use = InstallationUse(self.root, instance, **kw).acquire()
        self.addCleanup(use.release)
        return use

    def test_several_projects_share_the_installation(self):
        self.use('/projects/a', what='supervise')
        self.use('/projects/b', what='start')
        users = installation_users(self.root)
        self.assertEqual(sorted(u['instance'] for u in users), ['/projects/a', '/projects/b'])
        self.assertTrue(all(u['pid'] == os.getpid() for u in users))

    def test_no_start_while_the_installation_lock_is_held(self):
        gate = ProcessLock(self.root / INSTALL_GATE)
        self.assertTrue(gate.try_acquire())
        try:
            with self.assertRaises(InstallationBusy) as caught:
                InstallationUse(self.root, '/projects/a').acquire()
            self.assertIn('being installed, updated or removed', str(caught.exception))
        finally:
            gate.release()
        self.assertEqual(installation_users(self.root), [])

    def test_release_leaves_nothing_and_stale_files_are_cleaned(self):
        use = InstallationUse(self.root, '/projects/a').acquire()
        use.release()
        self.assertFalse((self.root / INSTALL_USERS).exists() and any((self.root / INSTALL_USERS).iterdir()))
        # An engine that ended without cleaning up (its lock is gone with the process).
        folder = self.root / INSTALL_USERS
        folder.mkdir(exist_ok=True)
        (folder / '1-dead.lock').write_text('', encoding='utf-8')
        (folder / '1-dead.json').write_text('{"pid": 1}', encoding='utf-8')
        self.assertEqual(installation_users(self.root), [])
        self.assertFalse(folder.exists())

    def test_not_an_installation_does_nothing(self):
        (self.root / util.INSTALL_MANIFEST).unlink()
        use = self.use('/projects/a')
        self.assertIsNone(use.path)
        self.assertFalse((self.root / INSTALL_USERS).exists())

    def test_start_launched_by_supervise_uses_the_supervisor_one(self):
        # V25 (V4RC12-X09): the start launched by supervise registers a use of its own as well, so that it
        # stays protected if the supervisor ends first (it used to rely on the supervisor's use only).
        parent = self.use('/projects/a', what='supervise')
        child = self.use('/projects/a', what='start', env={INSTALL_USE_ENV: str(parent.path)})
        self.assertIsNotNone(child.path)
        self.assertEqual(sorted(u['what'] for u in installation_users(self.root)), ['start', 'supervise'])
        # A value that is not a live use of this installation is ignored.
        other = self.use('/projects/a', env={INSTALL_USE_ENV: str(self.root / 'elsewhere.lock')})
        self.assertIsNotNone(other.path)

    @unittest.skipIf(os.name == 'nt', 'Windows cannot remove an open file')
    def test_lock_file_removed_meanwhile_is_not_trusted(self):
        path = self.root / INSTALL_GATE
        real = ProcessLock.try_acquire
        calls = []

        def racing(lock):
            ok = real(lock)
            if not calls:                       # the previous holder removes the file right now
                calls.append(1)
                path.unlink()
            return ok
        with patch.object(ProcessLock, 'try_acquire', racing):
            lock = util.acquire_stable(path)
        self.addCleanup(lock.release)
        self.assertEqual(os.stat(path).st_ino, os.fstat(lock.fd).st_ino)


class InstallerSeesEveryEngine(Base):
    """The review case: an engine of a project the installation cannot know (not in instances/, not the
    default project, not in ORCH_INSTANCE)."""

    def check(self, action):
        self.first_install()
        external = self.project(self.root / 'external')
        use = InstallationUse(self.target, external, 'supervise').acquire()
        try:
            self.assertEqual(action(), installer.EXIT_BUSY, self.text)
            self.assertIn(f'Orchestrator is running from {self.target} for: {external} (process {os.getpid()})',
                          self.text)
            self.assertIn('ork stop', self.text)
        finally:
            use.release()
        self.assertEqual(self.engine_version(), '4.0.0-test')
        self.assertEqual(self.ex.calls, [])
        self.assertFalse((self.target / installer.INSTALL_LOCK).exists())

    def test_update_refused(self):
        self.check(self.update)
        self.assertEqual(self.update(), 0, self.text)
        self.assertEqual(self.engine_version(), '4.0.1-test')
        self.assertFalse((self.target / INSTALL_USERS).exists())

    def test_removal_refused(self):
        self.check(self.uninstall)
        self.assertEqual(self.uninstall(), 0, self.text)
        self.assertFalse(self.target.exists())

    def test_engine_cannot_start_during_the_installation(self):
        self.first_install()
        seen = []

        def during(argv):
            if 'doctor' in argv:
                try:
                    InstallationUse(self.target, self.root / 'external').acquire().release()
                    seen.append('started')
                except InstallationBusy:
                    seen.append('refused')
            return 0
        self.ex.result = during
        self.assertEqual(self.update(), 0, self.text)
        self.assertEqual(seen, ['started'], 'the final check runs after the files are in place')
        # While the files change the lock is held: an engine start in between is refused.
        held = []
        real = installer.copy_engine

        def copying(*args):
            try:
                InstallationUse(self.target, self.root / 'external').acquire().release()
                held.append(False)
            except InstallationBusy:
                held.append(True)
            return real(*args)
        with patch.object(installer, 'copy_engine', copying):
            self.assertEqual(self.update(), 0, self.text)
        self.assertEqual(held, [True])


class EngineStartsHoldAUse(V03Case):
    """``ork start`` while launching, ``start`` and ``supervise`` for their whole life."""

    def setUp(self):
        super().setUp()
        self.engine = self.root / 'engine'
        self.engine.mkdir()
        (self.engine / util.INSTALL_MANIFEST).write_text('{}', encoding='utf-8')

    def test_ork_start_refused_during_an_installation(self):
        gate = ProcessLock(self.engine / INSTALL_GATE)
        self.assertTrue(gate.try_acquire())
        self.addCleanup(gate.release)
        self.assertEqual(self.ork('start'), commands.EXIT_BUSY)
        self.assertEqual(self.popen_calls, [])
        self.assertIn('being installed, updated or removed', self.text)
        # The start lock of the project was given back.
        guard = ProcessLock(self.instance / 'state' / 'launcher.lock')
        self.assertTrue(guard.try_acquire())
        guard.release()

    def test_ork_start_holds_a_use_while_launching(self):
        seen = []

        def hook():
            if self.popen_calls and not seen:
                seen.append(installation_users(self.engine))
                self.write_state('heartbeat.json', {'epoch': self.clock.now()})
        self.clock.hooks.append(hook)
        self.assertEqual(self.ork('start', '--no-log-window'), 0, self.text)
        self.assertEqual([u['instance'] for u in seen[0]], [str(self.instance)])
        self.assertEqual(installation_users(self.engine), [], 'the engine holds its own from then on')

    def run_cli(self, command):
        seen = {}

        def engine(a, instance, p):
            seen['users'] = installation_users(self.engine)
            seen['env'] = os.environ.get(INSTALL_USE_ENV)
            return 0
        before = os.environ.get(INSTALL_USE_ENV)
        with patch.object(cli, 'ENGINE_ROOT', self.engine), patch.object(cli, '_engine', engine):
            code = cli.main(['--instance', str(self.instance), command])
        self.assertEqual(os.environ.get(INSTALL_USE_ENV), before)
        return code, seen

    def test_supervise_holds_a_use_and_passes_it_to_its_starts(self):
        code, seen = self.run_cli('supervise')
        self.assertEqual(code, 0)
        self.assertEqual([(u['instance'], u['what']) for u in seen['users']], [(str(self.instance), 'supervise')])
        self.assertTrue(seen['env'].startswith(str(self.engine / INSTALL_USERS)))
        self.assertEqual(installation_users(self.engine), [])

    def test_start_holds_a_use(self):
        code, seen = self.run_cli('start')
        self.assertEqual(code, 0)
        self.assertEqual([(u['instance'], u['what']) for u in seen['users']], [(str(self.instance), 'start')])

    def test_start_and_supervise_refused_during_an_installation(self):
        gate = ProcessLock(self.engine / INSTALL_GATE)
        self.assertTrue(gate.try_acquire())
        self.addCleanup(gate.release)
        for command in ('start', 'supervise'):
            code, seen = self.run_cli(command)
            self.assertEqual(code, 3)
            self.assertEqual(seen, {})


class IconsAreAsked(Base):
    def setUp(self):
        super().setUp()
        (self.home / 'Desktop').mkdir()
        self.icon = self.home / 'Desktop' / 'orchestrator.desktop'

    def icon_prompts(self):
        return [p for p in self.prompts if 'icon' in p]

    def test_enter_accepts_the_icons(self):
        self.answers = ['', 'n', 'n']                          # icons: Enter, PATH: no, first project: no
        self.assertEqual(self.install('--target', str(self.target)), 0, self.text)
        self.assertEqual(self.icon_prompts(), ['Add an Orchestrator icon to your desktop and menu? [Y/n] '])
        self.assertTrue(self.icon.is_file())
        self.assertTrue(self.manifest()['shortcuts_wanted'])

    def test_no_and_end_of_input_add_no_icon(self):
        for answers in (['n'], []):
            self.answers = list(answers)
            self.assertEqual(self.install('--target', str(self.target)), 0, self.text)
            self.assertFalse(self.icon.exists())
            self.assertEqual(self.manifest()['shortcuts'], [])
            self.assertFalse(self.manifest()['shortcuts_wanted'])
            self.assertEqual(self.install('--uninstall', '--yes', '--target', str(self.target)), 0, self.text)

    def test_wrong_answer_asks_again(self):
        self.answers = ['maybe', 'n']
        self.assertEqual(self.install('--target', str(self.target)), 0, self.text)
        self.assertEqual(len(self.icon_prompts()), 2)
        self.assertFalse(self.icon.exists())

    def test_update_keeps_the_answer(self):
        self.answers = ['n', 'n', 'n']
        self.assertEqual(self.install('--target', str(self.target)), 0, self.text)
        self.prompts.clear()
        self.new = self.make_release(self.root / 'download2', '4.0.1-test')
        self.answers = ['n']
        self.assertEqual(self.update(yes=False), 0, self.text)
        self.assertEqual(self.icon_prompts(), [])
        self.assertFalse(self.icon.exists())
        self.assertEqual(self.update(), 0, self.text)          # --yes does not overrule the earlier no
        self.assertFalse(self.icon.exists())

    def test_yes_option_and_no_shortcuts_option(self):
        self.assertEqual(self.install('--yes', '--target', str(self.target)), 0, self.text)
        self.assertTrue(self.icon.is_file())
        self.assertIn('Add an Orchestrator icon to your desktop and menu? [Y/n] yes (--yes)', self.text)
        self.assertEqual(self.install('--uninstall', '--yes', '--target', str(self.target)), 0, self.text)
        self.assertEqual(self.install('--yes', '--no-shortcuts', '--target', str(self.target)), 0, self.text)
        self.assertFalse(self.icon.exists())

    def test_manifest_of_the_previous_version_keeps_its_icons(self):
        self.assertEqual(self.install('--yes', '--target', str(self.target)), 0, self.text)
        manifest = self.manifest()
        del manifest['shortcuts_wanted']
        installer.write_manifest(self.target, manifest)
        self.new = self.make_release(self.root / 'download2', '4.0.1-test')
        self.prompts.clear()
        self.answers = ['n']
        self.assertEqual(self.update(yes=False), 0, self.text)
        self.assertEqual(self.icon_prompts(), [])
        self.assertTrue(self.icon.is_file())


if __name__ == '__main__':
    unittest.main()
