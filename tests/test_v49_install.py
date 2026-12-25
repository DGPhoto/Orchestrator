"""V49 (M1, M2): when install.py refuses, it names a command that works and an older Orchestrator."""
import os
import re
import shlex
import unittest

from test_v07_support import V07Case, installer  # noqa: I001
from test_v07_update import UpdateMixin
from orchestrator.core.util import InstallationUse, ProcessLock

LAUNCHER = 'ork.cmd' if os.name == 'nt' else 'ork'


class StopCommand(UpdateMixin, V07Case):
    """M1: "ork stop" alone stops the default project, which may not be the one that runs."""

    def commands(self):
        found = re.search(r'Stop it first with: (.*?) \(then run the', self.text)
        self.assertIsNotNone(found, self.text)
        return found.group(1).split(' and then: ')

    def hold(self, project):
        lock = ProcessLock(project / 'instance.lock')
        self.assertTrue(lock.try_acquire())
        self.addCleanup(lock.release)
        return lock

    def test_names_the_project_that_runs(self):
        self.first_install()                             # the default project is self.outside
        lock = self.hold(self.project)
        for action in (self.update, lambda: self.install('--uninstall', '--yes')):
            self.assertEqual(action(), installer.EXIT_BUSY)
            self.assertEqual(self.commands(), [f'ork stop --instance "{self.project}"'])
        lock.release()
        self.assertEqual(self.update(), 0, self.text)

    def test_one_command_for_each_project(self):
        self.first_install()
        self.hold(self.project)
        self.hold(self.outside)
        self.assertEqual(self.update(), installer.EXIT_BUSY)
        self.assertEqual(self.commands(), [f'ork stop --instance "{p}"' for p in (self.project, self.outside)])

    def test_project_that_only_the_installation_register_knows(self):
        self.first_install()
        external = self.make_project(self.root / 'external')
        with InstallationUse(self.target, external, 'supervise'), InstallationUse(self.target, external, 'start'):
            self.assertEqual(self.update(), installer.EXIT_BUSY)
        self.assertEqual(self.commands(), [f'ork stop --instance "{external}"'])

    def test_register_without_a_project(self):
        self.first_install()
        with InstallationUse(self.target, None, 'start'):
            self.assertEqual(self.update(), installer.EXIT_BUSY)
        self.assertEqual(self.commands(), ['ork stop'])

    @unittest.skipIf(os.name == 'nt', 'POSIX quoting')
    def test_the_command_reaches_the_right_project(self):
        self.first_install()
        project = self.make_project(self.target / 'instances' / 'a "b" $HOME it\'s')
        self.hold(project)
        self.assertEqual(self.update(), installer.EXIT_BUSY)
        argv = shlex.split(self.commands()[0])
        self.assertEqual(argv, ['ork', 'stop', '--instance', str(project)])

    def test_full_path_only_when_ork_is_not_in_the_command_list(self):
        self.first_install()
        self.hold(self.project)
        self.update()
        self.assertNotIn('type the full path', self.text)
        manifest = self.manifest()
        manifest['path'] = []
        installer.write_manifest(self.target, manifest)
        (self.target / LAUNCHER).touch()
        self.assertEqual(self.update(), installer.EXIT_BUSY)
        self.assertIn(f'If "ork" is not found, type the full path instead of ork: {self.target / LAUNCHER}\n',
                      self.text)


class OlderOrchestrator(V07Case):
    """M2: version 3 was copied or cloned: its folder has no record of an installation."""

    def old_engine(self, folder, version='3.0.0-rc8'):
        return self.make_release(folder, version)

    def files(self, folder):
        return {p.relative_to(folder): p.read_bytes() for p in folder.rglob('*') if p.is_file()}

    def suggested(self):
        found = re.search(r'--target "([^"]+)"', self.text)
        self.assertIsNotNone(found, self.text)
        return found.group(1)

    def refused(self, folder):
        before = self.files(folder)
        self.assertEqual(self.install('--yes', '--target', str(folder)), 1)
        self.assertEqual(self.files(folder), before)
        self.assertEqual(self.ex.calls, [])
        self.assertNotIn('already has other files', self.text)

    def test_says_that_it_is_older_and_the_suggested_folder_works(self):
        old = self.old_engine(self.root / 'old')
        self.refused(old)
        self.assertIn(f'The folder {old} contains an older Orchestrator (version 3.0.0-rc8).', self.text)
        self.assertIn('Nothing was changed.', self.text)
        self.assertEqual(self.install('--yes', '--target', self.suggested()), 0, self.text)

    def test_the_older_one_is_in_the_default_folder(self):
        old = self.old_engine(self.home / 'Orchestrator')
        self.refused(old)
        self.assertEqual(self.suggested(), str(self.home / 'Orchestrator-4'))
        self.assertEqual(self.install('--yes', '--target', self.suggested()), 0, self.text)

    def test_a_download_of_version_4_is_not_called_older(self):
        copy = self.old_engine(self.root / 'copy', '4.0.0')
        self.refused(copy)
        self.assertNotIn('an older', self.text)
        self.assertIn('an Orchestrator (version 4.0.0) that was not installed with this program', self.text)

    def test_other_files_keep_the_general_message(self):
        self.target.mkdir()
        (self.target / 'notes.txt').write_text('mine', encoding='utf-8')
        self.assertEqual(self.install('--yes', '--target', str(self.target)), 1)
        self.assertIn('already has other files', self.text)
        self.assertNotIn('an older', self.text)

    def test_removal_says_it_too(self):
        old = self.old_engine(self.root / 'old')
        before = self.files(old)
        self.assertEqual(self.install('--uninstall', '--yes', '--target', str(old)), 1)
        self.assertIn('No Orchestrator installation was found', self.text)
        self.assertIn('an older Orchestrator (version 3.0.0-rc8)', self.text)
        self.assertNotIn('Give its folder', self.text)
        self.assertEqual(self.files(old), before)


if __name__ == '__main__':
    unittest.main()
