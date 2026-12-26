"""V40: the installation uses the name Orkestrator and replaces what it made with the earlier name.

The earlier installation is made by this same installer with the names it had before V40, so launchers, icons,
lines in the shell profiles and manifest are those of a real one. Temporary folders only; nothing is run.
"""
import os
import re
import shutil
import stat
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from test_v07_support import NOW, ROOT, V07Case, installer  # noqa: F401,I001  (NOW: clock of the fake computer)

OLD = 'Orchestrator'
OLD_FILES = ('orchestrator.cmd', 'launchers/orchestrator', 'launchers/orchestrator.cmd', 'launchers/Orchestrator.command')
NEW_FILES = ('orkestrator.cmd', 'launchers/orkestrator', 'launchers/orkestrator.cmd', 'launchers/Orkestrator.command')


class V40Install(V07Case):
    """The simulated downloads have the launchers of this version (or, with the earlier names, those of before)."""

    def make_release(self, folder, version, old=False):
        (folder / 'orchestrator').mkdir(parents=True)
        (folder / 'orchestrator' / '__init__.py').write_text(f"__version__ = '{version}'\n", encoding='utf-8')
        (folder / 'launchers').mkdir()
        for source, name in (('ork', 'ork'), ('ork.cmd', 'ork.cmd'), ('orkestrator', 'orkestrator'),
                             ('orkestrator.cmd', 'orkestrator.cmd'), ('Orkestrator.command', 'Orkestrator.command')):
            target = folder / 'launchers' / (name.replace('rkestrator', 'rchestrator') if old else name)
            shutil.copy2(ROOT / 'launchers' / source, target)
            if old:
                raw = target.read_bytes().replace(b'Orkestrator', b'Orchestrator').replace(b'orkestrator', b'orchestrator')
                target.write_bytes(raw)
        for name in ('install.py', 'install.cmd', 'install.command'):
            shutil.copy2(ROOT / name, folder / name)
        return folder

    def old_names(self):
        """The names this installer used before V40."""
        paths, text, windows = (installer.posix_shortcut_paths, installer.shortcut_text,
                                installer.windows_shortcut_script)
        stack = ExitStack()
        for name, value in {
                'OLD_LAUNCHERS': {}, 'OLD_SHORTCUT_NAMES': (),
                'ROOT_LAUNCHERS': ('ork', 'ork.cmd', 'orchestrator.cmd'),
                'EXECUTABLES': ('ork', 'launchers/ork', 'launchers/orchestrator', 'launchers/Orchestrator.command'),
                'PROFILE_BEGIN': '# >>> Orchestrator >>>', 'PROFILE_END': '# <<< Orchestrator <<<',
                'default_target': lambda c: str(c.home / OLD),
                'posix_shortcut_paths': lambda c: [p.with_name(p.name.replace('rkestrator', 'rchestrator')) for p in paths(c)],
                'shortcut_text': lambda c, target, name=OLD: text(c, target, OLD),
                'windows_shortcut_script': lambda target: windows(target).replace('Orkestrator', OLD)}.items():
            stack.enter_context(patch.object(installer, name, value))
        return stack

    def install_earlier(self, *args, release=None):
        source = release or self.make_release(self.root / 'earlier', '3.9.0', old=True)
        (self.home / 'Desktop').mkdir(exist_ok=True)
        (self.home / '.local' / 'share' / 'applications').mkdir(parents=True, exist_ok=True)
        with self.old_names():
            self.assertEqual(self.install('--yes', *args, source=source), 0, self.text)
        return source

    def names(self, folder):
        return [n for n in OLD_FILES + NEW_FILES if (folder / n).exists()]


class Update(V40Install):
    def check_files(self, target):
        self.assertEqual(self.names(target), list(NEW_FILES))
        self.assertFalse((target / installer.KEPT).exists(), 'unchanged files are simply replaced')
        self.assertFalse([n for n in self.manifest(target)['files'] if n in OLD_FILES])
        self.assertTrue((target / 'orchestrator' / '__init__.py').is_file(), 'the package keeps its name')

    def test_linux_launchers_icons_and_command_list(self):
        self.install_earlier('--target', str(self.target))
        menu = self.home / '.local' / 'share' / 'applications'
        self.assertTrue((menu / 'orchestrator.desktop').is_file(), 'the earlier installation is realistic')
        self.assertEqual(self.names(self.target), list(OLD_FILES))
        self.make_project(self.target / 'instances' / 'mine')
        self.assertEqual(self.install('--yes', '--target', str(self.target)), 0, self.text)
        self.check_files(self.target)
        for folder in (menu, self.home / 'Desktop'):
            self.assertFalse((folder / 'orchestrator.desktop').exists())
            self.assertIn('Name=Orkestrator\n', (folder / 'orkestrator.desktop').read_text(encoding='utf-8'))
        self.assertTrue(all('orkestrator' in p for p in self.manifest()['shortcuts']))
        profile = (self.home / '.profile').read_text(encoding='utf-8')
        self.assertEqual(profile.count('>>> Orkestrator >>>'), 1)
        self.assertNotIn('Orchestrator >>>', profile)
        self.assertTrue((self.target / 'instances' / 'mine' / 'project.json').is_file())
        self.assertEqual(profile.count(f'{self.target}:'), 2, 'the earlier lines are replaced, not added twice')

    def test_macos_icon(self):
        self.platform = 'darwin'
        self.install_earlier('--target', str(self.target))
        old = self.home / 'Desktop' / 'Orchestrator.command'
        self.assertTrue(old.is_file())
        self.assertEqual(self.install('--yes', '--target', str(self.target)), 0, self.text)
        self.check_files(self.target)
        self.assertFalse(old.exists())
        self.assertIn('launchers/Orkestrator.command', (self.home / 'Desktop' / 'Orkestrator.command').read_text())
        self.assertNotIn('Orchestrator >>>', (self.home / '.zprofile').read_text(encoding='utf-8'))

    def test_windows_launcher_and_icon(self):
        self.platform = 'win32'
        self.which_map['powershell'] = 'powershell.exe'
        self.install_earlier('--target', str(self.target))
        self.assertTrue((self.target / 'orchestrator.cmd').is_file())
        self.ex.calls.clear()
        self.assertEqual(self.install('--yes', '--target', str(self.target)), 0, self.text)
        self.check_files(self.target)
        script = self.ex.ran('CreateShortcut')[0][-1]
        self.assertLess(script.index("$s.Description = 'Orkestrator'; $s.Save()"), script.index("'Orchestrator.lnk'"),
                        'the earlier icon goes away only after the new one is there')
        check = script.index("$o.Description -eq 'Orchestrator'")
        self.assertLess(check, script.index('Remove-Item'), 'only an icon of this installation is removed')

    def test_what_the_person_changed_is_not_deleted(self):
        self.install_earlier('--target', str(self.target))
        launcher, icon = self.target / 'launchers' / 'orchestrator', self.home / 'Desktop' / 'orchestrator.desktop'
        launcher.write_text(launcher.read_text(encoding='utf-8') + 'echo mine\n', encoding='utf-8')
        icon.write_text(icon.read_text(encoding='utf-8') + 'X-Mine=1\n', encoding='utf-8')
        self.assertEqual(self.install('--yes', '--target', str(self.target)), 0, self.text)
        self.assertFalse(launcher.exists(), 'the earlier command is not installed any more')
        kept = list((self.target / installer.KEPT).rglob('orchestrator'))
        self.assertTrue(any('echo mine' in p.read_text(encoding='utf-8') for p in kept if p.is_file()))
        self.assertIn('X-Mine=1', icon.read_text(encoding='utf-8'))
        self.assertIn(f'The earlier icon {icon} was changed', self.text)
        self.check_told(icon)
        self.assertIn(str(icon), self.manifest()['shortcuts'], 'still recorded')

    def test_earlier_icon_stays_if_the_new_one_cannot_be_made(self):
        self.install_earlier('--target', str(self.target))
        desktop = self.home / 'Desktop'
        (desktop / 'orkestrator.desktop').write_text('mine', encoding='utf-8')
        self.assertEqual(self.install('--yes', '--target', str(self.target)), 0, self.text)
        self.assertEqual((desktop / 'orkestrator.desktop').read_text(encoding='utf-8'), 'mine')
        self.assertTrue((desktop / 'orchestrator.desktop').is_file())
        self.assertIn(str(desktop / 'orchestrator.desktop'), self.manifest()['shortcuts'])
        self.check_told(desktop / 'orchestrator.desktop')
        self.assertNotIn('applications/orchestrator.desktop', self.text.replace(os.sep, '/'), 'that one was replaced')

    def check_told(self, icon):
        [line] = [ln for ln in self.text.splitlines() if f'The earlier icon {icon} ' in ln]
        self.assertIn('It does not open Orkestrator any more: delete it yourself.', line)
        self.assertIn(f'You can always use: {self.target / "ork"}', line)

    def test_told_when_macos_does_not_give_access_to_the_desktop(self):
        self.platform = 'darwin'
        self.install_earlier('--target', str(self.target))
        new, old = (self.home / 'Desktop' / f'{n}.command' for n in ('Orkestrator', OLD))
        create = installer.Executor.create_text

        def denied(files, path, *args, **kw):
            if Path(path) == new:
                raise PermissionError(1, 'Operation not permitted')
            return create(files, path, *args, **kw)
        with patch.object(installer.Executor, 'create_text', denied):
            self.assertEqual(self.install('--yes', '--target', str(self.target)), 0, self.text)
        self.assertFalse(new.exists())
        self.assertTrue(old.is_file())
        self.assertFalse((self.target / 'launchers' / 'Orchestrator.command').exists(), 'what the icon opens is gone')
        self.check_told(old)
        # Access given: the next installation replaces it, and there is nothing more to say.
        self.assertEqual(self.install('--yes', '--target', str(self.target)), 0, self.text)
        self.assertTrue(new.is_file())
        self.assertFalse(old.exists())

    def test_told_with_no_shortcuts(self):
        self.install_earlier('--target', str(self.target))
        self.assertEqual(self.install('--yes', '--no-shortcuts', '--target', str(self.target)), 0, self.text)
        for folder in (self.home / 'Desktop', self.home / '.local' / 'share' / 'applications'):
            icon = folder / 'orchestrator.desktop'
            self.assertTrue(icon.is_file(), 'nothing is removed')
            self.check_told(icon)
            self.assertIn(str(icon), self.manifest()['shortcuts'])

    def test_told_if_the_earlier_icon_cannot_be_removed(self):
        self.install_earlier('--target', str(self.target))
        icon = self.home / 'Desktop' / 'orchestrator.desktop'
        remove = installer.Executor.remove_file

        def denied(files, path, *args, **kw):
            if Path(path) == icon:
                raise PermissionError(1, 'Operation not permitted')
            return remove(files, path, *args, **kw)
        with patch.object(installer.Executor, 'remove_file', denied):
            self.assertEqual(self.install('--yes', '--target', str(self.target)), 0, self.text)
        self.check_told(icon)

    def test_nothing_to_say_without_earlier_icons(self):
        self.install_earlier('--no-shortcuts', '--target', str(self.target))
        self.assertEqual(self.install('--yes', '--no-shortcuts', '--target', str(self.target)), 0, self.text)
        self.assertNotIn('earlier icon', self.text)

    def test_removal_of_an_earlier_installation(self):
        self.install_earlier('--target', str(self.target))
        self.assertEqual(self.install('--uninstall', '--yes', '--target', str(self.target)), 0, self.text)
        self.assertFalse(self.target.exists(), 'nothing is left')
        left = [p.name for p in self.home.rglob('*') if 'rchestrator' in p.name and p.is_file()]
        self.assertEqual(left, [])
        self.assertNotIn('Orchestrator >>>', (self.home / '.profile').read_text(encoding='utf-8'))


class DownloadedFolder(V40Install):
    """The person extracts the new version over the folder of the earlier one and installs it there."""

    def prepare(self):
        folder = self.make_release(self.root / 'here', '3.9.0', old=True)
        self.install_earlier('--target', str(folder), release=folder)
        self.assertEqual(self.names(folder), list(OLD_FILES))
        new = self.make_release(self.root / 'new', '4.0.0-test')
        shutil.copytree(new, folder, dirs_exist_ok=True)
        return folder

    def test_earlier_launchers_go_away(self):
        folder = self.prepare()
        self.assertEqual(self.install('--yes', '--target', str(folder), source=folder), 0, self.text)
        self.assertEqual(self.names(folder), list(NEW_FILES))
        self.assertNotIn('orchestrator.cmd', self.manifest(folder)['files'])

    def test_a_changed_one_stays(self):
        folder = self.prepare()
        mine = folder / 'launchers' / 'orchestrator'
        mine.write_text('#!/bin/sh\necho mine\n', encoding='utf-8')
        self.assertEqual(self.install('--yes', '--target', str(folder), source=folder), 0, self.text)
        self.assertEqual(mine.read_text(encoding='utf-8'), '#!/bin/sh\necho mine\n')


class Folders(V40Install):
    def test_new_installation(self):
        self.assertEqual(installer.default_target(self.computer()), str(self.home / 'Orkestrator'))
        self.assertEqual(self.install('--yes'), 0, self.text)
        self.assertEqual(self.settings()['engine_dir'], str(self.home / 'Orkestrator'))
        self.assertEqual(self.names(self.home / 'Orkestrator'), list(NEW_FILES), 'no command called orchestrator')
        self.assertFalse((self.home / OLD).exists())

    def test_windows_last_resort(self):
        c = self.computer('win32')
        self.assertEqual(installer.default_target(c), 'D:\\Orkestrator')
        self.assertEqual(installer.legacy_windows_target(c), 'D:\\Orchestrator', 'still found by a removal')

    def test_an_installation_in_the_earlier_folder_is_updated_there(self):
        for lost in (False, True):
            with self.subTest(settings_lost=lost):
                shutil.rmtree(self.home / OLD, ignore_errors=True)
                shutil.rmtree(self.root / 'earlier', ignore_errors=True)
                self.install_earlier()
                self.assertEqual(self.settings()['engine_dir'], str(self.home / OLD))
                if lost:
                    self.settings_file().unlink()
                self.assertEqual(self.install('--yes'), 0, self.text)
                self.assertEqual(self.settings()['engine_dir'], str(self.home / OLD))
                self.assertEqual(self.names(self.home / OLD), list(NEW_FILES))
                self.assertFalse((self.home / 'Orkestrator').exists(), 'nothing is moved')

    def test_removal_finds_the_earlier_folder_without_settings(self):
        self.install_earlier()
        self.settings_file().unlink()
        self.assertEqual(self.install('--uninstall', '--yes'), 0, self.text)
        self.assertFalse((self.home / OLD).exists())

    def test_a_folder_that_only_has_the_name_is_not_used(self):
        (self.home / OLD).mkdir()
        (self.home / OLD / 'notes.txt').write_text('mine', encoding='utf-8')
        self.assertEqual(self.install('--yes'), 0, self.text)
        self.assertTrue((self.home / 'Orkestrator' / 'ork').is_file())
        self.assertEqual([p.name for p in (self.home / OLD).iterdir()], ['notes.txt'])


class Launchers(unittest.TestCase):
    def test_same_file_with_two_names(self):
        folder = ROOT / 'launchers'
        self.assertEqual(sorted(p.name for p in folder.iterdir() if p.name != 'python-path'),
                         sorted(['ork', 'ork.cmd', 'orkestrator', 'orkestrator.cmd', 'Orkestrator.command']))
        for short, full in (('ork', 'orkestrator'), ('ork.cmd', 'orkestrator.cmd')):
            self.assertEqual((folder / short).read_bytes(), (folder / full).read_bytes())
        raw = (folder / 'orkestrator.cmd').read_bytes()
        self.assertEqual(raw.count(b'\n'), raw.count(b'\r\n'), 'Windows line endings')
        if os.name != 'nt':
            for name in ('orkestrator', 'Orkestrator.command'):
                self.assertTrue((folder / name).stat().st_mode & stat.S_IXUSR, name)

    def test_the_installer_makes_nothing_with_the_earlier_name(self):
        self.assertFalse([n for n in installer.ROOT_LAUNCHERS + installer.EXECUTABLES if 'rchestrator' in n])
        text = (ROOT / 'install.py').read_text(encoding='utf-8')
        self.assertFalse(re.search(r'Typing "ork" or "orchestrator"', text))


if __name__ == '__main__':
    unittest.main()
