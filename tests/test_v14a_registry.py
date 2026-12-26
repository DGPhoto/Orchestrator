"""V14A: the registry of projects — format, atomic saving, damaged files, V03 conversion, locking."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import helpers  # noqa: F401  (audit guard: no real AI tools, no real home)
from orchestrator.core import projects as P
from orchestrator.core.util import ProcessLock

T0 = 1_800_000_000.0        # a fixed time: 2027-01-15T08:00:00Z


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / 'data' / 'projects.json'

    def sample(self):
        reg = P.Registry('linux')
        reg.add('alpha', '/srv/orkestrator/projects/alpha', '/work/alpha')
        reg.add('Beta', '/srv/orkestrator/projects/Beta')
        reg.mark_used('alpha', T0)
        return reg

    def write(self, text):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(text, encoding='utf-8')


class Content(Base):
    def test_round_trip(self):
        P.save_registry(self.path, self.sample())
        data = json.loads(self.path.read_text(encoding='utf-8'))
        self.assertEqual(data, {
            'version': 1, 'last_used': 'alpha',
            'projects': {
                'alpha': {'instance': '/srv/orkestrator/projects/alpha', 'project_dir': '/work/alpha',
                          'last_used': '2027-01-15T08:00:00Z'},
                'Beta': {'instance': '/srv/orkestrator/projects/Beta', 'project_dir': None, 'last_used': None}}})
        reg = P.load_registry(self.path, 'linux')
        self.assertEqual(reg.names(), ['alpha', 'Beta'])
        self.assertEqual(reg.get('ALPHA').project_dir, '/work/alpha')
        self.assertEqual(reg.last_project().name, 'alpha')
        self.assertIsNone(reg.converted_from)

    def test_missing_file_is_an_empty_registry(self):
        reg = P.load_registry(self.path, 'linux')
        self.assertEqual(len(reg), 0)
        self.assertFalse(self.path.exists())

    def test_names_are_unique_ignoring_case_and_folders_are_not_shared(self):
        reg = self.sample()
        with self.assertRaises(P.ProjectExists):
            reg.add('ALPHA', '/elsewhere')
        with self.assertRaises(P.ProjectExists) as ctx:
            reg.add('gamma', '/srv/orkestrator/projects/alpha/')
        self.assertIn('alpha', str(ctx.exception))
        with self.assertRaises(P.ProjectsError):
            reg.add('gamma', 'relative/folder')
        with self.assertRaises(P.ProjectsError):
            reg.add('gamma', '/abs', 'relative')
        with self.assertRaises(P.UnknownProject) as ctx:
            reg.get('nothing')
        self.assertEqual(str(ctx.exception), 'There is no project called "nothing". Known projects: alpha, Beta.')

    def test_last_use_comes_from_the_given_time_and_remove_forgets(self):
        reg = self.sample()
        reg.mark_used('beta', T0 + 60)
        self.assertEqual(reg.last_used, 'Beta')
        self.assertEqual(reg.get('Beta').last_used, '2027-01-15T08:01:00Z')
        reg.remove('BETA')
        self.assertIsNone(reg.last_used)
        self.assertIsNone(reg.last_project())
        reg.set_project_dir('alpha', None)
        self.assertIsNone(reg.get('alpha').project_dir)

    def test_keys_of_newer_versions_are_kept(self):
        self.write(json.dumps({'version': 1, 'last_used': None, 'colour': 'blue', 'projects': {
            'alpha': {'instance': '/i/alpha', 'project_dir': None, 'last_used': None, 'pinned': True}}}))
        reg = P.load_registry(self.path, 'linux')
        reg.mark_used('alpha', T0)
        P.save_registry(self.path, reg)
        data = json.loads(self.path.read_text(encoding='utf-8'))
        self.assertEqual(data['colour'], 'blue')
        self.assertTrue(data['projects']['alpha']['pinned'])

    def test_byte_order_mark_is_accepted(self):
        P.save_registry(self.path, self.sample())
        self.path.write_bytes(b'\xef\xbb\xbf' + self.path.read_bytes())
        self.assertEqual(P.load_registry(self.path, 'linux').names(), ['alpha', 'Beta'])

    def test_last_used_name_no_longer_registered_is_ignored(self):
        self.write(json.dumps({'version': 1, 'last_used': 'gone', 'projects': {
            'alpha': {'instance': '/i/alpha'}}}))
        reg = P.load_registry(self.path, 'linux')
        self.assertIsNone(reg.last_project())


class Damaged(Base):
    BROKEN = [
        ('', 'not valid JSON'), ('{', 'not valid JSON'), ('[1]', 'not a JSON object'),
        ('{"version": "1", "projects": {}}', 'no format version'),
        ('{"version": 1}', 'no "projects" object'),
        ('{"version": 1, "projects": {"a b": {"instance": "/x"}}}', 'not valid'),
        ('{"version": 1, "projects": {"a": 3}}', 'not an object'),
        ('{"version": 1, "projects": {"a": {"instance": "rel"}}}', 'no full instance folder'),
        ('{"version": 1, "projects": {"a": {"instance": "/x", "project_dir": 5}}}', 'not a full path'),
        ('{"version": 1, "projects": {"a": {"instance": "/x", "last_used": 5}}}', 'not a time'),
        ('{"version": 1, "projects": {"a": {"instance": "/x"}, "A": {"instance": "/y"}}}', 'twice'),
        ('{"version": 1, "last_used": 4, "projects": {}}', 'not a name'),
    ]

    def test_damaged_file_is_a_clear_error_and_is_left_untouched(self):
        for text, reason in self.BROKEN:
            self.write(text)
            with self.assertRaises(P.RegistryDamaged, msg=text) as ctx:
                P.load_registry(self.path, 'linux')
            message = str(ctx.exception)
            self.assertIn(reason, message)
            self.assertIn(str(self.path), message)
            self.assertIn('Nothing was changed', message)
            self.assertEqual(self.path.read_text(encoding='utf-8'), text)

    def test_binary_file(self):
        self.path.parent.mkdir(parents=True)
        self.path.write_bytes(b'\xff\xfe\x00garbage')
        with self.assertRaises(P.RegistryDamaged) as ctx:
            P.load_registry(self.path, 'linux')
        self.assertIn('not text', str(ctx.exception))

    def test_newer_version_is_not_read_nor_overwritten(self):
        text = '{"version": 2, "projects": {}}'
        self.write(text)
        with self.assertRaises(P.RegistryTooNew) as ctx:
            P.load_registry(self.path, 'linux')
        # A healthy file: the only advice is to update.
        self.assertNotIsInstance(ctx.exception, P.RegistryDamaged)
        message = str(ctx.exception)
        self.assertIn('newer version', message)
        self.assertIn('Update Orkestrator', message)
        self.assertIn(str(self.path), message)
        advice = message.replace(str(self.path), '').lower()       # the temporary folder name is random
        self.assertNotIn('repair', advice)
        self.assertNotIn('damaged', advice)
        with self.assertRaises(P.RegistryTooNew):
            P.save_registry(self.path, self.sample())
        with self.assertRaises(P.RegistryTooNew):
            P.update_registry(self.path, lambda reg: reg.add('x', '/i/x'), 'linux')
        self.assertEqual(self.path.read_text(encoding='utf-8'), text)

    def files(self):
        return {p.name: p.read_bytes() for p in self.path.parent.iterdir() if not p.name.endswith('.lock')}

    def test_repair_never_replaces_a_file_of_a_newer_version(self):
        P.save_registry(self.path, self.sample())
        P.save_registry(self.path, self.sample())                  # a valid backup exists
        self.write('{"version": 2, "projects": {"a": {}, "b": {}, "c": {}}}')
        before = self.files()
        with self.assertRaises(P.RegistryTooNew) as ctx:
            P.repair_registry(self.path, T0, 'linux')
        self.assertNotIn('repair', str(ctx.exception).replace(str(self.path), '').lower())
        self.assertEqual(self.files(), before)                     # same bytes, no .damaged-* file

    def test_repair_checks_the_version_again_once_it_has_the_lock(self):
        self.write('{damaged')
        other = ProcessLock(self.path.parent / 'projects.json.lock')
        self.assertTrue(other.try_acquire())
        self.addCleanup(other.release)
        newer = b'{"version": 2, "projects": {}}'

        def newer_program_writes(seconds):
            self.path.write_bytes(newer)
            other.release()

        with self.assertRaises(P.RegistryTooNew):
            P.repair_registry(self.path, T0, 'linux', wait=1.0, clock=lambda: 0.0, sleep=newer_program_writes)
        self.assertEqual(self.files(), {'projects.json': newer})

    def test_repair_with_a_backup_of_a_newer_version_changes_nothing(self):
        # Starting from an empty registry would hide the projects that updating can recover.
        self.write('{damaged')
        P.backup_path(self.path).write_text('{"version": 2, "projects": {"a": {}}}', encoding='utf-8')
        before = self.files()
        with self.assertRaises(P.RegistryTooNew) as ctx:
            P.repair_registry(self.path, T0, 'linux')
        self.assertIn(str(P.backup_path(self.path)), str(ctx.exception))
        self.assertIn('Update Orkestrator', str(ctx.exception))
        self.assertEqual(self.files(), before)

    def test_saving_never_replaces_a_damaged_file(self):
        self.write('{broken')
        with self.assertRaises(P.RegistryDamaged):
            P.save_registry(self.path, self.sample())
        self.assertEqual(self.path.read_text(encoding='utf-8'), '{broken')

    def test_each_save_keeps_the_previous_good_file(self):
        first = self.sample()
        P.save_registry(self.path, first)
        good = self.path.read_bytes()
        self.assertFalse(P.backup_path(self.path).exists())
        first.add('gamma', '/i/gamma')
        P.save_registry(self.path, first)
        self.assertEqual(P.backup_path(self.path).read_bytes(), good)
        # The message for a damaged file names the backup.
        self.write('oops')
        with self.assertRaises(P.RegistryDamaged) as ctx:
            P.load_registry(self.path, 'linux')
        self.assertIn(str(P.backup_path(self.path)), str(ctx.exception))

    def test_repair_keeps_the_damaged_file_and_uses_the_backup(self):
        reg = self.sample()
        P.save_registry(self.path, reg)
        reg.add('gamma', '/i/gamma')
        P.save_registry(self.path, reg)            # backup: alpha and Beta
        self.write('{damaged')
        repaired, kept = P.repair_registry(self.path, T0, 'linux')
        self.assertEqual(repaired.names(), ['alpha', 'Beta'])
        self.assertEqual(kept.read_text(encoding='utf-8'), '{damaged')
        self.assertTrue(kept.name.startswith('projects.json.damaged-20270115T080000'))
        self.assertEqual(P.load_registry(self.path, 'linux').names(), ['alpha', 'Beta'])
        # A second damage at the same time keeps both damaged copies.
        self.write('{again')
        _, kept2 = P.repair_registry(self.path, T0, 'linux')
        self.assertNotEqual(kept, kept2)
        self.assertEqual(kept.read_text(encoding='utf-8'), '{damaged')
        self.assertEqual(kept2.read_text(encoding='utf-8'), '{again')

    def test_interrupted_repair_never_leaves_the_registry_missing(self):
        # With the file missing, the next start would see an empty registry and forget every project.
        reg = self.sample()
        P.save_registry(self.path, reg)
        P.save_registry(self.path, reg)
        self.write('{damaged')
        with patch('orchestrator.core.projects.write_json', side_effect=OSError('interrupted')):
            with self.assertRaises(OSError):
                P.repair_registry(self.path, T0, 'linux')
        self.assertTrue(self.path.exists())
        self.assertEqual(self.path.read_text(encoding='utf-8'), '{damaged')
        repaired, _ = P.repair_registry(self.path, T0, 'linux')
        self.assertEqual(repaired.names(), ['alpha', 'Beta'])

    def test_repair_waits_for_the_lock_and_keeps_what_another_program_repaired(self):
        self.write('{damaged')
        other = ProcessLock(self.path.parent / 'projects.json.lock')
        self.assertTrue(other.try_acquire())
        self.addCleanup(other.release)
        now = [0.0]

        def wait_only(seconds):
            now[0] += seconds

        with self.assertRaises(P.RegistryBusy):
            P.repair_registry(self.path, T0, 'linux', wait=1.0, clock=lambda: now[0], sleep=wait_only)
        self.assertEqual(self.path.read_text(encoding='utf-8'), '{damaged')

        def other_program_repairs(seconds):
            self.path.unlink()
            P.save_registry(self.path, self.sample())
            other.release()

        repaired, kept = P.repair_registry(self.path, T0, 'linux', wait=1.0, clock=lambda: 0.0,
                                           sleep=other_program_repairs)
        self.assertIsNone(kept)
        self.assertEqual(repaired.names(), ['alpha', 'Beta'])

    def test_unreadable_backup_is_an_error_and_changes_nothing(self):
        self.write('{damaged')
        real_read = P._read_text

        def read(path):
            if Path(path) == P.backup_path(self.path):
                raise PermissionError(13, 'denied')
            return real_read(path)

        with patch('orchestrator.core.projects._read_text', side_effect=read):
            with self.assertRaises(PermissionError):
                P.repair_registry(self.path, T0, 'linux')
        self.assertEqual(self.path.read_text(encoding='utf-8'), '{damaged')
        self.assertEqual([p.name for p in self.path.parent.iterdir() if '.damaged-' in p.name], [])

    def test_repair_without_backup_starts_empty_and_good_file_is_left_alone(self):
        self.write('[]')
        repaired, kept = P.repair_registry(self.path, T0, 'linux')
        self.assertEqual(len(repaired), 0)
        self.assertEqual(kept.read_text(encoding='utf-8'), '[]')
        P.save_registry(self.path, self.sample())
        before = self.path.read_bytes()
        reg, kept = P.repair_registry(self.path, T0, 'linux')
        self.assertIsNone(kept)
        self.assertEqual(self.path.read_bytes(), before)

    def test_backup_briefly_open_in_another_program_does_not_stop_the_save(self):
        P.save_registry(self.path, self.sample())
        good = self.path.read_bytes()
        real_replace, failures = os.replace, []

        def busy_twice(src, dst):
            if Path(dst) == P.backup_path(self.path) and len(failures) < 2:
                failures.append(dst)
                raise PermissionError(13, 'in use')
            return real_replace(src, dst)

        with patch('orchestrator.core.projects.os.replace', side_effect=busy_twice), \
                patch('orchestrator.core.projects.time.sleep'):
            P.save_registry(self.path, self.sample())
        self.assertEqual(len(failures), 2)
        self.assertEqual(P.backup_path(self.path).read_bytes(), good)

    def test_failed_write_leaves_the_old_file_whole(self):
        P.save_registry(self.path, self.sample())
        before = self.path.read_bytes()
        reg = self.sample()
        reg.add('gamma', '/i/gamma')
        real_replace = os.replace

        def failing(src, dst):
            if Path(dst) == self.path:
                raise PermissionError(13, 'denied')
            return real_replace(src, dst)

        with patch('orchestrator.core.util.os.replace', side_effect=failing), \
                patch('orchestrator.core.util.time.sleep'):
            with self.assertRaises(PermissionError):
                P.save_registry(self.path, reg)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual([p.name for p in self.path.parent.iterdir() if p.name.endswith('.tmp')], [])


class FromV03(Base):
    def settings(self, data):
        path = self.root / 'config' / 'settings.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data if isinstance(data, str) else json.dumps(data), encoding='utf-8')
        return path

    def test_default_project_becomes_the_registered_last_used_project(self):
        legacy = self.settings({'default_instance': '/profile/Orchestrator/instances/My Demo', 'colour': 'x'})
        reg = P.load_registry(self.path, 'linux', legacy_settings=legacy)
        self.assertEqual(reg.names(), ['My-Demo'])
        project = reg.get('my-demo')
        self.assertEqual(project.instance, '/profile/Orchestrator/instances/My Demo')
        self.assertIsNone(project.project_dir)
        self.assertEqual(reg.last_project().name, 'My-Demo')
        self.assertEqual(reg.converted_from, str(legacy))
        self.assertFalse(self.path.exists())                      # reading writes nothing
        P.save_registry(self.path, reg)
        self.assertEqual(P.load_registry(self.path, 'linux', legacy_settings=legacy).names(), ['My-Demo'])
        self.assertEqual(json.loads(legacy.read_text(encoding='utf-8'))['default_instance'],
                         '/profile/Orchestrator/instances/My Demo')   # V03 file left as it was

    def test_existing_registry_wins_over_the_settings(self):
        P.save_registry(self.path, self.sample())
        legacy = self.settings({'default_instance': '/other/x'})
        reg = P.load_registry(self.path, 'linux', legacy_settings=legacy)
        self.assertEqual(reg.names(), ['alpha', 'Beta'])
        self.assertIsNone(reg.converted_from)

    def test_unusable_settings_mean_no_project(self):
        for data in ('', '{', '[1]', {'default_instance': 3}, {'default_instance': '  '},
                     {'default_instance': 'relative/x'}, {'other': 1}):
            legacy = self.settings(data)
            reg = P.load_registry(self.path, 'linux', legacy_settings=legacy)
            self.assertEqual(len(reg), 0, data)
            self.assertIsNone(reg.converted_from)
        reg = P.load_registry(self.path, 'linux', legacy_settings=self.root / 'missing.json')
        self.assertEqual(len(reg), 0)

    def test_registry_file_in_the_v03_format_is_converted(self):
        self.write(json.dumps({'default_instance': '/srv/projects/con'}))
        reg = P.load_registry(self.path, 'linux')
        self.assertEqual(reg.names(), ['con-project'])
        self.assertTrue(reg.converted_from)
        P.save_registry(self.path, reg)                            # a valid V03 file may be replaced
        self.assertEqual(json.loads(P.backup_path(self.path).read_text(encoding='utf-8')),
                         {'default_instance': '/srv/projects/con'})

    def test_windows_folder_and_home_shortcut(self):
        reg = P.from_v03({'default_instance': r'C:\Profile\Orchestrator\instances\Demo'}, 'win32')
        self.assertEqual(reg.names(), ['Demo'])
        self.assertEqual(reg.get('demo').instance, r'C:\Profile\Orchestrator\instances\Demo')
        reg = P.from_v03({'default_instance': '~/inst/demo'}, 'linux', home='/profile')
        self.assertEqual(reg.get('demo').instance, '/profile/inst/demo')
        self.assertEqual(len(P.from_v03({'default_instance': '~/inst/demo'}, 'linux')), 0)
        self.assertEqual(len(P.from_v03(None, 'linux')), 0)


class Locking(Base):
    def test_updates_are_saved_and_return_the_result(self):
        def add(name):
            return lambda reg: reg.add(name, f'/i/{name}').name
        self.assertEqual(P.update_registry(self.path, add('one'), 'linux'), 'one')
        self.assertEqual(P.update_registry(self.path, add('two'), 'linux'), 'two')
        self.assertEqual(P.load_registry(self.path, 'linux').names(), ['one', 'two'])
        self.assertTrue((self.path.parent / 'projects.json.lock').exists())

    def test_busy_lock_waits_then_gives_up_without_changing_anything(self):
        P.save_registry(self.path, self.sample())
        before = self.path.read_bytes()
        other = ProcessLock(self.path.parent / 'projects.json.lock')
        self.assertTrue(other.try_acquire())
        self.addCleanup(other.release)
        now = [0.0]
        calls = []

        def sleep(seconds):
            now[0] += seconds

        def change(reg):
            calls.append(reg)

        with self.assertRaises(P.RegistryBusy) as ctx:
            P.update_registry(self.path, change, 'linux', wait=1.0, clock=lambda: now[0], sleep=sleep)
        self.assertIn('Try again', str(ctx.exception))
        self.assertGreaterEqual(now[0], 1.0)
        self.assertEqual(calls, [])
        self.assertEqual(self.path.read_bytes(), before)

    def test_lock_is_free_after_a_failed_change(self):
        def boom(reg):
            raise P.ProjectExists('no')
        with self.assertRaises(P.ProjectExists):
            P.update_registry(self.path, boom, 'linux')
        self.assertFalse(self.path.exists())
        P.update_registry(self.path, lambda reg: reg.add('one', '/i/one'), 'linux', wait=0)

    def test_update_converts_v03_on_first_save(self):
        legacy = self.root / 'settings.json'
        legacy.write_text(json.dumps({'default_instance': '/i/old'}), encoding='utf-8')
        P.update_registry(self.path, lambda reg: reg.add('new', '/i/new'), 'linux', legacy_settings=legacy)
        reg = P.load_registry(self.path, 'linux')
        self.assertEqual(reg.names(), ['new', 'old'])
        self.assertEqual(reg.last_project().name, 'old')


if __name__ == '__main__':
    unittest.main()
