"""V11: the installation prepares the automatic updates, keeps the choices of the person, and removes only its files."""
import json
import unittest

from test_v07_support import ROOT, V07Case  # noqa: I001  (sets up the test environment first)
from orchestrator.ui import updates
from supervisor_runtime import updates as engine_updates
from supervisor_runtime.local import Lock, read, write

SHA = '%040x' % 7


class Install(V07Case):
    def setup_engine(self, *extra, platform=None, **over):
        return self.install('--yes', '--no-path', '--no-shortcuts', '--target', str(self.target), *extra,
                            platform=platform, **over)

    @property
    def path(self):
        return self.target / 'supervisor.json'

    def downloaded(self, version='4.1.0'):
        """A version installed by an automatic update."""
        root = self.target / 'updates'
        folder = root / 'engines' / (version + '-' + SHA)
        (folder / 'orchestrator').mkdir(parents=True)
        (folder / 'orchestrator' / '__init__.py').write_text('', encoding='utf-8')
        record = {'tag': 'engine/' + version, 'sha': SHA, 'path': str(folder)}
        write(root / engine_updates.POINTER_FILE, record)
        write(root / engine_updates.STATE_FILE, {'schema': 1, 'phase': 'IDLE', 'current': record,
                                                 'failed': ['engine/4.0.9']})
        for name in ('update.lock', 'switch.lock', 'uses.lock'):
            (root / name).write_text('', encoding='utf-8')
        (root / 'mirror.git' / 'objects').mkdir(parents=True)
        packed = root / 'mirror.git' / 'objects' / 'pack'
        packed.write_text('x', encoding='utf-8')
        packed.chmod(0o444)                              # git makes its files read-only
        return root

    def test_settings_have_the_right_paths(self):
        self.assertEqual(self.setup_engine(), 0, self.text)
        self.assertEqual(read(self.path), {
            'schema': 1, 'auto_update': True, 'update_channel': 'stable', 'release_poll_seconds': 3600,
            'repository': updates.REPOSITORY, 'runtime': str(self.target / 'updates'),
            'python': '/usr/bin/python3', 'git': '/usr/bin/git'})
        policy = updates.read_policy(self.target)
        self.assertTrue(policy.auto)
        self.assertFalse(policy.damaged)

    def test_windows_and_mac(self):
        for platform in ('win32', 'darwin'):
            with self.subTest(platform=platform):
                self.target = self.root / platform
                python = 'C:\\Python312\\python.exe' if platform == 'win32' else '/usr/local/bin/python3'
                self.assertEqual(self.setup_engine(platform=platform, python=python), 0, self.text)
                self.assertEqual(read(self.path)['python'], python)
                self.assertEqual(read(self.path)['runtime'], str(self.target / 'updates'))

    def test_a_new_installation_keeps_the_choices(self):
        self.assertEqual(self.setup_engine(), 0)
        updates.change_settings(self.target, auto=False, channel='preview', asked=True)
        write(self.path, {**read(self.path), 'release_poll_seconds': 7200})
        self.assertEqual(self.setup_engine(python='/opt/python3'), 0, self.text)
        data = read(self.path)
        self.assertEqual((data['auto_update'], data['update_channel'], data['release_poll_seconds'], data['asked']),
                         (False, 'preview', 7200, True))
        self.assertEqual(data['python'], '/opt/python3')

    def test_damaged_settings_are_kept_aside(self):
        self.assertEqual(self.setup_engine(), 0)
        self.path.write_text('{', encoding='utf-8')
        self.assertEqual(self.setup_engine(), 0, self.text)
        self.assertIn('ork settings', self.text)
        self.assertEqual(self.path.with_name('supervisor.json.damaged').read_text(encoding='utf-8'), '{')
        self.assertFalse(updates.read_policy(self.target).damaged)

    def test_the_version_just_installed_is_the_one_that_starts(self):
        self.assertEqual(self.setup_engine(), 0)
        root = self.downloaded()
        self.assertIsNotNone(engine_updates.selected_engine(root))
        self.assertEqual(self.setup_engine(), 0, self.text)
        self.assertIsNone(engine_updates.selected_engine(root))
        self.assertEqual(engine_updates.read_journal(root)['failed'], ['engine/4.0.9'])

    def test_not_while_an_update_is_being_installed(self):
        self.assertEqual(self.setup_engine(), 0)
        root = self.downloaded()
        lock = Lock(root / 'update.lock')
        self.assertTrue(lock.acquire())
        self.addCleanup(lock.release)
        before = self.manifest()
        self.src = self.make_release(self.root / 'newer', '4.2.0-test')
        for extra in ((), ('--uninstall',)):
            self.assertEqual(self.setup_engine(*extra), 3)
            self.assertIn('installing an update by itself', self.text)
        self.assertEqual(self.manifest(), before)
        self.assertIsNotNone(engine_updates.selected_engine(root))

    def test_removal(self):
        self.assertEqual(self.setup_engine(), 0)
        self.downloaded()
        self.assertEqual(self.setup_engine('--uninstall'), 0, self.text)
        self.assertFalse(self.target.exists(), sorted(self.target.rglob('*')) if self.target.exists() else '')

    def test_removal_leaves_the_files_of_the_person(self):
        self.assertEqual(self.setup_engine(), 0)
        root = self.downloaded()
        (root / 'notes.txt').write_text('mine', encoding='utf-8')
        (root / 'engines' / 'my-copy').mkdir()
        self.assertEqual(self.setup_engine('--uninstall'), 0, self.text)
        self.assertEqual(sorted(p.relative_to(root).as_posix() for p in root.rglob('*')),
                         ['engines', 'engines/my-copy', 'notes.txt'])

    def test_example_and_guide_have_no_personal_names(self):
        example = json.loads((ROOT / 'examples' / 'generic' / 'supervisor.json').read_text(encoding='utf-8'))
        self.assertEqual(set(example), set(updates.new_settings(self.target)))
        self.assertEqual((example['auto_update'], example['update_channel']), (True, 'stable'))
        guide = (ROOT / 'docs' / 'RC7-OPERATIONS.md').read_text(encoding='utf-8')
        for command in ('ork update', 'ork settings', 'supervisor.json'):
            self.assertIn(command, guide)


if __name__ == '__main__':
    unittest.main()
