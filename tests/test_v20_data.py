"""V20 (X07, X09): an update or a removal never deletes data of the person and never runs while an engine
of this installation is in use.

* X07: a project folder inside the engine files is refused; only files listed (unchanged) in the
  installation inventory are deleted, everything else is moved to kept-files; replacing a changed engine
  file needs a yes; a manifest of the previous version (no inventory) deletes nothing.
* X09: a project chosen with ORCH_INSTANCE is checked like the others; two installations cannot run at
  the same time in one folder.

Simulated Linux, macOS and Windows; temporary folders only; nothing is run (recorded executor).
"""
import json
import unittest

from test_v07_support import NOW, V07Case, installer  # noqa: I001
from orchestrator.core.util import ProcessLock
from orchestrator.ui import home


class Base(V07Case):
    def make_release(self, folder, version):
        """The V07 release plus the examples/ and docs/ folders of a real one."""
        folder = super().make_release(folder, version)
        (folder / 'examples' / 'generic').mkdir(parents=True)
        (folder / 'examples' / 'generic' / 'project.json').write_text('{"name": "example"}', encoding='utf-8')
        (folder / 'docs').mkdir()
        (folder / 'docs' / 'guide.md').write_text(f'Guide {version}\n', encoding='utf-8')
        return folder

    def first_install(self, *args):
        (self.home / 'Desktop').mkdir(exist_ok=True)
        self.assertEqual(self.install('--yes', '--target', str(self.target), *args), 0, self.text)
        self.new = self.make_release(self.root / 'download2', '4.0.1-test')
        (self.new / 'orchestrator' / 'core' / 'engine.py').write_text('# engine 4.0.1-test\n', encoding='utf-8')
        self.ex.calls.clear()

    def update(self, *args, yes=True):
        return self.install(*(('--yes',) if yes else ()), '--target', str(self.target), *args, source=self.new)

    def uninstall(self, yes=True):
        return self.install('--uninstall', *(('--yes',) if yes else ()), '--target', str(self.target))

    def project(self, folder, project_dir=None):
        folder.mkdir(parents=True, exist_ok=True)
        data = {'name': 'demo'}
        if project_dir is not None:
            data['storage'] = {'mode': 'local', 'project_dir': str(project_dir)}
        (folder / 'project.json').write_text(json.dumps(data), encoding='utf-8')
        return folder

    def document(self, path, text='my work'):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')
        return path

    def kept(self):
        """Every file in kept-files, by its path relative to the dated folder."""
        found = {}
        base = self.target / installer.KEPT
        for path in sorted(base.rglob('*')) if base.is_dir() else []:
            if path.is_file():
                found[path.relative_to(base).as_posix().split('/', 1)[1]] = path.read_text(encoding='utf-8')
        return found

    def engine_version(self):
        return self.manifest()['version']


class ProjectInsideEngineFiles(Base):
    """X07: the case of the review, on the three systems: storage.project_dir under examples/."""

    def check_platform(self, platform):
        self.platform = platform
        if platform == 'win32':
            self.which_map.update(powershell='powershell.exe')
        self.first_install()
        work = self.document(self.target / 'examples' / 'project' / 'work')
        self.project(self.target / 'instances' / 'one', project_dir=work.parent)
        # every answer is "no", no --yes: the update must not go ahead
        self.answers = ['n'] * 10
        self.assertEqual(self.update(yes=False), 1, self.text)
        self.assertIn('is inside', self.text)
        self.assertEqual(work.read_text(), 'my work')
        self.assertEqual(self.engine_version(), '4.0.0-test')
        # with --yes it is refused as well: the project folder has to move first
        self.assertEqual(self.update(), 1, self.text)
        self.assertEqual(work.read_text(), 'my work')
        self.assertEqual(self.uninstall(), 1, self.text)
        self.assertEqual(work.read_text(), 'my work')
        self.assertTrue((self.target / 'orchestrator').is_dir())
        self.assertEqual(self.ex.calls, [])

    def test_linux(self):
        self.check_platform('linux')

    def test_macos(self):
        self.check_platform('darwin')

    def test_windows(self):
        self.check_platform('win32')

    def test_default_project_inside_engine_files(self):
        self.first_install()
        inside = self.project(self.target / 'docs' / 'my-project')
        home.set_default_instance(self.settings_file(), inside)
        self.assertEqual(self.update(), 1, self.text)
        self.assertIn(str(inside), self.text)
        self.assertTrue((inside / 'project.json').is_file())

    def test_project_chosen_with_orch_instance(self):
        self.first_install()
        outside = self.project(self.root / 'elsewhere', project_dir=self.target / 'orchestrator' / 'data')
        data = self.document(self.target / 'orchestrator' / 'data' / 'sheet.csv')
        self.env['ORCH_INSTANCE'] = str(outside)
        self.assertEqual(self.update(), 1, self.text)
        self.assertEqual(self.uninstall(), 1, self.text)
        self.assertEqual(data.read_text(), 'my work')

    def test_engine_folder_inside_a_project_folder(self):
        self.project(self.root / 'p', project_dir=self.root)
        home.set_default_instance(self.settings_file(), self.root / 'p')
        self.assertEqual(self.install('--yes', '--target', str(self.target)), 1, self.text)
        self.assertIn('is inside the project folder', self.text)
        self.assertFalse(self.target.exists())

    def test_relative_project_dir_and_other_folders_are_fine(self):
        self.first_install()
        self.project(self.target / 'instances' / 'one', project_dir='files')     # instances/one/files
        self.project(self.root / 'two', project_dir=self.root / 'my files')
        home.set_default_instance(self.settings_file(), self.root / 'two')
        self.assertEqual(self.update(), 0, self.text)
        self.assertEqual(self.engine_version(), '4.0.1-test')


class OnlyInstalledFilesAreDeleted(Base):
    """X07, the whole class of the defect: projects unknown to the installation are protected too."""

    def test_update_moves_unknown_files_and_deletes_only_unchanged_installed_files(self):
        self.first_install()
        unknown = self.document(self.target / 'examples' / 'somebody' / 'notes.txt', 'unknown project')
        extra = self.document(self.target / 'docs' / 'extra.md', 'my page')
        cache = self.document(self.target / 'orchestrator' / '__pycache__' / 'engine.cpython-312.pyc', 'x')
        self.assertEqual(self.update(), 0, self.text)
        self.assertEqual((self.target / 'orchestrator' / 'core' / 'engine.py').read_text(), '# engine 4.0.1-test\n')
        self.assertFalse((self.target / 'examples' / 'somebody').exists())
        self.assertFalse(cache.exists(), 'Python caches are not data')
        self.assertFalse(extra.exists())
        kept = self.kept()
        self.assertEqual(kept['examples/somebody/notes.txt'], 'unknown project')
        self.assertEqual(kept['docs/extra.md'], 'my page')
        self.assertNotIn('orchestrator/core/engine.py', kept, 'unchanged engine files are simply replaced')
        self.assertIn('moved to', self.text)
        self.assertIn('nothing was deleted', self.text)
        self.assertFalse(unknown.exists())

    def test_changed_engine_file_is_replaced_only_after_a_yes(self):
        self.first_install()
        readme = self.target / 'README.md'
        readme.write_text('my edited readme', encoding='utf-8')
        self.answers = ['n']
        self.assertEqual(self.update(yes=False), 1, self.text)
        self.assertIn('README.md', self.text)
        self.assertIn('Nothing was changed.', self.text)
        self.assertEqual(readme.read_text(), 'my edited readme')
        self.assertEqual(self.engine_version(), '4.0.0-test')
        self.assertEqual(self.ex.calls, [])
        self.answers = []                                     # end of input is a no
        self.assertEqual(self.update(yes=False), 1, self.text)
        self.assertEqual(readme.read_text(), 'my edited readme')
        self.answers = ['', 'maybe', 'y', 'n']                # only an explicit yes; then "first project": no
        self.assertEqual(self.update(yes=False), 0, self.text)
        self.assertEqual(readme.read_text(), 'Orchestrator 4.0.1-test\n')
        self.assertEqual(self.kept()['README.md'], 'my edited readme')
        self.assertIn('Please type y (yes) or n (no).', self.text)

    def test_uninstall_moves_unknown_and_changed_files(self):
        self.first_install()
        engine = self.target / 'orchestrator' / 'core' / 'engine.py'
        engine.write_text('# my fix\n', encoding='utf-8')
        self.document(self.target / 'examples' / 'somebody' / 'notes.txt', 'unknown project')
        self.assertEqual(self.uninstall(), 0, self.text)
        self.assertFalse((self.target / 'orchestrator').exists())
        self.assertFalse((self.target / 'examples').exists())
        kept = self.kept()
        self.assertEqual(kept, {'orchestrator/core/engine.py': '# my fix\n',
                                'examples/somebody/notes.txt': 'unknown project'})
        self.assertIn('were changed after the installation', self.text)
        self.assertTrue((self.target / installer.KEPT).is_dir(), 'the folder stays with the kept files')

    def test_link_among_the_engine_files_is_never_followed(self):
        self.first_install()
        mine = self.document(self.root / 'my documents' / 'letter.txt')
        try:
            (self.target / 'docs' / 'linked').symlink_to(mine.parent, target_is_directory=True)
        except OSError:
            self.skipTest('links need a privilege on this system')
        self.assertEqual(self.uninstall(), 0, self.text)
        self.assertEqual(mine.read_text(), 'my work')

    def test_inventory_cannot_name_files_outside(self):
        self.first_install()
        victim = self.document(self.root / 'victim.txt', 'keep')
        manifest = self.manifest()
        digest = installer._sha256(victim)
        manifest['files'].update({'../victim.txt': digest, str(victim): digest, 'instances/x': digest})
        manifest['items'] += [installer.KEPT, '.orchestrator-old-x']
        installer.write_manifest(self.target, manifest)
        self.document(self.target / 'instances' / 'x', 'keep')
        earlier = self.document(self.target / installer.KEPT / 'earlier' / 'a.txt', 'kept before')
        backup = self.document(self.target / '.orchestrator-old-x' / 'b.txt', 'kept after a failure')
        self.assertEqual(self.uninstall(), 0, self.text)
        self.assertEqual(victim.read_text(), 'keep')
        self.assertEqual((self.target / 'instances' / 'x').read_text(), 'keep')
        self.assertEqual(earlier.read_text(), 'kept before')
        self.assertEqual(backup.read_text(), 'kept after a failure')

    def test_failed_swap_still_deletes_nothing_unknown(self):
        self.first_install()
        self.document(self.target / 'docs' / 'extra.md', 'my page')
        from unittest.mock import patch
        real = installer.os.replace

        def replace(src, dst):
            if str(dst).endswith('README.md') and '.orchestrator-' not in str(dst):
                raise OSError('disk full')
            return real(src, dst)
        with patch.object(installer.os, 'replace', replace):
            self.assertEqual(self.update(), 1, self.text)
        self.assertEqual((self.target / 'docs' / 'extra.md').read_text(), 'my page')
        self.assertEqual(self.engine_version(), '4.0.0-test')


class ManifestOfThePreviousVersion(Base):
    """A manifest written before the inventory existed: nothing can be proven to be an engine file, so
    nothing is deleted (only Python caches)."""

    def make_legacy(self):
        self.first_install()
        manifest = self.manifest()
        del manifest['files']
        del manifest['shortcut_files']
        installer.write_manifest(self.target, manifest)

    def test_update(self):
        self.make_legacy()
        self.assertEqual(self.update(), 0, self.text)
        self.assertEqual(self.engine_version(), '4.0.1-test')
        self.assertIn('earlier installation that did not record its files', self.text)
        self.assertEqual(self.kept()['orchestrator/core/engine.py'], '# engine 4.0.0-test\n')
        self.assertIn('files', self.manifest(), 'the new manifest has the inventory')
        # the next update deletes the unchanged files of the inventory
        before = set(self.kept())
        self.assertEqual(self.update(), 0, self.text)
        self.assertEqual(set(self.kept()), before)

    def test_uninstall(self):
        self.make_legacy()
        self.assertEqual(self.uninstall(), 0, self.text)
        self.assertFalse((self.target / 'orchestrator').exists())
        self.assertEqual(self.kept()['orchestrator/core/engine.py'], '# engine 4.0.0-test\n')
        self.assertFalse((self.home / 'Desktop' / 'orchestrator.desktop').exists(),
                         'an icon with the text of the installation is still recognised')


class EngineInUse(Base):
    """X09."""

    def test_project_chosen_with_orch_instance_is_checked(self):
        self.first_install()
        external = self.project(self.root / 'external')
        self.env['ORCH_INSTANCE'] = str(external)
        lock = ProcessLock(external / 'instance.lock')
        self.assertTrue(lock.try_acquire())
        try:
            self.assertEqual(self.update(), installer.EXIT_BUSY, self.text)
            self.assertIn(f'Orchestrator is running for: {external}', self.text)
            self.assertEqual(self.uninstall(), installer.EXIT_BUSY, self.text)
        finally:
            lock.release()
        self.assertEqual(self.engine_version(), '4.0.0-test')
        self.assertEqual(self.ex.calls, [])
        self.assertEqual(self.update(), 0, self.text)

    def test_starting_engine_of_orch_instance_is_checked(self):
        self.first_install()
        external = self.project(self.root / 'external')
        (external / 'state').mkdir()
        (external / 'state' / 'launcher.json').write_text(json.dumps({'pid': 77, 'epoch': NOW - 1}))
        self.alive.add(77)
        self.env['ORCH_INSTANCE'] = str(external)
        self.assertEqual(self.update(), installer.EXIT_BUSY, self.text)

    def test_one_installation_at_a_time(self):
        self.first_install()
        other = ProcessLock(self.target / installer.INSTALL_LOCK)
        self.assertTrue(other.try_acquire())
        try:
            self.assertEqual(self.update(), installer.EXIT_BUSY, self.text)
            self.assertIn('Another installation, update or removal', self.text)
            self.assertEqual(self.uninstall(), installer.EXIT_BUSY, self.text)
        finally:
            other.release()
        self.assertEqual(self.engine_version(), '4.0.0-test')
        self.assertEqual(self.update(), 0, self.text)
        self.assertFalse((self.target / installer.INSTALL_LOCK).exists(), 'no lock file left behind')


if __name__ == '__main__':
    unittest.main()
