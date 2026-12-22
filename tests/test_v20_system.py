"""V20 (X08, X12): icons and shell profiles.

* X08: a file with the name of an icon that the installation did not make is never replaced nor removed;
  only icons recorded in the manifest and still recognisable are removed (POSIX files and Windows .lnk).
* X12: shell profiles, icons and the settings file are read and changed only through the executor, so a
  recorder can see (and stop) every change in the user folders.

Temporary folders only; nothing is run.
"""
import os
import stat
import unittest
from pathlib import Path

from test_v07_support import FakeExecutor, V07Case, installer  # noqa: I001


class ForeignIcons(V07Case):
    """X08 on Linux and macOS: the case of the review (a file of the person on the Desktop, answers all no)."""

    def icon(self, platform):
        return self.home / 'Desktop' / ('Orchestrator.command' if platform == 'darwin' else 'orchestrator.desktop')

    def check_platform(self, platform):
        self.platform = platform
        (self.home / 'Desktop').mkdir()
        icon = self.icon(platform)
        icon.write_text('mine', encoding='utf-8')
        self.answers = ['n'] * 10                         # the review case: every answer is no
        self.assertEqual(self.install('--target', str(self.target)), 0, self.text)
        self.assertEqual(icon.read_text(), 'mine')
        self.assertEqual(self.manifest()['shortcuts'], [])
        self.assertIn('No icons were added.', self.text)
        self.assertEqual(self.install('--uninstall', '--yes', '--target', str(self.target)), 0, self.text)
        self.assertEqual(icon.read_text(), 'mine')
        # Icons accepted: the file of the person is still never replaced.
        self.answers = ['y'] + ['n'] * 10
        self.assertEqual(self.install('--target', str(self.target)), 0, self.text)
        self.assertEqual(icon.read_text(), 'mine')
        self.assertIn('was not made by this installation', self.text)
        self.assertNotIn(str(icon), self.manifest()['shortcuts'])
        self.assertEqual(self.install('--uninstall', '--yes', '--target', str(self.target)), 0, self.text)
        self.assertEqual(icon.read_text(), 'mine')

    def test_linux(self):
        self.check_platform('linux')
        menu = self.home / '.local' / 'share' / 'applications' / 'orchestrator.desktop'
        self.assertFalse(menu.exists(), 'the menu entry made by the installation is removed')

    def test_macos(self):
        self.check_platform('darwin')

    def test_default_places_not_in_the_manifest_are_not_removed(self):
        (self.home / 'Desktop').mkdir()
        self.assertEqual(self.install('--yes', '--no-shortcuts', '--target', str(self.target)), 0, self.text)
        icon = self.icon('linux')
        icon.write_text(installer.shortcut_text(self.computer(), self.target), encoding='utf-8')
        self.assertEqual(self.install('--uninstall', '--yes', '--target', str(self.target)), 0, self.text)
        self.assertTrue(icon.exists(), 'not made by this installation (not in its manifest)')

    def test_icon_changed_after_the_installation_is_kept(self):
        (self.home / 'Desktop').mkdir()
        self.assertEqual(self.install('--yes', '--target', str(self.target)), 0, self.text)
        icon = self.icon('linux')
        icon.write_text(icon.read_text() + 'X-My-Setting=1\n', encoding='utf-8')
        self.assertEqual(self.install('--uninstall', '--yes', '--target', str(self.target)), 0, self.text)
        self.assertIn('X-My-Setting=1', icon.read_text())
        self.assertIn('was changed after the installation', self.text)

    def test_own_icon_is_rewritten_by_an_update(self):
        (self.home / 'Desktop').mkdir()
        self.assertEqual(self.install('--yes', '--target', str(self.target)), 0, self.text)
        icon = self.icon('linux')
        manifest = self.manifest()
        # an icon written by an older installation with another text, recorded in the manifest
        icon.write_text('[Desktop Entry]\nName=Orchestrator (old)\n', encoding='utf-8')
        manifest['shortcut_files'][str(icon)] = installer._sha256_text(icon.read_text())
        installer.write_manifest(self.target, manifest)
        self.assertEqual(self.install('--yes', '--target', str(self.target)), 0, self.text)
        self.assertEqual(icon.read_text(), installer.shortcut_text(self.computer(), self.target))

    def test_link_with_the_icon_name_is_left_alone(self):
        (self.home / 'Desktop').mkdir()
        mine = self.root / 'mine.txt'
        mine.write_text('mine', encoding='utf-8')
        try:
            self.icon('linux').symlink_to(mine)
        except OSError:
            self.skipTest('links need a privilege on this system')
        self.assertEqual(self.install('--yes', '--target', str(self.target)), 0, self.text)
        self.assertEqual(mine.read_text(), 'mine')
        self.assertTrue(self.icon('linux').is_symlink())


class ForeignIconsWindows(V07Case):
    """X08 on Windows: checked as the PowerShell text that would run (no PowerShell on Linux)."""
    platform = 'win32'

    def setUp(self):
        super().setUp()
        self.which_map.update(powershell='powershell.exe')

    def test_create_checks_an_existing_shortcut_first(self):
        script = installer.windows_shortcut_script(Path('C:/Orchestrator'))
        check = script.index('Test-Path -LiteralPath $p')
        self.assertLess(check, script.index('$s = $ws.CreateShortcut($p)'))
        self.assertIn('$kept = 1; continue', script)
        self.assertIn('$o.Arguments -eq $a', script)
        self.assertTrue(script.endswith('if ($kept) { exit %d }' % installer.WINDOWS_KEPT_SHORTCUT))

    def test_remove_only_our_shortcut(self):
        script = installer.windows_unshortcut_script(Path('C:/Orchestrator'))
        self.assertLess(script.index('$o.Arguments -eq $a'), script.index('Remove-Item'))
        self.assertIn("$o.Description -eq 'Orchestrator'", script)

    def test_no_removal_when_the_installation_made_no_shortcut(self):
        self.assertEqual(self.install('--yes', '--no-shortcuts', '--target', str(self.target)), 0, self.text)
        self.ex.calls.clear()
        self.assertEqual(self.install('--uninstall', '--yes', '--target', str(self.target)), 0, self.text)
        self.assertEqual(self.ex.ran('Orchestrator.lnk'), [])

    def test_kept_foreign_shortcut_is_reported(self):
        self.ex.result = lambda argv: installer.WINDOWS_KEPT_SHORTCUT if 'CreateShortcut' in argv[-1] else 0
        self.assertEqual(self.install('--yes', '--target', str(self.target)), 0, self.text)
        self.assertIn('was not made by this installation was left as it is', self.text)
        self.assertEqual(self.manifest()['shortcuts'], ['windows'])


class MemoryFiles(FakeExecutor):
    """A recorder that also takes the file actions: the user folders live in memory, the disk is untouched."""

    def __init__(self):
        super().__init__()
        self.files = {}
        self.actions = []

    def exists(self, path):
        return str(path) in self.files

    def read_text(self, path, follow=True):
        return self.files.get(str(path))

    def write_text(self, path, text, executable=False):
        self.actions.append(('write', str(path)))
        self.files[str(path)] = text

    def create_text(self, path, text, executable=False):
        if str(path) in self.files:
            return False
        self.actions.append(('create', str(path)))
        self.files[str(path)] = text
        return True

    def remove_file(self, path):
        self.actions.append(('remove', str(path)))
        del self.files[str(path)]

    def make_dirs(self, path):
        self.actions.append(('mkdir', str(path)))


class EverythingThroughTheExecutor(V07Case):
    """X12."""

    def setUp(self):
        super().setUp()
        self.ex = MemoryFiles()

    def on_disk(self):
        return sorted(p.relative_to(self.home).as_posix() for p in self.home.rglob('*'))

    def check_platform(self, platform, profile, icon):
        self.platform = platform
        (self.home / 'Desktop').mkdir()
        self.ex.files[str(self.home / '.bashrc')] = 'alias ll="ls -l"\n'
        self.assertEqual(self.install('--yes', '--target', str(self.target)), 0, self.text)
        self.assertEqual(self.on_disk(), ['Desktop'], 'nothing written in the user folders')
        self.assertFalse(self.settings_file().exists())
        self.assertIn(installer.PROFILE_BEGIN, self.ex.files[str(self.home / profile)])
        self.assertIn(('create', str(self.home / 'Desktop' / icon)), self.ex.actions)
        self.assertIn(str(self.target), self.ex.files[str(self.settings_file())])
        # update: the PATH block is written again through the executor
        self.ex.actions.clear()
        self.assertEqual(self.install('--yes', '--target', str(self.target)), 0, self.text)
        self.assertIn(('write', str(self.home / 'Desktop' / icon)), self.ex.actions)
        # removal
        self.assertEqual(self.install('--uninstall', '--yes', '--target', str(self.target)), 0, self.text)
        self.assertIn(('remove', str(self.home / 'Desktop' / icon)), self.ex.actions)
        self.assertNotIn(installer.PROFILE_BEGIN, self.ex.files[str(self.home / profile)])
        self.assertNotIn('engine_dir', self.ex.files[str(self.settings_file())])
        self.assertEqual(self.on_disk(), ['Desktop'])

    def test_linux(self):
        self.check_platform('linux', '.profile', 'orchestrator.desktop')
        self.assertIn(('write', str(self.home / '.bashrc')), self.ex.actions)
        self.assertEqual(self.ex.files[str(self.home / '.bashrc')], 'alias ll="ls -l"\n')

    def test_macos(self):
        self.check_platform('darwin', '.zprofile', 'Orchestrator.command')

    def test_an_executor_without_file_actions_gets_the_real_ones(self):
        self.ex = FakeExecutor()
        self.assertEqual(self.install('--yes', '--target', str(self.target)), 0, self.text)
        self.assertIn(installer.PROFILE_BEGIN, (self.home / '.profile').read_text())


@unittest.skipIf(os.name == 'nt', 'POSIX files')
class RealFileActions(unittest.TestCase):
    """The real executor: atomic replacement, permissions kept, links followed, exclusive creation."""

    def setUp(self):
        import tempfile
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ex = installer.Executor()

    def test_replace_keeps_mode_and_link(self):
        real = self.root / 'dotfiles' / 'profile'
        real.parent.mkdir()
        real.write_text('old\n')
        real.chmod(0o600)
        link = self.root / '.profile'
        link.symlink_to(real)
        self.ex.write_text(link, 'new\n')
        self.assertTrue(link.is_symlink())
        self.assertEqual(real.read_text(), 'new\n')
        self.assertEqual(stat.S_IMODE(real.stat().st_mode), 0o600)
        self.assertEqual(sorted(p.name for p in real.parent.iterdir()), ['profile'], 'no temporary file left')

    def test_create_is_exclusive(self):
        path = self.root / 'icon'
        self.assertTrue(self.ex.create_text(path, 'one', executable=True))
        self.assertFalse(self.ex.create_text(path, 'two'))
        self.assertEqual(path.read_text(), 'one')
        self.assertTrue(path.stat().st_mode & stat.S_IXUSR)
        self.assertIsNone(self.ex.read_text(self.root / 'missing'))


if __name__ == '__main__':
    unittest.main()
