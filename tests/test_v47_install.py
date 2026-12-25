"""V47: problems of the installation found by the pre-audit, on simulated Windows, macOS and Linux.

Temporary folders only; programs are recorded, never started (docs/V4-V47.md has the list of the problems).
"""
import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_v07_support import ROOT, FakeExecutor, V07Case, installer  # noqa: I001
from orchestrator.ui import home


class DeniedFiles(FakeExecutor, installer.Executor):
    """The real file actions, but some paths answer "not allowed" (macOS privacy, protected files)."""

    def __init__(self, *denied):
        super().__init__()
        self.denied = [str(d) for d in denied]

    def check(self, path):
        if any(str(path) == d or str(path).startswith(d + os.sep) for d in self.denied):
            raise PermissionError(1, 'Operation not permitted', str(path))

    def write_text(self, path, text, executable=False):
        self.check(path)
        return installer.Executor.write_text(self, path, text, executable)

    def create_text(self, path, text, executable=False):
        self.check(path)
        return installer.Executor.create_text(self, path, text, executable)

    def remove_file(self, path):
        self.check(path)
        return installer.Executor.remove_file(self, path)


class DesktopDenied(V07Case):
    """D1."""
    platform = 'darwin'

    def setUp(self):
        super().setUp()
        self.desktop = self.home / 'Desktop'
        self.desktop.mkdir()

    def test_installation_goes_on_and_explains(self):
        self.ex = DeniedFiles(self.desktop)
        self.assertEqual(self.install('--yes', '--target', str(self.target)), 0, self.text)
        self.assertIn(f'icon could not be created in {self.desktop}: this program is not allowed to write there',
                      self.text)
        self.assertIn('System Settings, Privacy & Security, Files and Folders', self.text)
        self.assertNotIn('Added an Orchestrator icon', self.text)
        self.assertNotIn('Errno', self.text)
        # everything after the icons was done
        self.assertIn(installer.PROFILE_BEGIN, (self.home / '.zprofile').read_text())
        self.assertIn('git is installed.', self.text)
        self.assertIn('AI assistants found', self.text)
        self.assertEqual(len(self.ex.ran('doctor')), 1)
        self.assertEqual(self.manifest()['shortcuts'], [])
        # access given later: running the installation again adds the icon
        self.ex = FakeExecutor()
        self.assertEqual(self.install('--yes', '--target', str(self.target)), 0, self.text)
        self.assertTrue((self.desktop / 'Orchestrator.command').is_file())

    def test_linux_keeps_the_menu_entry_and_gives_no_mac_advice(self):
        self.platform = 'linux'
        self.ex = DeniedFiles(self.desktop)
        self.assertEqual(self.install('--yes', '--target', str(self.target)), 0, self.text)
        self.assertEqual([Path(p).parent.name for p in self.manifest()['shortcuts']], ['applications'])
        self.assertIn(f'could not be created in {self.desktop}', self.text)
        self.assertNotIn('System Settings', self.text)

    def test_icon_of_an_earlier_installation_is_not_forgotten(self):
        self.assertEqual(self.install('--yes', '--target', str(self.target)), 0, self.text)
        icon = self.desktop / 'Orchestrator.command'
        self.ex = DeniedFiles(self.desktop)
        self.assertEqual(self.install('--yes', '--target', str(self.target)), 0, self.text)
        self.assertEqual(self.manifest()['shortcuts'], [str(icon)])
        # a removal that cannot delete the icon says so and still removes Orchestrator
        self.assertEqual(self.install('--uninstall', '--yes', '--target', str(self.target)), 0, self.text)
        self.assertIn(f'The icon {icon} could not be removed', self.text)
        self.assertFalse((self.target / 'orchestrator').exists())

    def test_icon_that_cannot_be_read_is_not_called_changed(self):
        self.assertEqual(self.install('--yes', '--target', str(self.target)), 0, self.text)
        icon = self.desktop / 'Orchestrator.command'

        def denied(path, *args, **kwargs):
            if str(path) == str(icon):
                raise PermissionError(1, 'Operation not permitted', str(path))
            return open(path, *args, **kwargs)

        self.ex = DeniedFiles(self.desktop)
        with patch.object(installer, 'open', denied, create=True):
            self.assertEqual(self.install('--uninstall', '--yes', '--target', str(self.target)), 0, self.text)
        self.assertIn(f'The icon {icon} was left there: this program is not allowed to read it', self.text)
        self.assertNotIn('was changed after the installation', self.text)
        self.assertTrue(icon.is_file())

    def test_update_never_claims_a_command_list_it_could_not_write(self):
        self.platform = 'linux'
        self.assertEqual(self.install('--yes', '--target', str(self.target)), 0, self.text)
        recorded = self.manifest()['path']
        for name in recorded:                         # the lines were deleted, then the files were protected
            Path(name).write_text('mine\n', encoding='utf-8')
        self.ex = DeniedFiles(*recorded)
        self.assertEqual(self.install('--yes', '--target', str(self.target)), 0, self.text)
        self.assertNotIn('already in your command list', self.text)
        self.assertIn('The command list (PATH) could not be checked or changed', self.text)
        self.assertIn(f'If "ork" is not found, use: {self.target / "ork"}', self.text)
        self.assertEqual(self.manifest()['path'], recorded)

    def test_protected_profile_does_not_stop_the_installation(self):
        self.platform = 'linux'
        bashrc = self.home / '.bashrc'
        bashrc.write_text('mine\n', encoding='utf-8')
        self.ex = DeniedFiles(bashrc)
        self.assertEqual(self.install('--yes', '--target', str(self.target)), 0, self.text)
        self.assertIn(f'{bashrc} could not be changed', self.text)
        self.assertEqual(self.manifest()['path'], [str(self.home / '.profile')])
        self.assertEqual(bashrc.read_text(), 'mine\n')


class WindowsFolder(V07Case):
    """D2 and the Python of the Microsoft Store."""
    platform = 'win32'
    STORE = 'C:\\Profile\\AppData\\Local\\Microsoft\\WindowsApps\\PythonSoftwareFoundation.Python.3.12_x\\python.exe'

    def setUp(self):
        super().setUp()
        # "D:\\Orchestrator" is a relative name on Linux: whatever goes wrong, it never lands in the repository.
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.root)
        self.which_map.update(powershell='powershell.exe')
        self.profile = self.root / 'profile'
        self.local = self.profile / 'AppData' / 'Local'
        self.env.update(USERPROFILE=str(self.profile), LOCALAPPDATA=str(self.local))
        self.personal = self.local / 'Programs' / 'Orkestrator'

    def test_new_installation_goes_in_the_folder_of_the_person(self):
        self.assertEqual(installer.default_target(self.computer()), str(self.personal))
        self.assertEqual(self.install('--yes'), 0, self.text)
        self.assertTrue((self.personal / 'ork.cmd').is_file())
        self.assertEqual(self.settings()['engine_dir'], str(self.personal))
        self.assertNotIn('Other people who use this computer', self.text)
        self.assertEqual(self.install('--uninstall', '--yes'), 0, self.text)
        self.assertFalse(self.personal.exists())

    def test_missing_or_relative_variables(self):
        for value in ('', 'AppData'):
            self.env['LOCALAPPDATA'] = value
            self.assertEqual(installer.default_target(self.computer()), str(self.profile / 'Orkestrator'))
        self.env.update(LOCALAPPDATA='C:\\Profile\\AppData\\Local')
        self.assertEqual(installer.default_target(self.computer()),
                         str(Path('C:\\Profile\\AppData\\Local') / 'Programs' / 'Orkestrator'))

    def test_existing_installation_is_updated_where_it_is(self):
        old = self.root / 'drive' / 'Orchestrator'
        self.assertEqual(self.install('--yes', '--target', str(old)), 0, self.text)
        project = self.make_project(old / 'instances' / 'demo')
        new = self.make_release(self.root / 'download2', '4.0.1-test')
        self.assertEqual(self.install('--yes', source=new), 0, self.text)       # no --target: just Enter
        self.assertEqual(self.manifest(old)['version'], '4.0.1-test')
        self.assertFalse(self.personal.exists())
        self.assertTrue((project / 'project.json').is_file())
        self.assertIn('Other people who use this computer may be able to change', self.text)
        self.assertEqual(self.install('--uninstall', '--yes'), 0, self.text)
        self.assertFalse((old / 'orchestrator').exists())

    def test_a_folder_not_in_the_settings_is_not_proposed(self):
        """Another user of the computer could have prepared a folder in C:\\."""
        old = self.root / 'drive' / 'Orchestrator'
        self.assertEqual(self.install('--yes', '--target', str(old)), 0, self.text)
        home.save_settings(self.settings_file(), {})
        self.assertIsNone(installer.installed_target(self.computer()))

    def test_removal_still_finds_the_old_default_without_settings(self):
        old = self.root / 'drive' / 'Orchestrator'
        self.assertEqual(self.install('--yes', '--target', str(old)), 0, self.text)
        home.save_settings(self.settings_file(), {})
        with patch.object(installer, 'legacy_windows_target', lambda c: str(old)):
            self.assertEqual(self.install('--uninstall', '--yes'), 0, self.text)
        self.assertFalse((old / 'orchestrator').exists())

    def test_store_python_never_installs_in_appdata(self):
        self.assertEqual(self.install('--yes', '--target', str(self.personal), python=self.STORE), 1)
        self.assertIn('Microsoft Store', self.text)
        self.assertIn(str(self.profile / 'Orkestrator'), self.text)
        self.assertFalse(self.personal.exists())
        self.assertEqual(self.ex.calls, [])
        self.assertEqual(self.install('--yes', python=self.STORE), 0, self.text)
        self.assertTrue((self.profile / 'Orkestrator' / 'ork.cmd').is_file())

    def test_long_path_advice_never_names_the_shared_folder(self):
        self.ex.captured = lambda argv: (1, '')
        self.assertEqual(self.install('--yes'), 0, self.text)
        self.assertIn(f'such as {self.profile / "Orkestrator"}, helps', self.text)
        self.assertNotIn('C:\\Orchestrator', self.text)

    def test_new_tabs_of_an_open_terminal(self):
        """M7."""
        self.assertEqual(self.install('--yes'), 0, self.text)
        self.assertIn('Close every open terminal window first', self.text)


class WindowsLauncherFiles(V07Case):
    """M3: the folder is in PATH, where a POSIX script named "ork" cannot run."""
    platform = 'win32'

    def setUp(self):
        super().setUp()
        self.which_map.update(powershell='powershell.exe')

    def old_installation(self, target):
        """What an installation before V47 left: a recorded POSIX "ork" beside ork.cmd."""
        self.assertEqual(self.install('--yes', '--target', str(target)), 0, self.text)
        self.assertFalse((target / 'ork').exists())
        (target / 'ork').write_bytes((ROOT / 'launchers' / 'ork').read_bytes())
        manifest = self.manifest(target)
        manifest['items'].append('ork')
        manifest['files']['ork'] = installer._sha256(target / 'ork')
        installer.write_manifest(target, manifest)

    def test_an_update_removes_the_old_copy(self):
        for target in (self.target, self.src):               # copied, and installed in the downloaded folder
            with self.subTest(target=target.name):
                self.old_installation(target)
                self.assertEqual(self.install('--yes', '--target', str(target)), 0, self.text)
                self.assertFalse((target / 'ork').exists())
                self.assertTrue((target / 'ork.cmd').is_file())
                self.assertNotIn('ork', self.manifest(target)['items'])
                self.assertNotIn('ork', self.manifest(target)['files'])
                self.assertFalse((target / installer.KEPT).exists())

    def test_a_changed_file_is_not_deleted(self):
        self.old_installation(self.src)
        (self.src / 'ork').write_text('mine', encoding='utf-8')
        self.assertEqual(self.install('--yes', '--target', str(self.src)), 0, self.text)
        self.assertEqual((self.src / 'ork').read_text(), 'mine')


class UserDocuments(V07Case):
    """DOC11."""

    def test_only_user_documents_of_the_real_release(self):
        self.assertEqual(self.install('--yes', '--no-path', '--no-shortcuts', '--target', str(self.target),
                                      source=ROOT), 0, self.text)
        self.assertEqual({p.name for p in (self.target / 'docs').iterdir()}, set(installer.USER_DOCS))
        self.assertEqual({p.name for p in (self.target / 'docs' / 'guide').iterdir()},
                         {p.name for p in (ROOT / 'docs' / 'guide').iterdir()})
        self.assertFalse([f for f in self.manifest()['files'] if 'V4-' in f or 'reviews' in f])

    def test_an_update_removes_the_internal_documents_copied_before(self):
        for name in ('guide', 'reviews'):
            (self.src / 'docs' / name).mkdir(parents=True)
            (self.src / 'docs' / name / 'page.md').write_text(name, encoding='utf-8')
        self.assertEqual(self.install('--yes', '--target', str(self.target)), 0, self.text)
        self.assertFalse((self.target / 'docs' / 'reviews').exists())
        # the state left by an installation before V47
        old = self.target / 'docs' / 'V4-X.md'
        old.write_text('internal', encoding='utf-8')
        manifest = self.manifest()
        manifest['files']['docs/V4-X.md'] = installer._sha256(old)
        installer.write_manifest(self.target, manifest)
        self.assertEqual(self.install('--yes', '--target', str(self.target), source=self.src), 0, self.text)
        self.assertFalse(old.exists())
        self.assertFalse((self.target / installer.KEPT).exists())
        self.assertEqual((self.target / 'docs' / 'guide' / 'page.md').read_text(), 'guide')


class LinuxPath(V07Case):
    """M8, MINOR 15."""

    def installed_profiles(self, shell):
        self.env['SHELL'] = shell
        self.assertEqual(self.install('--yes', '--target', str(self.target)), 0, self.text)
        return sorted(Path(p).name for p in self.manifest()['path'])

    def test_missing_bashrc_is_created(self):
        self.assertEqual(self.installed_profiles('/bin/bash'), ['.bashrc', '.profile'])
        self.assertIn(f'PATH="{self.target}:$PATH"', (self.home / '.bashrc').read_text())
        self.assertEqual(self.install('--uninstall', '--yes'), 0, self.text)
        self.assertNotIn(installer.PROFILE_BEGIN, (self.home / '.bashrc').read_text())

    def test_zsh(self):
        self.assertEqual(self.installed_profiles('/usr/bin/zsh'), ['.profile', '.zshrc'])

    def test_bash_profile_hides_profile(self):
        (self.home / '.bash_profile').write_text('', encoding='utf-8')
        self.assertEqual(self.installed_profiles('/bin/bash'), ['.bash_profile', '.bashrc', '.profile'])

    def test_other_shells_get_the_full_command(self):
        self.assertEqual(self.installed_profiles('/usr/bin/fish'), ['.profile'])
        self.assertIn(f'Your terminal uses "fish", which has its own settings. If it does not find "ork", use: '
                      f'{self.target / "ork"}', self.text)

    def test_macos_is_unchanged(self):
        self.platform = 'darwin'
        self.assertEqual(self.installed_profiles('/bin/bash'), ['.zprofile'])


class ProjectsListedOnce(V07Case):
    """MINOR 11."""

    def test_same_folder_through_a_link(self):
        project = self.make_project(self.root / 'projects' / 'demo')
        (self.target / 'instances').mkdir(parents=True)
        try:
            (self.target / 'instances' / 'demo').symlink_to(project, target_is_directory=True)
        except OSError:
            self.skipTest('links need a privilege on this system')
        home.set_default_instance(self.settings_file(), project)
        self.assertEqual(installer.project_folders(self.computer(), self.target),
                         [self.target / 'instances' / 'demo'])

    def linked_project_in_engine_files(self):
        """<engine>/instances/demo is a link to a project in <engine>/examples, which an update replaces."""
        self.assertEqual(self.install('--yes', '--target', str(self.target)), 0, self.text)
        project = self.make_project(self.target / 'examples' / 'demo')
        (self.target / 'instances').mkdir()
        try:
            (self.target / 'instances' / 'demo').symlink_to(project, target_is_directory=True)
        except OSError:
            self.skipTest('links need a privilege on this system')
        return project

    def check_refused(self, project):
        for args in (('--yes',), ('--uninstall', '--yes')):
            with self.subTest(args=args):
                self.assertEqual(self.install(*args, '--target', str(self.target)), 1, self.text)
                self.assertIn(f'The project folder {project} is inside {self.target / "examples"}', self.text)
                self.assertEqual((project / 'state' / 'notes.json').read_text(), '{"keep": true}')
                self.assertTrue((self.target / 'instances' / 'demo' / 'project.json').is_file())
                self.assertTrue((self.target / 'orchestrator').is_dir())
                self.assertFalse((self.target / installer.KEPT).exists())

    def test_linked_default_project_in_engine_files_is_refused(self):
        project = self.linked_project_in_engine_files()
        home.set_default_instance(self.settings_file(), project)
        self.check_refused(project)

    def test_link_alone_to_engine_files_is_refused(self):
        self.check_refused(self.linked_project_in_engine_files())

    def test_different_projects_are_all_listed(self):
        one = self.make_project(self.target / 'instances' / 'one')
        two = self.make_project(self.root / 'two')
        home.set_default_instance(self.settings_file(), two)
        self.assertEqual(installer.project_folders(self.computer(), self.target), [one, two])


class Output(unittest.TestCase):
    """M5."""

    def test_output_of_programs_is_never_an_error(self):
        self.assertEqual(installer.decode_output('Donn\u00e9es\r\n'.encode('utf-8')), 'Donn\u00e9es\n')
        self.assertTrue(installer.decode_output(b'Donn\x82es \x81\r\n').startswith('Donn'))
        code, out = installer.Executor().capture(
            [sys.executable, '-c', 'import sys; sys.stdout.buffer.write(bytes([68, 0x81, 0xff, 10]))'])
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith('D'))

    def test_characters_the_window_cannot_show(self):
        raw = io.BytesIO()
        stream = io.TextIOWrapper(raw, encoding='cp1252')
        installer.tolerant_output((stream, None, io.StringIO()))
        stream.write('C:\\\u6771\u4eac')
        stream.flush()
        self.assertEqual(raw.getvalue(), b'C:\\??')

    def test_the_value_used_by_the_windows_launchers(self):
        for name in ('ork.cmd', 'orchestrator.cmd'):
            lines = (ROOT / 'launchers' / name).read_bytes().decode('ascii').split('\r\n')
            setting = lines.index('if not defined PYTHONIOENCODING set "PYTHONIOENCODING=:replace"')
            self.assertLess(setting, next(i for i, x in enumerate(lines) if '-m orchestrator ork %*' in x))
        env = {k: v for k, v in os.environ.items() if not k.startswith('PYTHON')}
        code = 'import sys; print(sys.stdout.errors); print(chr(0x6771))'
        done = subprocess.run([sys.executable, '-c', code], stdout=subprocess.PIPE,
                              env={**env, 'PYTHONIOENCODING': ':replace'})
        self.assertEqual(done.returncode, 0)
        self.assertEqual(done.stdout.split()[0], b'replace')


@unittest.skipIf(os.name == 'nt', 'POSIX file mode')
class LostFileMode(V07Case):
    """M9: some programs that make or open a zip lose the "executable" mark."""

    def test_repository_files(self):
        for name in ('install.command', 'launchers/Orchestrator.command'):
            self.assertTrue(os.access(ROOT / name, os.X_OK), name)

    def test_installed_in_the_downloaded_folder(self):
        names = ('install.command', 'launchers/ork', 'launchers/Orchestrator.command')
        for name in names:
            (self.src / name).chmod(0o644)
        self.assertEqual(self.install('--yes', '--target', str(self.src)), 0, self.text)
        for name in names:
            self.assertTrue(os.access(self.src / name, os.X_OK), name)


@unittest.skipIf(os.name == 'nt', 'POSIX shell scripts')
class NewPythons(unittest.TestCase):
    """M2: only python3.14 or python3.15 is recent enough (python3 is Apple's old one, for example)."""

    def test_every_starter(self):
        for version in ('python3.14', 'python3.15'):
            for name in ('install.command', 'launchers/ork', 'launchers/orchestrator'):
                with self.subTest(version=version, name=name), tempfile.TemporaryDirectory() as tmp:
                    self.check(Path(tmp).resolve(), version, name)

    def check(self, root, version, name):
        engine, programs, log = root / 'engine', root / 'bin', root / 'calls.log'
        (engine / 'orchestrator').mkdir(parents=True)
        (engine / 'orchestrator' / '__init__.py').write_text('', encoding='utf-8')
        (engine / 'launchers').mkdir()
        programs.mkdir()
        (engine / name).write_bytes((ROOT / name).read_bytes())
        for program, code in (('python3', 1), (version, 0), ('open', 0)):
            path = programs / program
            path.write_text(f'#!/bin/sh\ncase "$*" in *version_info*) exit {code} ;; esac\n'
                            f'echo {program} >> "{log}"\n', encoding='utf-8')
            path.chmod(0o755)
        for tool in ('dirname', 'readlink'):               # private PATH: no real Python can be found
            os.symlink(shutil.which(tool), programs / tool)
        subprocess.run(['/bin/sh', str(engine / name)], stdin=subprocess.DEVNULL, capture_output=True, timeout=30,
                       env={'PATH': str(programs), 'ORCH_PYTHON_DIRS': ''}, cwd=str(root))
        self.assertEqual(log.read_text(encoding='utf-8').split() if log.exists() else [], [version])


if __name__ == '__main__':
    unittest.main()
