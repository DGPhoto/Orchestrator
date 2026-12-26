"""V32, V4RC14-X02..X05: files the wizard did not create are never replaced, moved or removed."""
import errno
import json
import os
import unittest
from pathlib import Path
from unittest.mock import patch

from test_v32_support import Keys, V32Case, tree
from orchestrator.core import service as service_mod
from orchestrator.core.util import ProcessLock, is_locked
from orchestrator.ui import home, wizard

LOCAL_KEYS = ('Demo', '2', '', 'y', '', '', '', '', '')      # up to the last question
REPLACE_KEYS = ('Demo', 'y', '2', '', '', '', '', '', '')    # the same, replacing a project


def files(folder):
    return [name for name, data in tree(folder) if data is not None]


class ArrivedMeanwhile(V32Case):
    """X02: the destination is checked again, and held, after the answers."""

    def test_file_created_at_the_last_question_survives(self):  # plan.json is the verifier's proof
        for i, name in enumerate(('plan.json', 'project.json', 'notes.txt', 'templates/author.md')):
            with self.subTest(name):
                instance = self.engine_instances / f'demo-{i}'
                target = instance / name

                def arrive():
                    target.parent.mkdir(parents=True)
                    target.write_text('keep', encoding='utf-8')
                    return 'yes'
                keys = Keys(f'Demo {i}', *LOCAL_KEYS[1:], arrive)
                self.assert_clean_stop(self.orch_default('new-project', stdin=keys), 1)
                self.assertIn('changed while you were answering', self.text)
                self.assertEqual(target.read_text(encoding='utf-8'), 'keep')
                self.assertEqual(files(instance), [str(Path(name))])
                self.assertFalse((self.home / f'Demo {i}').exists())

    def test_file_that_arrives_just_before_the_publication_survives(self):
        from orchestrator.ui import project_files
        real = project_files.Destination.publish

        def publish(dest):
            dest.path.mkdir()     # since V39 the destination does not exist before the last rename
            (dest.path / 'plan.json').write_text('keep', encoding='utf-8')
            real(dest)
        with patch.object(project_files.Destination, 'publish', publish):
            self.assert_clean_stop(self.new(*self.LOCAL), 1)
        self.assertEqual(files(self.demo), ['plan.json'])
        self.assertEqual((self.demo / 'plan.json').read_text(encoding='utf-8'), 'keep')

    def test_file_that_arrives_during_the_push_survives(self):
        self.which_map['gh'] = '/bin/gh'

        def slow(*a, **kw):
            self.demo.mkdir(parents=True, exist_ok=True)
            (self.demo / 'plan.json').write_text('keep', encoding='utf-8')
            return 0
        with patch.object(wizard, 'first_version', slow):
            self.assert_clean_stop(self.new('--name', 'Demo', '--create-github-repo', '--yes'), 1)
        self.assertEqual(files(self.demo), ['plan.json'])
        self.assertEqual((self.demo / 'plan.json').read_text(encoding='utf-8'), 'keep')
        self.assertIn('https://github.com/someone/demo.git', self.text)

    def test_project_replaced_by_another_one_is_not_moved(self):
        self.assertEqual(self.new(*self.LOCAL), 0, self.text)

        def other():
            data = json.loads((self.demo / 'project.json').read_text(encoding='utf-8'))
            data['project']['name'] = 'Somebody else'
            (self.demo / 'project.json').write_text(json.dumps(data), encoding='utf-8')
            self.before = tree(self.demo)
            return 'y'
        self.assert_clean_stop(self.orch_default('new-project', stdin=Keys(*REPLACE_KEYS, other)), 1)
        self.assertEqual(tree(self.demo), self.before)

    def test_project_folder_created_meanwhile_is_not_taken(self):
        def arrive():
            (self.home / 'Demo').mkdir()
            (self.home / 'Demo' / 'mine.txt').write_text('keep', encoding='utf-8')
            return 'y'
        self.assert_clean_stop(self.orch_default('new-project', stdin=Keys(*LOCAL_KEYS, arrive)), 1)
        self.assertFalse(self.engine_instances.exists())


class RunningService(V32Case):
    """X03: from the last check to the end nobody can start the project. Its lock files
    move with the whole old project (V39)."""
    GITHUB = ('--name', 'Demo', '--create-github-repo', '--yes')

    def setUp(self):
        super().setUp()
        self.which_map['gh'] = '/bin/gh'
        self.assertEqual(self.new(*self.LOCAL), 0, self.text)
        plan = {'schema_version': 1, 'tasks': [{'id': 'T1', 'title': 'Old task', 'repository': 'app'}]}
        (self.demo / 'plan.json').write_text(json.dumps(plan), encoding='utf-8')

    def replace_while(self, action):
        real = wizard.first_version

        def first_version(*a, **kw):
            action()
            return real(*a, **kw)
        with patch.object(wizard, 'first_version', first_version):
            return self.new(*self.GITHUB)

    def test_service_started_during_the_push_is_refused(self):  # the verifier's proof
        service = service_mod.Service(self.demo, echo=False)
        self.addCleanup(service.release)
        outcome = []

        def start():
            try:
                service.acquire()     # what start() does first
                outcome.append('started')
            except service_mod.InstanceBusy:
                outcome.append('refused')
        self.assertEqual(self.replace_while(start), 0, self.text)
        self.assertEqual(outcome, ['refused'])
        self.assertFalse(is_locked(self.demo / 'instance.lock'))
        [backup] = self.demo.glob('backup-*')
        self.assertEqual(sorted(str(p.relative_to(backup)) for p in backup.rglob('*.lock')),
                         sorted(['instance.lock', 'supervisor.lock', str(Path('state/launcher.lock'))]))
        self.assertIn('Old task', (backup / 'plan.json').read_text(encoding='utf-8'))

    def test_every_launcher_finds_the_project_taken(self):
        from orchestrator.supervisor import supervise
        seen = {}

        def look():
            for name in ('instance.lock', 'supervisor.lock', 'state/launcher.lock'):
                seen[name] = is_locked(self.demo / name)
            with patch('builtins.print'), patch('orchestrator.supervisor._supervise', return_value='started'):
                seen['supervise'] = supervise(self.demo)
            text = self.out.getvalue()
            seen['ork start'] = self.main('--instance', str(self.demo), 'start')
            self.out.write(text)
        self.assertEqual(self.replace_while(look), 0, self.text)
        self.assertEqual(seen, {'instance.lock': True, 'supervisor.lock': True, 'state/launcher.lock': True,
                                'supervise': 3, 'ork start': 3})
        self.assertEqual(self.popen_calls, [])

    def main(self, *args):
        from orchestrator.ui import commands
        return commands.main(list(args), self.system())

    def test_lock_file_moves_with_the_old_project(self):
        lock = ProcessLock(self.demo / 'instance.lock')
        self.assertTrue(lock.try_acquire())
        before = os.stat(lock.path)
        lock.release()
        self.assertEqual(self.new(*self.GITHUB), 0, self.text)
        [backup] = self.demo.glob('backup-*')
        after = os.stat(backup / 'instance.lock')     # the very same file, never deleted nor made again
        self.assertEqual((before.st_dev, before.st_ino), (after.st_dev, after.st_ino))

    def test_start_at_the_last_question_is_respected(self):
        for name in ('instance.lock', 'supervisor.lock', 'state/launcher.lock'):
            with self.subTest(name):
                lock = ProcessLock(self.demo / name)

                def start():
                    self.assertTrue(lock.try_acquire())
                    self.before = tree(self.demo)
                    return 'y'
                try:
                    self.assert_clean_stop(self.orch_default('new-project', stdin=Keys(*REPLACE_KEYS, start)), 1)
                    self.assertIn('is running', self.text)
                    self.assertTrue(is_locked(self.demo / name))
                    self.assertEqual(tree(self.demo), self.before)
                finally:
                    lock.release()

    def test_background_start_not_yet_locked_is_respected(self):
        record = self.demo / 'state' / 'launcher.json'

        def start():
            record.parent.mkdir(exist_ok=True)
            record.write_text(json.dumps({'pid': 77, 'epoch': self.clock.now()}), encoding='utf-8')
            return 'y'
        self.assert_clean_stop(self.orch_default('new-project', stdin=Keys(*REPLACE_KEYS, start),
                                                 pid_alive=lambda pid: pid == 77), 1)
        self.assertIn('is running', self.text)
        self.assertIn('Old task', (self.demo / 'plan.json').read_text(encoding='utf-8'))


class NotAProject(V32Case):
    """X04: only a folder made of Orchestrator's own files is replaced."""

    def refused(self, folder, *more):
        before = tree(folder)
        self.assert_clean_stop(self.new('--name', 'Demo', '--yes', '--project-dir', str(self.root / 'code'),
                                        '--instance-dir', str(folder), *more))
        self.assertEqual(tree(folder), before)

    def valid_settings(self):
        return (self.instance / 'project.json').read_text(encoding='utf-8')

    def test_a_file_with_the_same_name_is_not_enough(self):  # 'not json' is the verifier's proof
        cases = {'not json': 'hello', 'other json': '{"name": "web site"}', 'list': '[]', 'empty': '',
                 'a real copy': self.valid_settings()}
        for name, text in cases.items():
            with self.subTest(name):
                self.refused(self.folder(f'docs {name}', {'letter.txt': 'keep', 'project.json': text}))

    def test_a_damaged_project_is_not_guessed(self):
        self.refused(self.folder('site', {'project.json': 'hello', 'templates/page.html': 'x'}), '--replace-damaged')
        self.refused(self.folder('docs', {'project.json': 'hello', 'letter.txt': 'x', 'plan.json': '{"tasks": []}'}),
                     '--replace-damaged')

    def test_files_of_the_person_next_to_a_real_project(self):
        self.refused(self.folder('both', {'project.json': self.valid_settings(), 'plan.json': '{"tasks": []}',
                                          'photos/a.jpg': 'x'}))
        self.assertIn('photos', self.text)

    def test_links_to_protected_folders_are_refused(self):
        settings = self.system().settings.parent
        documents = self.home / 'Documents'
        for i, place in enumerate((self.root / 'engine', settings, documents, self.home)):
            with self.subTest(place=place):
                place.mkdir(parents=True, exist_ok=True)
                (place / 'project.json').write_text(self.valid_settings(), encoding='utf-8')
                self.refused(self.link(f'link{i}', place))
                self.assertIn('cannot hold a project', self.text)

    def test_link_to_a_real_project_is_refused(self):      # V39: links are never followed
        self.assertEqual(self.new(*self.LOCAL), 0, self.text)
        link = self.link('alias', self.demo)
        before = tree(self.demo)
        self.assert_clean_stop(self.new(*self.LOCAL, '--instance-dir', str(link)), 1)
        self.assertIn('through a link', self.text)
        self.assertIn(str(self.demo), self.text)           # the real folder is named
        self.assertTrue(link.is_symlink())
        self.assertEqual(home.default_instance(self.system().settings), self.demo)
        self.assertEqual(tree(self.demo), before)

    @unittest.skipIf(os.name == 'nt', 'the disk already ignores the letter case there')
    def test_letter_case_does_not_hide_a_protected_folder(self):
        # A disk that ignores the case is simulated: "ENGINE" and "engine" are the same folder.
        from orchestrator.ui import project_files
        real = os.path.samefile
        with patch('os.path.samefile', lambda a, b: str(a).lower() == str(b).lower() or real(a, b)):
            self.assertIsNotNone(project_files.reserved_place(self.root / 'ENGINE', self.system()))
            self.assertIsNotNone(project_files.reserved_place(self.root / 'HOME' / 'DOCUMENTS', self.system()))
            self.assertIsNone(project_files.reserved_place(self.root / 'code', self.system()))

    def test_damaged_project_needs_its_own_confirmation(self):
        self.assertEqual(self.new(*self.LOCAL), 0, self.text)
        for text in ('{', '[]', '{"agents": null}', None):
            with self.subTest(text):
                settings = self.demo / 'project.json'
                settings.unlink()
                if text is not None:
                    settings.write_text(text, encoding='utf-8')
                before = tree(self.demo)
                self.assert_clean_stop(self.new(*self.LOCAL), 1)
                self.assertIn('--replace-damaged', self.text)
                self.orch_default('new-project', stdin=Keys('Demo', '', 'Other'))
                self.assertIn('Replace the damaged project?', self.text)
                self.assertEqual(tree(self.demo), before)
                self.assertEqual(self.new(*self.LOCAL, '--replace-damaged'), 0, self.text)
                self.assert_complete(self.demo)
                self.clock.t += 1
        # Each old project moved as a whole: every backup holds the one before it (V39).
        self.assertEqual(len(list(self.demo.glob('backup-*'))), 1)
        self.assertEqual(len([p for p in self.demo.rglob('backup-*') if p.is_dir()]), 4)


class DiskErrors(V32Case):
    """X05: an ordinary disk error gives one English sentence and leaves nothing behind."""

    def test_file_in_the_middle_of_a_path(self):  # the verifier's proof
        afile = self.folder('box', {'file.txt': 'x'}) / 'file.txt'
        for option in ('--project-dir', '--instance-dir'):
            for typed in (afile / 'child', afile / 'a' / 'b', afile):
                with self.subTest(option=option, typed=typed):
                    self.assert_clean_stop(self.new(*self.LOCAL, option, str(typed)))
                    self.assertIn('not a folder', self.text)
                    self.assertFalse(self.engine_instances.exists())

    def failing_write(self, name):
        real = Path.write_text

        def write_text(path, *a, **kw):
            if path.name == name:
                raise PermissionError(errno.EACCES, 'Permission denied', str(path))
            return real(path, *a, **kw)
        return patch.object(Path, 'write_text', write_text)

    def test_write_error_leaves_nothing_and_can_be_repeated(self):  # reviewer.md is the verifier's proof
        for name in ('author.md', 'reviewer.md'):
            with self.subTest(name):
                with self.failing_write(name):
                    self.assert_clean_stop(self.new(*self.LOCAL), 1)
                self.assertIn('no permission', self.text)
                self.assertFalse(self.engine_instances.exists())
                self.assertFalse((self.home / 'Demo').exists())
        self.assertEqual(self.new(*self.LOCAL), 0, self.text)
        self.assert_complete(self.demo)

    def test_every_failed_step_of_a_replacement_puts_the_old_project_back(self):
        self.assertEqual(self.new(*self.LOCAL), 0, self.text)
        for rel in ('state/service.json', 'state/tasks/T1.json', 'logs/activity.log', 'control/inbox/1.json'):
            path = self.demo / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('{}', encoding='utf-8')
        before = tree(self.demo)
        real = os.rename
        for step in range(1, 30):
            calls = []

            def rename(*args, **kw):
                calls.append(args)
                if len(calls) == step:
                    raise PermissionError(errno.EACCES, 'in use', 'some file')
                return real(*args, **kw)
            with self.subTest(step=step), patch('os.rename', rename):
                code = self.new(*self.LOCAL)
                if len(calls) < step:
                    self.assertEqual(code, 0, self.text)
                    break
                self.assert_clean_stop(code, 1)
                self.assertEqual(tree(self.demo), before)
        self.assertEqual(step, 3)      # the old project, then the new one; then nothing left to fail
        self.assert_complete(self.demo)

    def test_ctrl_c_while_replacing_puts_the_old_project_back(self):
        from orchestrator.ui import project_files
        self.assertEqual(self.new(*self.LOCAL), 0, self.text)
        before = tree(self.demo)
        with patch.object(project_files.Destination, 'publish', side_effect=KeyboardInterrupt):
            self.assertEqual(self.new(*self.LOCAL), 130)
        self.assertEqual(tree(self.demo), before)

    def test_leftovers_of_a_computer_switched_off_do_not_block(self):
        staging = self.demo / ('.orchestrator-new-' + '0' * 16)
        (staging / 'templates').mkdir(parents=True)
        (staging / 'templates' / 'author.md').write_text('half', encoding='utf-8')
        (self.demo / 'instance.lock').touch()
        self.assertEqual(self.new(*self.LOCAL), 0, self.text)
        self.assertFalse(staging.exists())
        self.assert_complete(self.demo)

    def test_settings_that_cannot_be_saved_do_not_undo_the_project(self):
        with patch.object(home, 'set_default_instance', side_effect=PermissionError(errno.EACCES, 'no')):
            self.assertEqual(self.new(*self.LOCAL), 0, self.text)
        self.assertIn('could not be made your default project', self.text)
        self.assertTrue((self.demo / 'project.json').is_file())

    def test_new_project_leaves_no_private_files(self):
        self.assertEqual(self.new(*self.LOCAL), 0, self.text)
        self.assertEqual({p.name for p in self.demo.iterdir()} - {'instance.lock', 'supervisor.lock'},
                         {'project.json', 'plan.json', 'templates'})


if __name__ == '__main__':
    unittest.main()
