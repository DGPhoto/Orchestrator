"""V25 (V4RC13-X02): a removal (or a second installation) cannot run between the steps of an
installation, and an installation cannot run between the steps of a removal.

The review's proof F: install, create instances/, call the removal at the start of finish_install during
the update, then run the real finish_install. On Linux, macOS and Windows (simulated), with and without the
instances/ folder; also the first creation of the folder and a removal interrupted at its last writes.

Simulated computers; temporary folders only; nothing is run (recorded executor); real locks.
"""
import unittest
from unittest.mock import patch

from test_v20_data import Base, installer  # noqa: I001  (sets up the test environment first)

PLATFORMS = ('linux', 'darwin', 'win32')


class Interleaving(Base):
    def use_platform(self, platform):
        self.platform = platform
        if platform == 'win32':
            self.which_map.update(powershell='powershell.exe')

    def launcher(self):
        return self.target / ('ork.cmd' if self.platform == 'win32' else 'ork')

    def inside(self, name, action):
        """Run ``action`` when the installation reaches ``installer.<name>``, then the real step."""
        seen = []
        real = getattr(installer, name)

        def step(*args, **kw):
            if not seen:
                seen.append(action())
            return real(*args, **kw)
        return patch.object(installer, name, step), seen

    def check_update(self, platform, instances):
        self.use_platform(platform)
        self.first_install()
        if instances:
            (self.target / 'instances').mkdir()
        patcher, seen = self.inside('finish_install', self.uninstall)
        with patcher:
            code = self.update()
        self.assertEqual(seen, [installer.EXIT_BUSY], 'the removal is refused while the update runs')
        self.assertEqual(code, 0, self.text)
        self.assertTrue((self.target / installer.MANIFEST).is_file())
        self.assertTrue(self.launcher().is_file())
        self.assertTrue((self.target / 'orchestrator' / '__init__.py').is_file())
        self.assertEqual(self.engine_version(), '4.0.1-test')
        self.assertEqual(self.settings(platform).get('engine_dir'), str(self.target))
        # Afterwards the removal works and leaves nothing of the installation.
        self.assertEqual(self.uninstall(), 0, self.text)
        self.assertFalse((self.target / installer.MANIFEST).exists())
        self.assertFalse(self.launcher().exists())

    def test_review_proof_f(self):
        for platform in PLATFORMS:
            for instances in (True, False):
                with self.subTest(platform=platform, instances=instances):
                    self.setUp()
                    self.check_update(platform, instances)

    def test_first_creation_of_the_folder(self):
        """Two first installations in the same new folder: the second one is refused."""
        for platform in PLATFORMS:
            with self.subTest(platform=platform):
                self.setUp()
                self.use_platform(platform)
                (self.home / 'Desktop').mkdir()
                self.assertFalse(self.target.exists())
                second = lambda: self.install('--yes', '--target', str(self.target))  # noqa: E731
                patcher, seen = self.inside('install_files', second)
                with patcher:
                    code = self.install('--yes', '--target', str(self.target))
                self.assertEqual(seen, [installer.EXIT_BUSY])
                self.assertEqual(code, 0, self.text)
                self.assertEqual(self.engine_version(), '4.0.0-test')
                self.assertTrue(self.launcher().is_file())

    def test_removal_inside_the_first_installation(self):
        for platform in PLATFORMS:
            with self.subTest(platform=platform):
                self.setUp()
                self.use_platform(platform)
                (self.home / 'Desktop').mkdir()
                patcher, seen = self.inside(
                    'finish_install', lambda: self.install('--uninstall', '--yes', '--target', str(self.target)))
                with patcher:
                    code = self.install('--yes', '--target', str(self.target))
                self.assertEqual(seen, [installer.EXIT_BUSY])
                self.assertEqual(code, 0, self.text)
                self.assertTrue((self.target / installer.MANIFEST).is_file())
                self.assertTrue(self.launcher().is_file())

    def test_installation_inside_the_removal(self):
        """An update that starts while the removal moves the files is refused; the removal ends with
        manifest and settings gone, not with a manifest of an installation that is not there."""
        for platform in PLATFORMS:
            with self.subTest(platform=platform):
                self.setUp()
                self.use_platform(platform)
                self.first_install()
                (self.target / 'instances').mkdir()
                patcher, seen = self.inside('retire', self.update)
                with patcher:
                    code = self.uninstall()
                self.assertEqual(seen, [installer.EXIT_BUSY])
                self.assertEqual(code, 0, self.text)
                self.assertFalse((self.target / installer.MANIFEST).exists())
                self.assertFalse(self.launcher().exists())
                self.assertIsNone(self.settings(platform).get('engine_dir'))

    def test_later_steps_run_after_the_lock(self):
        """git, AI assistants, doctor and the first project start other programs: they run after the lock
        is given back (an engine started by them can register its use)."""
        self.first_install()
        holders = []

        def during(argv):
            holders.append(installer.InstallLock(self.target).__enter__().__exit__() is False)
            return 0
        self.ex.result = during
        self.assertEqual(self.update(), 0, self.text)
        self.assertTrue(holders and all(holders))

    def test_no_folder_left_when_a_first_installation_fails(self):
        def broken(*args):
            raise OSError('disk full')
        with patch.object(installer, 'copy_engine', broken):
            self.assertEqual(self.install('--yes', '--target', str(self.target)), 1, self.text)
        self.assertFalse(self.target.exists())

    def test_lock_file_alone_is_not_someone_elses_folder(self):
        self.target.mkdir()
        (self.target / installer.INSTALL_LOCK).write_text('', encoding='utf-8')
        (self.home / 'Desktop').mkdir()
        self.assertEqual(self.install('--yes', '--target', str(self.target)), 0, self.text)
        self.assertFalse((self.target / installer.INSTALL_LOCK).exists())


if __name__ == '__main__':
    unittest.main()
