"""V07: update over an existing installation and removal, on simulated Linux, macOS and Windows."""
import json
import unittest

from test_v07_support import NOW, V07Case, installer  # noqa: I001
from orchestrator.core.util import ProcessLock
from orchestrator.ui import home


class UpdateMixin:
    """Installs version 4.0.0-test, adds projects and settings, then installs 4.0.1-test on top."""

    def first_install(self):
        (self.home / 'Desktop').mkdir(exist_ok=True)
        self.assertEqual(self.install('--yes', '--target', str(self.target)), 0, self.text)
        self.project = self.make_project(self.target / 'instances' / 'clinic')
        self.outside = self.make_project(self.root / 'elsewhere' / 'shop')
        data = home.load_settings(self.settings_file())
        data.update(default_instance=str(self.outside), colour='blue')
        home.save_settings(self.settings_file(), data)
        (self.target / 'my-notes.txt').write_text('mine', encoding='utf-8')
        # a file that the old version had and the new one does not
        (self.target / 'orchestrator' / 'old_module.py').write_text('# old\n', encoding='utf-8')
        self.new = self.make_release(self.root / 'download2', '4.0.1-test')
        (self.new / 'orchestrator' / 'core' / 'engine.py').write_text('# engine 4.0.1-test\n', encoding='utf-8')
        self.ex.calls.clear()

    def update(self, *args):
        return self.install('--yes', '--target', str(self.target), *args, source=self.new)


class Update(UpdateMixin, V07Case):
    platform = 'linux'

    def test_update_keeps_projects_settings_and_user_files(self):
        self.first_install()
        self.assertEqual(self.update(), 0, self.text)
        t = self.target
        self.assertEqual((t / 'orchestrator' / 'core' / 'engine.py').read_text(), '# engine 4.0.1-test\n')
        self.assertFalse((t / 'orchestrator' / 'old_module.py').exists(), 'old engine files are replaced')
        self.assertEqual((self.project / 'state' / 'notes.json').read_text(), '{"keep": true}')
        self.assertEqual((self.outside / 'project.json').read_text(), '{"name": "demo"}')
        self.assertEqual((t / 'my-notes.txt').read_text(), 'mine')
        settings = self.settings()
        self.assertEqual(settings['default_instance'], str(self.outside))
        self.assertEqual(settings['colour'], 'blue')
        self.assertEqual(settings['engine_dir'], str(t))
        self.assertEqual(self.manifest()['version'], '4.0.1-test')
        self.assertIn('Updated Orchestrator 4.0.0-test to 4.0.1-test', self.text)
        self.assertIn('Your projects and settings were kept.', self.text)
        self.assertEqual(sorted(p.name for p in t.iterdir() if p.name.startswith('.orchestrator-')),
                         [installer.MANIFEST])

    def test_update_does_not_ask_again_for_path_and_keeps_one_entry(self):
        self.first_install()
        self.answers = ['n']                     # only "create your first project?" is asked
        self.assertEqual(self.install('--target', str(self.target), source=self.new), 0, self.text)
        self.assertNotIn('command list (PATH), so you can type', ''.join(self.prompts))
        self.assertEqual((self.home / '.profile').read_text().count(installer.PROFILE_BEGIN), 1)
        self.assertIn('already in your command list', self.text)

    def test_update_refused_while_engine_runs(self):
        self.first_install()
        for project, name in ((self.project, 'instance.lock'), (self.outside, 'supervisor.lock')):
            lock = ProcessLock(project / name)
            self.assertTrue(lock.try_acquire())
            try:
                self.assertEqual(self.update(), installer.EXIT_BUSY)
            finally:
                lock.release()
            self.assertIn(f'Orchestrator is running for: {project}. Stop it first with: orch stop', self.text)
            self.assert_untouched()

    def test_update_refused_while_engine_is_starting(self):
        self.first_install()
        (self.project / 'state' / 'launcher.json').write_text(json.dumps({'pid': 4242, 'epoch': NOW - 5}))
        self.alive.add(4242)
        self.assertEqual(self.update(), installer.EXIT_BUSY)
        self.assert_untouched()
        # a dead process or an old record does not block the update
        self.alive.clear()
        self.assertEqual(self.update(), 0, self.text)

    def test_update_refused_while_orch_start_holds_its_lock(self):
        self.first_install()
        guard = ProcessLock(self.project / 'state' / 'launcher.lock')
        self.assertTrue(guard.try_acquire())
        try:
            self.assertEqual(self.update(), installer.EXIT_BUSY)
        finally:
            guard.release()
        self.assert_untouched()

    def test_orch_start_waits_while_the_files_change(self):
        """While the engine files are replaced, the start lock of each project is held."""
        self.first_install()
        seen = []
        real = installer.copy_engine

        def copy(c, target, previous):
            lock = ProcessLock(self.project / 'state' / 'launcher.lock')
            seen.append(lock.try_acquire())
            if seen[-1]:
                lock.release()
            return real(c, target, previous)
        from unittest.mock import patch
        with patch.object(installer, 'copy_engine', copy):
            self.assertEqual(self.update(), 0, self.text)
        self.assertEqual(seen, [False])
        lock = ProcessLock(self.project / 'state' / 'launcher.lock')
        self.assertTrue(lock.try_acquire(), 'released at the end')
        lock.release()

    def test_new_installation_ignores_projects_of_another_installation(self):
        self.first_install()
        lock = ProcessLock(self.outside / 'supervisor.lock')
        self.assertTrue(lock.try_acquire())
        self.addCleanup(lock.release)
        other = self.root / 'Second'
        self.assertEqual(self.install('--yes', '--target', str(other), source=self.new), 0, self.text)

    def assert_untouched(self):
        self.assertEqual((self.target / 'orchestrator' / 'core' / 'engine.py').read_text(), '# engine 4.0.0-test\n')
        self.assertEqual(self.manifest()['version'], '4.0.0-test')
        self.assertEqual(self.ex.calls, [])

    def test_updating_from_the_engine_folder_itself(self):
        """install.py started from the installed copy (no new download) refreshes the launchers only."""
        self.first_install()
        (self.target / 'orch').unlink()
        engine_installer = self.target / 'install.py'
        self.assertTrue(engine_installer.is_file())
        self.assertEqual(self.install('--yes', '--target', str(self.target), source=self.target), 0, self.text)
        self.assertTrue((self.target / 'orch').is_file())
        self.assertEqual((self.project / 'state' / 'notes.json').read_text(), '{"keep": true}')
        self.assertTrue((self.target / 'orchestrator' / 'old_module.py').exists())
        self.assertFalse(self.manifest()['in_place'], 'still a copied installation')
        self.assertEqual(self.install('--uninstall', '--yes', '--target', str(self.target)), 0, self.text)
        self.assertFalse((self.target / 'orchestrator').exists())
        self.assertTrue((self.project / 'project.json').is_file())


class UpdateWindows(UpdateMixin, V07Case):
    platform = 'win32'

    def setUp(self):
        super().setUp()
        self.which_map.update(powershell='powershell.exe')

    def test_update_keeps_projects_and_path(self):
        self.first_install()
        self.assertEqual(self.update(), 0, self.text)
        self.assertEqual((self.project / 'state' / 'notes.json').read_text(), '{"keep": true}')
        self.assertEqual(self.settings()['default_instance'], str(self.outside))
        self.assertEqual(self.manifest()['path'], ['windows'])
        # the PATH entry is written again (the script removes the old entry first)
        self.assertEqual(len(self.ex.ran('$parts += $d')), 1)

    def test_update_refused_while_engine_runs(self):
        self.first_install()
        lock = ProcessLock(self.project / 'instance.lock')
        self.assertTrue(lock.try_acquire())
        self.addCleanup(lock.release)
        self.assertEqual(self.update(), installer.EXIT_BUSY)
        self.assertEqual(self.ex.calls, [])


class Uninstall(UpdateMixin, V07Case):
    platform = 'linux'

    def test_removes_engine_icons_and_path_but_keeps_projects(self):
        (self.home / '.bashrc').write_text('alias ll="ls -l"\n', encoding='utf-8')
        self.first_install()
        menu = self.home / '.local' / 'share' / 'applications' / 'orchestrator.desktop'
        self.assertTrue(menu.is_file())
        self.assertEqual(self.install('--uninstall', '--yes'), 0, self.text)   # folder from the settings
        t = self.target
        for name in ('orchestrator', 'schemas', 'launchers', 'orch', 'orch.cmd', 'install.py', installer.MANIFEST):
            self.assertFalse((t / name).exists(), name)
        self.assertFalse(menu.exists())
        self.assertFalse((self.home / 'Desktop' / 'orchestrator.desktop').exists())
        self.assertNotIn(installer.PROFILE_BEGIN, (self.home / '.profile').read_text())
        self.assertEqual((self.home / '.bashrc').read_text(), 'alias ll="ls -l"\n')
        self.assertEqual((self.project / 'state' / 'notes.json').read_text(), '{"keep": true}')
        self.assertTrue((self.outside / 'project.json').is_file())
        self.assertEqual((t / 'my-notes.txt').read_text(), 'mine')
        settings = self.settings()
        self.assertNotIn('engine_dir', settings)
        self.assertEqual(settings['default_instance'], str(self.outside))
        self.assertIn('Your projects were kept in:', self.text)
        self.assertIn(str(self.project), self.text)
        self.assertIn(str(self.outside), self.text)
        self.assertIn(f'still in {t / "instances"}', self.text)
        self.assertEqual(self.ex.calls, [])

    def test_empty_folder_is_removed(self):
        self.assertEqual(self.install('--yes', '--no-path', '--target', str(self.target)), 0)
        self.assertEqual(self.install('--uninstall', '--yes', '--target', str(self.target)), 0, self.text)
        self.assertFalse(self.target.exists())

    def test_asks_before_removing(self):
        self.first_install()
        self.answers = ['n']
        self.assertEqual(self.install('--uninstall', '--target', str(self.target)), 1)
        self.assertIn('Nothing was removed.', self.text)
        self.assertTrue((self.target / 'orchestrator').is_dir())
        self.assertIn(installer.PROFILE_BEGIN, (self.home / '.profile').read_text())

    def test_refused_while_engine_runs(self):
        self.first_install()
        lock = ProcessLock(self.project / 'instance.lock')
        self.assertTrue(lock.try_acquire())
        self.addCleanup(lock.release)
        self.assertEqual(self.install('--uninstall', '--yes'), installer.EXIT_BUSY)
        self.assertIn('Stop it first with: orch stop', self.text)
        self.assertTrue((self.target / 'orchestrator').is_dir())

    def test_no_installation_found(self):
        self.target.mkdir()
        (self.target / 'orchestrator').mkdir()
        self.assertEqual(self.install('--uninstall', '--yes', '--target', str(self.target)), 1)
        self.assertIn('No Orchestrator installation was found', self.text)
        self.assertTrue((self.target / 'orchestrator').is_dir())

    def test_manifest_cannot_point_outside_the_folder(self):
        self.assertEqual(self.install('--yes', '--no-path', '--target', str(self.target)), 0)
        victim = self.root / 'victim'
        victim.mkdir()
        manifest = self.manifest()
        manifest['items'] += ['../victim', str(victim), 'instances', '..']
        manifest['shortcuts'] = [str(victim / 'important.txt')]
        (victim / 'important.txt').write_text('keep')
        installer.write_manifest(self.target, manifest)
        self.make_project(self.target / 'instances' / 'p')
        self.assertEqual(self.install('--uninstall', '--yes', '--target', str(self.target)), 0, self.text)
        self.assertEqual((victim / 'important.txt').read_text(), 'keep')
        self.assertTrue((self.target / 'instances' / 'p' / 'project.json').is_file())

    def test_installed_in_the_downloaded_folder_keeps_the_files(self):
        self.assertEqual(self.install('--yes', '--no-path', '--target', str(self.src)), 0, self.text)
        self.assertTrue(self.manifest(self.src)['in_place'])
        self.assertEqual(self.install('--uninstall', '--yes', '--target', str(self.src)), 0, self.text)
        self.assertFalse((self.src / 'orch').exists())
        self.assertFalse((self.src / installer.MANIFEST).exists())
        self.assertTrue((self.src / 'orchestrator' / '__init__.py').is_file())
        self.assertTrue((self.src / 'tests').is_dir())
        self.assertIn('Delete that folder yourself', self.text)


class UninstallMac(UpdateMixin, V07Case):
    platform = 'darwin'

    def test_removes_desktop_command_and_zprofile_entry(self):
        (self.home / '.zprofile').write_text('export A=1\n', encoding='utf-8')
        self.first_install()
        icon = self.home / 'Desktop' / 'Orchestrator.command'
        self.assertTrue(icon.is_file())
        self.assertEqual(self.install('--uninstall', '--yes'), 0, self.text)
        self.assertFalse(icon.exists())
        self.assertEqual((self.home / '.zprofile').read_text(), 'export A=1\n')
        self.assertFalse((self.target / 'orchestrator').exists())
        self.assertTrue((self.project / 'project.json').is_file())


class UninstallWindows(UpdateMixin, V07Case):
    platform = 'win32'

    def setUp(self):
        super().setUp()
        self.which_map.update(powershell='powershell.exe')

    def test_removes_shortcuts_and_path_through_powershell(self):
        self.first_install()
        self.assertEqual(self.install('--uninstall', '--yes'), 0, self.text)
        ps = [argv[-1] for argv in self.ex.calls if argv[0] == 'powershell.exe']
        self.assertEqual(len(ps), 2)
        self.assertIn("Remove-Item -LiteralPath (Join-Path $dir 'Orchestrator.lnk')", ps[0])
        self.assertIn(f"$d = '{self.target}'", ps[1])
        self.assertNotIn('$parts += $d', ps[1])
        self.assertIn("SetValue('Path'", ps[1])
        self.assertFalse((self.target / 'orch.cmd').exists())
        self.assertTrue((self.project / 'project.json').is_file())

    def test_path_left_alone_if_it_was_never_added(self):
        self.answers = ['n', 'n']
        self.assertEqual(self.install('--target', str(self.target)), 0, self.text)
        self.ex.calls.clear()
        self.assertEqual(self.install('--uninstall', '--yes'), 0, self.text)
        self.assertEqual(self.ex.ran('Registry'), [])


if __name__ == '__main__':
    unittest.main()
