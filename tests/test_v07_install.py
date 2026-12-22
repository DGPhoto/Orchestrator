"""V07: clean installation on simulated Linux, macOS and Windows, PATH consent, git and AI assistants."""
import ast
import os
import stat
import sys
import unittest

from test_v07_support import NOW, ROOT, V07Case, installer  # noqa: I001


class CleanInstallLinux(V07Case):
    platform = 'linux'

    def test_copies_engine_launchers_icons_and_settings(self):
        (self.home / 'Desktop').mkdir()
        self.assertEqual(self.install('--yes', '--target', str(self.target)), 0, self.text)
        t = self.target
        self.assertEqual((t / 'orchestrator' / '__init__.py').read_text(), "__version__ = '4.0.0-test'\n")
        self.assertTrue((t / 'schemas' / 'project.schema.json').is_file())
        self.assertTrue((t / 'install.py').is_file())
        self.assertFalse((t / 'tests').exists(), 'development files are not installed')
        self.assertFalse((t / 'orchestrator' / '__pycache__').exists())
        for name in ('ork', 'ork.cmd'):
            self.assertEqual((t / name).read_bytes(), (ROOT / 'launchers' / name).read_bytes())
        for name in ('ork', 'launchers/ork', 'launchers/Orchestrator.command'):
            self.assertTrue((t / name).stat().st_mode & stat.S_IXUSR, name)
        manifest = self.manifest()
        self.assertEqual(manifest['version'], '4.0.0-test')
        self.assertIn('orchestrator', manifest['items'])
        self.assertEqual(self.settings()['engine_dir'], str(t))
        # menu entry and Desktop icon open the window launcher of the engine
        menu = self.home / '.local' / 'share' / 'applications' / 'orchestrator.desktop'
        desk = self.home / 'Desktop' / 'orchestrator.desktop'
        for path in (menu, desk):
            text = path.read_text()
            self.assertIn(f'Exec="{t}/launchers/Orchestrator.command"', text)
            self.assertIn('Terminal=true', text)
        self.assertEqual(sorted(manifest['shortcuts']), sorted([str(menu), str(desk)]))

    def test_doctor_runs_with_the_installed_engine_and_nothing_else_runs(self):
        self.assertEqual(self.install('--yes', '--target', str(self.target)), 0, self.text)
        [(argv, cwd)] = self.ex.runs
        self.assertEqual(argv, ['/usr/bin/python3', '-m', 'orchestrator', 'ork', 'doctor'])
        self.assertEqual(cwd, str(self.target))
        self.assertEqual(self.ex.envs[0]['PYTHONPATH'], str(self.target))
        self.assertIn('ork new-project', self.text)

    def test_path_added_to_profile_with_consent(self):
        (self.home / '.bashrc').write_text('alias ll="ls -l"', encoding='utf-8')
        self.assertEqual(self.install('--yes', '--target', str(self.target)), 0, self.text)
        for name in ('.profile', '.bashrc'):
            text = (self.home / name).read_text()
            self.assertEqual(text.count(installer.PROFILE_BEGIN), 1)
            self.assertIn(f'PATH="{self.target}:$PATH"', text)
        self.assertTrue((self.home / '.bashrc').read_text().startswith('alias ll="ls -l"\n'))
        self.assertFalse((self.home / '.zshrc').exists())
        self.assertEqual(len(self.manifest()['path']), 2)

    def test_path_block_works_in_a_shell(self):
        if os.name == 'nt':
            self.skipTest('POSIX shell profile')
        block = installer.profile_block(self.root / 'with space')
        script = block + block + 'printf %s "$PATH"'
        import subprocess
        done = subprocess.run(['sh', '-c', script], capture_output=True, text=True,
                              env={'PATH': '/usr/bin:/bin'}, timeout=30)
        self.assertEqual(done.stdout, f'{self.root}/with space:{self.root}/with space/launchers:/usr/bin:/bin')

    def test_path_not_changed_without_consent(self):
        self.answers = ['y', 'n']           # the folder is not asked with --target; icons: yes; PATH: no
        self.assertEqual(self.install('--target', str(self.target)), 0, self.text)
        self.assertFalse((self.home / '.profile').exists())
        self.assertEqual(self.manifest()['path'], [])
        self.assertIn(f'You can always use: {self.target / "ork"}', self.text)

    def test_no_answer_means_no_change(self):
        self.answers = []                   # input closed: every question gets "no"
        self.assertEqual(self.install('--target', str(self.target)), 0, self.text)
        self.assertFalse((self.home / '.profile').exists())
        self.assertEqual([a for a in self.ex.calls if 'doctor' not in a], [])

    def test_no_path_and_no_shortcuts_options(self):
        (self.home / 'Desktop').mkdir()
        self.assertEqual(self.install('--yes', '--no-path', '--no-shortcuts', '--target', str(self.target)), 0)
        self.assertFalse((self.home / '.profile').exists())
        self.assertEqual(list((self.home / 'Desktop').iterdir()), [])

    def test_asks_for_the_folder_with_a_default(self):
        self.answers = ['', 'y', 'n', 'n']
        self.assertEqual(self.install(), 0, self.text)
        self.assertIn(str(self.home / 'Orchestrator'), self.prompts[0])
        self.assertTrue((self.home / 'Orchestrator' / 'orchestrator' / '__init__.py').is_file())

    def test_translated_desktop_folder(self):
        desk = self.home / 'Scrivania'
        desk.mkdir()
        (self.root / 'config').mkdir()
        (self.root / 'config' / 'user-dirs.dirs').write_text('XDG_DESKTOP_DIR="$HOME/Scrivania"\n')
        self.assertEqual(self.install('--yes', '--target', str(self.target)), 0)
        self.assertTrue((desk / 'orchestrator.desktop').is_file())

    def test_refuses_a_folder_with_other_files(self):
        self.target.mkdir()
        (self.target / 'notes.txt').write_text('mine')
        self.assertEqual(self.install('--yes', '--target', str(self.target)), 1)
        self.assertIn('already has other files', self.text)
        self.assertEqual([p.name for p in self.target.iterdir()], ['notes.txt'])
        self.assertEqual(self.ex.calls, [])

    def test_refuses_a_folder_inside_the_download(self):
        self.assertEqual(self.install('--yes', '--target', str(self.src / 'engine')), 1)
        self.assertIn('outside the downloaded files', self.text)
        self.assertFalse((self.src / 'engine').exists())

    def test_installing_in_the_downloaded_folder_keeps_the_files(self):
        self.assertEqual(self.install('--yes', '--no-path', '--target', str(self.src)), 0, self.text)
        self.assertTrue((self.src / 'ork').is_file())
        self.assertTrue((self.src / 'tests').is_dir())
        self.assertEqual(self.manifest(self.src)['version'], '4.0.0-test')

    def test_real_release_files(self):
        """The real repository content: engine, launchers and schemas, but no tests or tools."""
        self.assertEqual(self.install('--yes', '--no-path', '--no-shortcuts', '--target', str(self.target),
                                      source=ROOT), 0, self.text)
        from orchestrator import __version__
        self.assertEqual(self.manifest()['version'], __version__)
        for name in ('orchestrator/ui/commands.py', 'supervisor_runtime/__init__.py', 'schemas/plan.schema.json',
                     'launchers/Orchestrator.command', 'ork', 'ork.cmd', 'install.cmd', 'install.command'):
            self.assertTrue((self.target / name).is_file(), name)
        for name in ('tests', 'tools', '.git', '.gitignore'):
            self.assertFalse((self.target / name).exists(), name)


class CleanInstallMac(V07Case):
    platform = 'darwin'

    def test_desktop_command_and_zprofile(self):
        (self.home / 'Desktop').mkdir()
        self.assertEqual(self.install('--yes', '--target', str(self.target)), 0, self.text)
        icon = self.home / 'Desktop' / 'Orchestrator.command'
        self.assertIn(f"exec '{self.target}/launchers/Orchestrator.command'", icon.read_text())
        self.assertTrue(icon.stat().st_mode & stat.S_IXUSR)
        self.assertIn(f'PATH="{self.target}:$PATH"', (self.home / '.zprofile').read_text())
        self.assertFalse((self.home / '.profile').exists())
        self.assertEqual(self.settings()['engine_dir'], str(self.target))
        self.assertTrue(str(self.settings_file()).startswith(str(self.home / 'Library' / 'Application Support')))
        self.assertIn(['xcode-select', '-p'], self.ex.calls)
        self.assertEqual(installer.default_target(self.computer()), str(self.home / 'Orchestrator'))


class CleanInstallWindows(V07Case):
    platform = 'win32'

    def setUp(self):
        super().setUp()
        self.which_map.update(powershell='C:\\Windows\\powershell.exe', winget='C:\\winget.exe')

    def test_shortcuts_and_path_through_powershell(self):
        self.assertEqual(self.install('--yes', '--target', str(self.target)), 0, self.text)
        ps = [argv for argv in self.ex.calls if argv[0] == 'C:\\Windows\\powershell.exe']
        self.assertEqual(len(ps), 2)
        shortcut, path = ps[0][-1], ps[1][-1]
        self.assertEqual(ps[0][1:-1], ['-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-Command'])
        self.assertIn("GetFolderPath('Desktop')", shortcut)
        self.assertIn("GetFolderPath('Programs')", shortcut)
        self.assertIn('Orchestrator.lnk', shortcut)
        self.assertIn(f'/s /k ""{self.target}\\ork.cmd""', shortcut)
        self.assertIn(f"$d = '{self.target}'", path)
        self.assertIn("'DoNotExpandEnvironmentNames'", path)
        self.assertIn('$parts += $d', path)
        self.assertIn("'ExpandString'", path)
        self.assertTrue((self.target / 'ork.cmd').is_file())
        self.assertEqual(self.settings()['engine_dir'], str(self.target))
        self.assertTrue(str(self.settings_file()).startswith(self.env['APPDATA']))
        self.assertEqual(self.manifest()['path'], ['windows'])
        self.assertEqual(self.manifest()['shortcuts'], ['windows'])
        self.assertFalse(any((self.home).rglob('*.lnk')))
        self.assertFalse((self.home / '.profile').exists())

    def test_path_refused_runs_no_registry_command(self):
        self.answers = ['y', 'n', 'n']                       # icons: yes, PATH: no, first project: no
        self.assertEqual(self.install('--target', str(self.target)), 0, self.text)
        self.assertEqual(self.ex.ran('Registry'), [])
        self.assertEqual(len(self.ex.ran('Orchestrator.lnk')), 1)
        self.assertEqual(self.manifest()['path'], [])

    def test_default_folder(self):
        self.assertEqual(installer.default_target(self.computer()), 'D:\\Orchestrator')
        del self.env['SystemDrive']
        self.assertEqual(installer.default_target(self.computer()), 'C:\\Orchestrator')

    def test_powershell_quotes(self):
        script = installer.windows_path_script("C:\\Base\\it's mine\\Orchestrator", True)
        self.assertIn("$d = 'C:\\Base\\it''s mine\\Orchestrator'", script)


class MissingGit(V07Case):
    def setUp(self):
        super().setUp()
        del self.which_map['git']

    def test_windows_winget_only_after_confirmation(self):
        self.which_map.update(winget='C:\\winget.exe', powershell='powershell.exe')
        self.answers = ['y', 'n', 'n']                       # icons: yes, PATH: no, git: no
        self.assertEqual(self.install('--target', str(self.target), platform='win32'), 0, self.text)
        self.assertEqual(self.ex.ran('Git.Git'), [])
        self.assertIn('winget install --id Git.Git -e', self.text)
        self.assertIn('https://git-scm.com', self.text)

    def test_windows_winget_after_yes(self):
        self.which_map.update(winget='C:\\winget.exe', powershell='powershell.exe')
        installed = self.root / 'pf' / 'Git' / 'cmd'

        def result(argv):
            if 'Git.Git' in argv:
                installed.mkdir(parents=True)
                (installed / 'git.exe').write_bytes(b'')
            return 0
        self.ex.result = result
        self.env['ProgramFiles'] = str(self.root / 'pf')
        self.answers = ['y', 'n', 'y']
        self.assertEqual(self.install('--target', str(self.target), platform='win32'), 0, self.text)
        self.assertIn(['C:\\winget.exe', 'install', '--id', 'Git.Git', '-e'], self.ex.calls)
        self.assertIn('git is installed.', self.text)
        doctor = [env for argv, env in zip(self.ex.calls, self.ex.envs) if 'doctor' in argv]
        # the git folder is not yet in this window's PATH: the final check gets it
        self.assertTrue(doctor[0]['PATH'].startswith(str(installed)))

    def test_windows_without_winget_shows_the_download_page(self):
        self.which_map.update(powershell='powershell.exe')
        self.assertEqual(self.install('--yes', '--target', str(self.target), platform='win32'), 0)
        self.assertEqual(self.ex.ran('Git.Git'), [])
        self.assertIn('Install git from https://git-scm.com/downloads', self.text)

    def test_mac_developer_tools_after_confirmation(self):
        self.which_map['git'] = '/usr/bin/git'       # the shim exists, the developer tools do not
        self.ex.captured = lambda argv: (2, '')
        self.answers = ['y', 'n', 'y', '']
        self.assertEqual(self.install('--target', str(self.target), platform='darwin'), 0, self.text)
        self.assertIn(['xcode-select', '--install'], self.ex.calls)
        self.assertIn('Then press Enter here. ', self.prompts)
        self.assertIn('xcode-select --install', self.text)

    def test_mac_declined(self):
        self.which_map['git'] = '/usr/bin/git'
        self.ex.captured = lambda argv: (2, '')
        self.answers = ['y', 'n', 'n']
        self.assertEqual(self.install('--target', str(self.target), platform='darwin'), 0, self.text)
        self.assertNotIn(['xcode-select', '--install'], self.ex.calls)

    def test_linux_shows_the_package_command_and_never_runs_it(self):
        self.which_map['dnf'] = '/usr/bin/dnf'
        self.answers = ['y', 'n', '']
        self.assertEqual(self.install('--target', str(self.target)), 0, self.text)
        self.assertIn('Open a terminal and type: sudo dnf install git', self.text)
        self.assertEqual(self.ex.ran('sudo'), [])
        self.assertEqual(self.ex.ran('dnf'), [])
        self.assertIn('Press Enter when git is installed (or just press Enter to skip). ', self.prompts)
        self.assertIn('git is still missing', self.text)

    def test_no_third_party_option(self):
        self.which_map.update(winget='C:\\winget.exe', powershell='powershell.exe')
        self.assertEqual(self.install('--yes', '--no-third-party', '--target', str(self.target),
                                      platform='win32'), 0)
        self.assertEqual(self.ex.ran('Git.Git'), [])


class AIAssistants(V07Case):
    def setUp(self):
        super().setUp()
        del self.which_map['claude']
        self.which_map.update(curl='/usr/bin/curl', bash='/bin/bash', npm='/usr/bin/npm')

    def test_shows_official_commands_and_installs_only_after_yes(self):
        self.answers = ['y', 'n', 'n', 'n']                  # icons, PATH, Claude Code, Codex
        self.assertEqual(self.install('--target', str(self.target)), 0, self.text)
        self.assertEqual(self.ex.ran('claude.ai'), [])
        self.assertEqual(self.ex.ran('@openai/codex'), [])
        self.assertIn('curl -fsSL https://claude.ai/install.sh | bash', self.text)
        self.assertIn('npm install -g @openai/codex', self.text)
        self.assertIn(installer.CLAUDE_DOCS, self.text)
        self.assertIn(installer.CODEX_DOCS, self.text)
        self.assertIn('Signing in is never automatic', self.text)

    def test_installs_after_yes_and_never_signs_in(self):
        self.answers = ['y', 'n', 'y', 'y']
        self.assertEqual(self.install('--target', str(self.target)), 0, self.text)
        self.assertIn(['/bin/bash', '-c', 'curl -fsSL https://claude.ai/install.sh | bash'], self.ex.calls)
        self.assertIn(['/usr/bin/npm', 'install', '-g', '@openai/codex'], self.ex.calls)
        self.assertFalse([a for a in self.ex.calls if a[0] in ('claude', 'codex') or 'login' in a])
        self.assertIn('type claude in a new terminal window', self.text)

    def test_windows_uses_powershell_installer(self):
        self.which_map.update(powershell='powershell.exe')
        del self.which_map['npm']
        self.answers = ['y', 'n', 'y']
        self.assertEqual(self.install('--target', str(self.target), platform='win32'), 0, self.text)
        self.assertEqual(self.ex.ran('irm https://claude.ai/install.ps1 | iex')[0][0], 'powershell.exe')
        self.assertIn('It needs Node.js first: https://nodejs.org', self.text)
        self.assertEqual(self.ex.ran('bash'), [])

    def test_assistant_present_installs_nothing(self):
        self.which_map['codex'] = '/usr/bin/codex'
        self.assertEqual(self.install('--yes', '--target', str(self.target)), 0)
        self.assertIn('AI assistants found: codex', self.text)
        self.assertEqual(self.ex.ran('claude.ai'), [])


class OldPython(V07Case):
    def test_too_old_stops_before_anything(self):
        for platform in ('linux', 'darwin', 'win32'):
            self.assertEqual(self.install('--yes', '--target', str(self.target), platform=platform,
                                          version_info=(3, 8, 10)), 1)
            self.assertIn('Orchestrator needs Python 3.10 or newer. This computer has Python 3.8.10.', self.text)
            self.assertIn('https://www.python.org/downloads/', self.text)
            self.assertEqual('winget install Python.Python.3.12' in self.text, platform == 'win32')
        self.assertFalse(self.target.exists())
        self.assertEqual(self.ex.calls, [])
        self.assertFalse(self.settings_file().exists())

    def test_file_is_readable_by_old_python(self):
        """Python 3.7 must be able to read install.py to say that it is too old."""
        source = (ROOT / 'install.py').read_text(encoding='utf-8')
        ast.parse(source, feature_version=(3, 7))
        if sys.version_info >= (3, 13):
            self.skipTest('feature_version below 3.7 is not supported')


class Interrupted(V07Case):
    def flaky_replace(self, failures):
        """os.replace that fails ``failures`` times when README.md is put in the engine folder."""
        real = os.replace
        left = [failures]

        def replace(src, dst):
            into_engine = '.orchestrator-new-' not in str(dst) and '.orchestrator-old-' not in str(dst)
            if str(dst).endswith('README.md') and into_engine and left[0]:
                left[0] -= 1
                raise OSError('disk full')
            return real(src, dst)
        from unittest.mock import patch
        return patch.object(installer.os, 'replace', replace)

    def leftovers(self):
        return sorted(p.name for p in self.target.iterdir() if p.name.startswith('.orchestrator-'))

    def test_failed_swap_restores_previous_files(self):
        self.assertEqual(self.install('--yes', '--no-path', '--target', str(self.target)), 0)
        before = (self.target / 'orchestrator' / 'core' / 'engine.py').read_text()
        new = self.make_release(self.root / 'download2', '4.0.1-test')
        with self.flaky_replace(1):
            self.assertEqual(self.install('--yes', '--no-path', '--target', str(self.target), source=new), 1)
        self.assertIn('could not finish', self.text)
        self.assertEqual((self.target / 'orchestrator' / 'core' / 'engine.py').read_text(), before)
        self.assertEqual((self.target / 'README.md').read_text(), 'Orchestrator 4.0.0-test\n')
        self.assertEqual(self.manifest()['version'], '4.0.0-test')
        self.assertEqual(self.leftovers(), [installer.MANIFEST])
        # running the installation again finishes the update
        self.assertEqual(self.install('--yes', '--no-path', '--target', str(self.target), source=new), 0)
        self.assertEqual(self.manifest()['version'], '4.0.1-test')

    def test_previous_files_are_kept_if_they_cannot_be_put_back(self):
        self.assertEqual(self.install('--yes', '--no-path', '--target', str(self.target)), 0)
        new = self.make_release(self.root / 'download2', '4.0.1-test')
        with self.flaky_replace(2):                      # the swap and the restore of README.md fail
            self.assertEqual(self.install('--yes', '--no-path', '--target', str(self.target), source=new), 1)
        [kept] = [name for name in self.leftovers() if name.startswith('.orchestrator-old-')]
        self.assertIn(f'the previous files are kept in {self.target / kept}', self.text)
        self.assertEqual((self.target / kept / 'README.md').read_text(), 'Orchestrator 4.0.0-test\n')
        self.assertEqual((self.target / 'orchestrator' / 'core' / 'engine.py').read_text(), '# engine 4.0.0-test\n')


if __name__ == '__main__':
    unittest.main()
