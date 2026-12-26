"""V39, V4RC16-X02, X04..X07, X09..X12: the new project is built aside and put in place with one rename;
links are refused, never followed; what the person agreed to is checked again before every action."""
import errno
import json
import os
import unittest
from pathlib import Path
from unittest.mock import patch

from test_v32_support import Keys, RealGitCase, V32Case, tree
from orchestrator.core import service as service_mod
from orchestrator.ui import project_files, wizard

LOCAL_KEYS = ('Demo', '2', '', 'y', '', '', '', '', '')      # up to the last question
REPLACE_KEYS = ('Demo', 'y', '2', '', '', '', '', '', '')    # the same, replacing a project


def contents(folder):
    """Every regular file under ``folder`` (links are not followed) with its text."""
    out = {}
    for path in Path(folder).rglob('*'):
        if path.is_file() and not path.is_symlink():
            out[str(path.relative_to(folder))] = path.read_bytes()
    return out


class PathsFollowTheDisk(RealGitCase):
    """X02: ``..`` after a link is where the link leads; such a path is refused."""

    def test_dot_dot_after_a_link(self):  # the verifier's proof
        a = self.folder('A', {'wanted.txt': 'x'})
        (a / 'child').mkdir()
        b = self.folder('B', {'private.txt': 'secret'})
        try:
            os.symlink(a / 'child', b / 'child', target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest('links are not allowed on this computer')
        typed = str(b / 'child') + os.sep + '..'
        code = self.new('--name', 'Demo', '--github-url', str(self.bare), '--project-dir', typed, '--publish-files')
        self.assert_clean_stop(code, 1)
        self.assertIn('link', self.text)
        self.assertEqual(self.refs(), [])
        self.assertNotIn('private.txt', self.text)
        self.assertFalse(self.engine_instances.exists())

    def test_physical_path(self):
        a = self.folder('A', {'x.txt': 'x'})
        (a / 'child').mkdir()
        self.assertEqual(project_files.physical(a / 'child' / '..'), a)
        self.assertEqual(project_files.physical(a / 'new' / '..' / 'x'), a / 'x')
        link = self.link('alias', a)
        with self.assertRaises(project_files.LinkFound):
            project_files.physical(link / 'child')
        with self.assertRaises(project_files.LinkFound):
            project_files.physical(link)


class NothingUncertainIsRemoved(V32Case):
    """X04: only files written by this run, and still as written, are ever removed."""

    def test_private_folder_name_that_arrives_at_the_last_question(self):  # the verifier's proof
        target = self.demo / ('.orchestrator-new-' + 'a' * 16) / 'plan.json'

        def arrive():
            target.parent.mkdir(parents=True)
            target.write_text('keep', encoding='utf-8')
            return 'y'
        self.assert_clean_stop(self.orch_default('new-project', stdin=Keys(*LOCAL_KEYS, arrive)), 1)
        self.assertIn('changed while you were answering', self.text)
        self.assertEqual(target.read_text(encoding='utf-8'), 'keep')

    def test_leftover_with_a_link_inside(self):
        outside = self.folder('outside', {'coder.md': 'keep'})
        place = self.root / 'place'
        staging = place / ('.orchestrator-new-' + '0123456789abcdef')
        staging.mkdir(parents=True)
        try:
            os.symlink(outside, staging / 'templates', target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest('links are not allowed on this computer')
        self.new(*self.LOCAL, '--instance-dir', str(place))
        self.assertNotIn('Traceback', self.text)
        self.assertEqual((outside / 'coder.md').read_text(encoding='utf-8'), 'keep')
        self.assertEqual(os.listdir(outside), ['coder.md'])

    def test_file_changed_before_an_interruption_is_kept(self):
        def publish(dest):
            (dest.staging / 'templates' / 'author.md').write_text('keep', encoding='utf-8')
            raise KeyboardInterrupt
        with patch.object(project_files.Destination, 'publish', publish):
            self.assertEqual(self.new(*self.LOCAL), 130)
        kept = [name for name, data in contents(self.engine_instances).items() if data == b'keep']
        self.assertEqual(len(kept), 1, contents(self.engine_instances))
        self.assertIn('were not removed', self.text)
        self.assertFalse(self.demo.exists())


class StateLinkedOutside(V32Case):
    """X05: a link in the project is never followed: the documents it leads to stay where they are."""

    def setUp(self):
        super().setUp()
        self.assertEqual(self.new(*self.LOCAL), 0, self.text)
        self.outside = self.folder('outside', {'mine.txt': 'mine', 'launcher.lock': 'keep'})
        self.settings = (self.demo / 'project.json').read_bytes()

    def state_link(self):
        try:
            os.symlink(self.outside, self.demo / 'state', target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest('links are not allowed on this computer')

    def assert_untouched(self):
        self.assertEqual(contents(self.outside), {'mine.txt': b'mine', 'launcher.lock': b'keep'})
        self.assertEqual((self.demo / 'project.json').read_bytes(), self.settings)
        self.assertEqual(list(self.demo.glob('backup-*')), [])

    def test_link_present_from_the_start(self):  # the verifier's proof
        self.state_link()
        self.assert_clean_stop(self.new(*self.LOCAL), 1)
        self.assertIn('a link to another place', self.text)
        self.assert_untouched()

    def test_link_made_at_the_last_question(self):
        def link():
            self.state_link()
            return 'y'
        self.assert_clean_stop(self.orch_default('new-project', stdin=Keys(*REPLACE_KEYS, link)), 1)
        self.assertIn('changed while you were answering', self.text)
        self.assert_untouched()

    def test_lock_file_with_content_is_kept(self):
        state = self.demo / 'state'
        state.mkdir()
        (state / 'launcher.lock').write_text('keep', encoding='utf-8')
        (state / 'mine.txt').write_text('mine', encoding='utf-8')
        self.assertEqual(self.new(*self.LOCAL), 0, self.text)
        [backup] = self.demo.glob('backup-*')
        self.assertEqual((backup / 'state' / 'launcher.lock').read_text(encoding='utf-8'), 'keep')
        self.assertEqual((backup / 'state' / 'mine.txt').read_text(encoding='utf-8'), 'mine')


class NothingIsOverwritten(V32Case):
    """X06: a rename never goes onto something that appeared meanwhile."""

    def setUp(self):
        super().setUp()
        self.assertEqual(self.new(*self.LOCAL), 0, self.text)
        self.before = tree(self.demo)

    def arrive(self, as_folder):
        real = os.rename

        def rename(src, dst, *a, **kw):
            dst_path = Path(dst)
            if dst_path.name.startswith('backup-') or (dst_path.name == 'plan.json'
                                                       and dst_path.parent.name.startswith('backup-')):
                if as_folder and dst_path.name.startswith('backup-'):
                    dst_path.mkdir()
                    (dst_path / 'plan.json').write_text('keep', encoding='utf-8')
                else:
                    dst_path.write_text('keep', encoding='utf-8')
            return real(src, dst, *a, **kw)
        return patch('os.rename', rename)

    def test_saved_meanwhile_in_the_backup_place(self):  # the verifier's proof
        for as_folder in (False, True):
            with self.subTest(as_folder=as_folder):
                with self.arrive(as_folder):
                    self.assert_clean_stop(self.new(*self.LOCAL), 1)
                kept = [name for name, data in contents(self.engine_instances).items() if data == b'keep']
                self.assertTrue(kept, contents(self.engine_instances))
                self.assertEqual(tree(self.demo), self.before)
                for name in kept:     # the next round starts clean
                    path = self.engine_instances / name
                    path.unlink()
                    for folder in path.parents:
                        if folder == self.engine_instances:
                            break
                        try:
                            folder.rmdir()
                        except OSError:
                            break


class LockFileRenamed(V32Case):
    """X07: the wizard checks that each lock file is still the very file it holds."""

    def setUp(self):
        super().setUp()
        self.which_map['gh'] = '/bin/gh'
        self.assertEqual(self.new(*self.LOCAL), 0, self.text)
        plan = {'schema_version': 1, 'tasks': [{'id': 'T1', 'title': 'Old task', 'repository': 'app'}]}
        (self.demo / 'plan.json').write_text(json.dumps(plan), encoding='utf-8')

    def test_engine_started_on_a_new_lock_file(self):  # the verifier's proof
        service = service_mod.Service(self.demo, echo=False)
        self.addCleanup(service.release)
        real = wizard.first_version

        def first_version(*a, **kw):
            os.rename(self.demo / 'instance.lock', self.root / 'moved.lock')
            service.acquire()                    # takes the new instance.lock: it really starts
            return real(*a, **kw)
        with patch.object(wizard, 'first_version', first_version):
            code = self.new('--name', 'Demo', '--create-github-repo', '--yes')
        self.assert_clean_stop(code, 1)
        self.assertIsNotNone(service._plock.fd)
        self.assertIn('Old task', (self.demo / 'plan.json').read_text(encoding='utf-8'))
        self.assertEqual(list(self.demo.glob('backup-*')), [])


class ProjectFolderSwapped(V32Case):
    """X09: the project folder is the one chosen, not only a folder with the same name."""

    def setUp(self):
        super().setUp()
        self.a = self.folder('A', {'wanted.txt': 'x'})

    def test_link_to_the_project_folder_is_refused(self):  # the verifier's proof uses a link
        link = self.link('alias', self.a)
        self.assert_clean_stop(self.new('--name', 'Demo', '--storage', 'local', '--project-dir', str(link), '--yes'), 1)
        self.assertIn('link', self.text)
        self.assertFalse(self.engine_instances.exists())

    def test_folder_replaced_at_the_last_question(self):
        def swap():
            self.a.rename(self.root / 'A-old')
            self.folder('A', {'private.txt': 'secret'})
            return ''
        keys = Keys('Demo', '2', str(self.a), '', '', '', '', '', swap)
        self.assert_clean_stop(self.orch_default('new-project', stdin=keys), 1)
        self.assertIn('replaced by another folder', self.text)
        self.assertFalse(self.engine_instances.exists())


class OnlyOrchestratorsOwn(V32Case):
    """X10: names alone are not enough, and nothing that appears after the check is moved."""

    def setUp(self):
        super().setUp()
        self.assertEqual(self.new(*self.LOCAL), 0, self.text)

    def test_files_under_names_the_engine_does_not_write(self):  # work/ and plan.json.notes are the proof
        for rel in ('work/Personal.txt', 'plan.json.notes'):
            with self.subTest(rel):
                path = self.demo / rel
                path.parent.mkdir(exist_ok=True)
                path.write_text('mine', encoding='utf-8')
                self.assert_clean_stop(self.new(*self.LOCAL), 1)
                self.assertIn('not part of an Orkestrator project', self.text)
                self.assertEqual(path.read_text(encoding='utf-8'), 'mine')
                self.assertEqual(list(self.demo.glob('backup-*')), [])
                path.unlink()

    def test_file_that_arrives_when_the_old_project_moves(self):
        letter = self.demo / 'letter.txt'
        real = project_files.stamp

        def stamp(*a, **kw):
            letter.write_text('mine', encoding='utf-8')
            return real(*a, **kw)
        with patch.object(project_files, 'stamp', stamp):
            self.assert_clean_stop(self.new(*self.LOCAL), 1)
        self.assertEqual(letter.read_text(encoding='utf-8'), 'mine')
        self.assertEqual(list(self.demo.glob('backup-*')), [])
        self.assertEqual(list(self.engine_instances.rglob('letter.txt')), [letter])

    def test_temporary_files_of_the_engine_are_still_known(self):
        (self.demo / 'plan.json.1234.tmp').write_text('{}', encoding='utf-8')
        self.assertEqual(self.new(*self.LOCAL), 0, self.text)


class OldStateAfterTheReplacement(V32Case):
    """X11 (wizard side): the new project is another folder, so an engine that read the old one before the
    replacement can tell; the old state goes as a whole into the backup. The engine side (looking again
    after taking the lock) belongs to V34."""

    def test_replaced_project_is_another_folder(self):  # the verifier's proof, up to the direct start
        self.assertEqual(self.new(*self.LOCAL), 0, self.text)
        first = service_mod.Service(self.demo, echo=False)
        first.save_svc()
        stale = service_mod.Service(self.demo, echo=False)       # read before the replacement
        self.addCleanup(stale.release)
        seen = os.stat(stale.instance)
        self.assertEqual(self.new('--name', 'New', '--storage', 'local', '--instance-dir', str(self.demo), '--yes'), 0,
                         self.text)
        now = os.stat(stale.instance)
        self.assertNotEqual((seen.st_dev, seen.st_ino), (now.st_dev, now.st_ino))
        self.assertFalse((self.demo / 'state').exists())
        [backup] = self.demo.glob('backup-*')
        self.assertEqual(json.loads((backup / 'state' / 'service.json').read_text(encoding='utf-8'))['project_name'],
                         'Demo')
        self.assertEqual(self.project('demo').data['project']['name'], 'New')


class RepeatableAfterAnError(V32Case):
    """X12: an error in the last step leaves nothing that blocks a second attempt."""

    def test_removal_that_fails_in_the_private_folder(self):  # the verifier's proof
        real = os.unlink

        def unlink(path, *a, **kw):
            if isinstance(path, str) and '.orchestrator-new-' in path and path.endswith(
                    os.sep + os.path.join('templates', 'author.md')):
                raise PermissionError(errno.EACCES, 'in use', path)
            return real(path, *a, **kw)
        with patch('os.unlink', unlink):
            code = self.new(*self.LOCAL)
        if code != 0:
            self.assertEqual(self.new(*self.LOCAL, '--yes'), 0, self.text)
        self.assert_complete(self.demo)

    def test_ctrl_c_right_after_each_rename_puts_the_old_project_back(self):
        self.assertEqual(self.new(*self.LOCAL), 0, self.text)
        before = tree(self.demo)
        real = os.rename
        for step in (1, 2):
            calls = []

            def rename(src, dst, *a, **kw):
                real(src, dst, *a, **kw)
                calls.append(dst)
                if len(calls) == step:
                    raise KeyboardInterrupt
            with self.subTest(step=step):
                with patch('os.rename', rename):
                    self.assertEqual(self.new(*self.LOCAL), 130, self.text)
                self.assertEqual(tree(self.demo), before)
                self.assertEqual(os.listdir(self.engine_instances), ['demo'])

    def test_old_project_that_cannot_go_back_is_named_where_it_is(self):
        self.assertEqual(self.new(*self.LOCAL), 0, self.text)
        old = (self.demo / 'project.json').read_bytes()
        real, calls = os.rename, []

        def rename(src, dst, *a, **kw):
            calls.append(dst)
            if len(calls) > 1:       # the new project cannot arrive and the old one cannot go back
                raise PermissionError(errno.EACCES, 'in use', str(dst))
            return real(src, dst, *a, **kw)
        with patch('os.rename', rename):
            self.assert_clean_stop(self.new(*self.LOCAL), 1)
        [backup] = self.engine_instances.glob('.orchestrator-new-*/backup-*')
        self.assertIn(str(backup), self.text)
        self.assertEqual((backup / 'project.json').read_bytes(), old)

    def test_last_rename_that_fails(self):
        real = os.rename

        def rename(src, dst, *a, **kw):
            if Path(src).name.startswith('.orchestrator-new-') and Path(dst) == self.demo:
                raise PermissionError(errno.EACCES, 'in use', str(dst))
            return real(src, dst, *a, **kw)
        with patch('os.rename', rename):
            self.assert_clean_stop(self.new(*self.LOCAL), 1)
        self.assertIn('no permission', self.text)
        self.assertFalse(self.engine_instances.exists())
        self.assertEqual(self.new(*self.LOCAL), 0, self.text)
        self.assert_complete(self.demo)


if __name__ == '__main__':
    unittest.main()
