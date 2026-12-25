"""V39, V4RC16-X01, X03, X13, X14, X15: what goes online is exactly what was confirmed, where it was confirmed."""
import os
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

from test_v32_support import Keys, RealGitCase, Result
from orchestrator.core.storage import GIT_EMAIL
from orchestrator.ui import wizard

REMAINING = ('', '', '', '', '')     # coder, reviewer, coders, autonomy, check


class InheritedGitEnvironment(RealGitCase):
    """X01: GIT_DIR and GIT_WORK_TREE of the caller never redirect the first version."""

    def setUp(self):
        super().setUp()
        self.foreign = self.root / 'A'
        self.foreign.mkdir()
        self.git('init', '-q', str(self.foreign))
        self.git('-C', str(self.foreign), 'symbolic-ref', 'HEAD', 'refs/heads/original')
        (self.foreign / 'foreign.txt').write_text('private', encoding='utf-8')
        self.env.update(GIT_DIR=str(self.foreign / '.git'), GIT_WORK_TREE=str(self.foreign),
                        GIT_INDEX_FILE=str(self.root / 'index'), GIT_OBJECT_DIRECTORY=str(self.root / 'objects'))

    def head_of_the_other_repository(self):
        return self.git('-C', str(self.foreign), 'symbolic-ref', 'HEAD').strip()

    def test_readme_goes_online_and_the_other_repository_is_untouched(self):  # the verifier's proof
        code = self.new('--name', 'Demo', '--instance-dir', str(self.root / 'I'), '--github-url', str(self.bare))
        self.assertEqual(code, 0, self.text)
        self.assertEqual(self.published(), ['README.md'])
        self.assertEqual(self.head_of_the_other_repository(), 'refs/heads/original')
        self.assertEqual(self.git('-C', str(self.foreign), 'status', '--porcelain').strip(), '?? foreign.txt')

    def test_confirmed_files_go_online_and_nothing_else(self):
        source = self.folder('wanted', {'wanted.txt': 'x'})
        code = self.new('--name', 'Demo', '--instance-dir', str(self.root / 'I'), '--github-url', str(self.bare),
                        '--project-dir', str(source), '--publish-files')
        self.assertEqual(code, 0, self.text)
        self.assertEqual(self.published(), ['wanted.txt'])
        self.assertEqual(self.head_of_the_other_repository(), 'refs/heads/original')

    def test_git_is_given_a_clean_environment(self):
        from orchestrator.ui import gitobjects
        env = gitobjects.git_env({'GIT_DIR': 'a', 'git_work_tree': 'b', 'GIT_CONFIG_GLOBAL': 'c', 'GIT_SSH_COMMAND': 'd',
                                  'PATH': 'e'})
        self.assertEqual(env, {'GIT_SSH_COMMAND': 'd', 'PATH': 'e', 'GIT_TERMINAL_PROMPT': '0'})


class RemoteBehindALink(RealGitCase):
    """X03: a repository on this computer is fixed by its real folder when it is chosen."""

    def setUp(self):
        super().setUp()
        self.other = self.root / 'other.git'
        self.git('init', '-q', '--bare', str(self.other))
        self.alias = self.link('alias.git', self.bare)
        self.wanted = self.folder('wanted', {'wanted.txt': 'x'})

    def refs_of(self, bare):
        return self.git('--git-dir', str(bare), 'for-each-ref', '--format=%(refname)').split()

    def test_link_turned_to_another_repository_after_the_yes(self):  # the verifier's proof
        def turn():
            os.unlink(self.alias)
            os.symlink(self.other, self.alias, target_is_directory=True)
            return ''
        keys = Keys('Demo', '', '1', str(self.alias), str(self.wanted), *REMAINING, 'y', turn)
        self.assertEqual(self.orch_default('new-project', stdin=keys), 0, self.text)
        self.assertEqual(self.refs_of(self.other), [])
        self.assertEqual(self.published(), ['wanted.txt'])
        self.assertIn(str(self.bare), self.text)                   # the real folder was shown
        self.assertEqual(self.project('demo').data['repositories']['app']['url'], str(self.bare))

    def test_repository_folder_replaced_after_the_yes(self):
        def replace():
            self.bare.rename(self.root / 'moved.git')
            self.other.rename(self.bare)
            return ''
        keys = Keys('Demo', '', '1', str(self.bare), str(self.wanted), *REMAINING, 'y', replace)
        self.assertNotEqual(self.orch_default('new-project', stdin=keys), 0, self.text)
        self.assertIn('changed after you chose it', self.text)
        self.assertEqual(self.refs_of(self.bare), [])
        self.assertEqual(self.refs_of(self.root / 'moved.git'), [])
        self.assertFalse(self.engine_instances.exists())


class AddressRewrittenByGitSettings(RealGitCase):
    """X03, same class: ``insteadOf`` in the git settings is an alias too."""
    ADDRESS = 'https://example.invalid/demo'

    def setUp(self):
        super().setUp()
        self.other = self.root / 'other.git'
        self.git('init', '-q', '--bare', str(self.other))
        folder = self.root / 'git-home'
        folder.mkdir()
        self.config = folder / '.gitconfig'
        self.env.update(HOME=str(folder), USERPROFILE=str(folder), XDG_CONFIG_HOME=str(folder / 'xdg'))

    def rewrite(self, typed, target):
        self.config.write_text(f'[url "{target.as_posix()}"]\n\tinsteadOf = {typed}\n', encoding='utf-8')
        return ''

    def refs_of_other(self):
        return self.git('--git-dir', str(self.other), 'for-each-ref')

    def test_real_folder_is_shown_and_used(self):
        self.rewrite(self.ADDRESS, self.bare)
        keys = Keys('Demo', '', '1', self.ADDRESS, '', *REMAINING, lambda: self.rewrite(self.ADDRESS, self.other))
        self.assertEqual(self.orch_default('new-project', stdin=keys), 0, self.text)
        self.assertIn(str(self.bare), self.text)
        self.assertEqual(self.published(), ['README.md'])
        self.assertEqual(self.refs_of_other(), '')

    def test_settings_changed_after_the_yes_stop_the_push(self):
        keys = Keys('Demo', '', '1', str(self.bare), '', *REMAINING, lambda: self.rewrite(self.bare, self.other))
        self.assert_clean_stop(self.orch_default('new-project', stdin=keys), 1)
        self.assertIn('to another place', self.text)
        self.assertEqual(self.refs(), [])
        self.assertEqual(self.refs_of_other(), '')
        self.assertFalse(self.engine_instances.exists())


class LostAnswerOfThePush(RealGitCase):
    """X13: after a push the repository is looked at before saying what happened."""

    def test_push_taken_but_answer_lost(self):  # the verifier's proof
        def run(argv, **kw):
            if 'push' in argv:
                done = super(LostAnswerOfThePush, self).fake_run(argv, **kw)
                self.assertEqual(done.returncode, 0, done.stderr)
                return Result(1, '', 'connection refused')
            return super(LostAnswerOfThePush, self).fake_run(argv, **kw)
        self.assertEqual(self.new('--name', 'Demo', '--github-url', str(self.bare), run=run), 0, self.text)
        self.assertEqual(self.published(), ['README.md'])
        self.assertNotIn('Nothing was created', self.text)
        self.assertIn('the first version is in the repository', self.text)
        self.assert_complete(self.demo)

    def test_push_refused_says_so_for_sure(self):
        def run(argv, **kw):
            if 'push' in argv:
                return Result(1, '', 'connection refused')
            return super(LostAnswerOfThePush, self).fake_run(argv, **kw)
        self.assertEqual(self.new('--name', 'Demo', '--github-url', str(self.bare), run=run), 1, self.text)
        self.assertEqual(self.refs(), [])
        self.assertIn('The first version is not in it', self.text)
        self.assertFalse(self.engine_instances.exists())


class UnusualReferenceNames(RealGitCase):
    """X14: the lines of ls-remote are split on LF and TAB only."""

    def test_tag_with_a_unicode_space(self):  # the verifier's proof
        blob = self.git('--git-dir', str(self.bare), 'hash-object', '-w', '--stdin', input='precious').strip()
        self.git('--git-dir', str(self.bare), 'update-ref', 'refs/tags/A\u00a0B', blob)
        before = self.refs()
        source = self.folder('wanted', {'wanted.txt': 'x'})
        code = self.new('--name', 'Demo', '--github-url', self.bare.as_uri(), '--project-dir', str(source), '--yes',
                        '--publish-files')
        self.assert_clean_stop(code, 1)
        self.assertIn('no branch', self.text)
        self.assertEqual(self.refs(), before)
        self.assertFalse(self.engine_instances.exists())

    def test_detached_head_without_any_branch_or_tag(self):  # gate on 484a8ee
        bare = ('--git-dir', str(self.bare))
        blob = self.git(*bare, 'hash-object', '-w', '--stdin', input='precious').strip()
        tree = self.git(*bare, 'mktree', input=f'100644 blob {blob}\tprecious.txt\n').strip()
        commit = self.git('-c', 'user.name=human', '-c', f'user.email={GIT_EMAIL}', *bare, 'commit-tree', tree,
                          '-m', 'saved', input='').strip()
        self.git(*bare, 'update-ref', '--no-deref', 'HEAD', commit)
        self.assertEqual(self.refs(), [])                           # no branch, no tag: only HEAD holds it
        source = self.folder('wanted', {'wanted.txt': 'x'})
        code = self.new('--name', 'Demo', '--github-url', str(self.bare), '--project-dir', str(source), '--yes',
                        '--publish-files')
        self.assert_clean_stop(code, 1)
        self.assertIn('not empty', self.text)
        self.assertEqual(self.refs(), [])
        self.assertEqual(self.git(*bare, 'rev-parse', 'HEAD').strip(), commit)
        self.assertFalse(self.engine_instances.exists())

    def test_lines_that_cannot_be_understood_stop(self):
        oid = '1' * 40
        self.assertEqual(wizard.read_refs(f'{oid}\tHEAD\n'), ({}, ['HEAD'], None))
        self.assertEqual(wizard.read_refs(f'{oid}\trefs/tags/A\u00a0B\n'), ({}, ['A\u00a0B'], None))
        self.assertEqual(wizard.read_refs(f'ref: refs/heads/main\tHEAD\n{oid}\tHEAD\n{oid}\trefs/heads/main\n'),
                         ({'main': oid}, [], 'main'))
        for text in (f'{oid} refs/heads/main\n', 'garbage\n', f'{oid}\t\n', f'xyz\trefs/heads/main\n'):
            with self.subTest(text=text):
                self.assertIsNone(wizard.read_refs(text))


class ExactBytes(RealGitCase):
    """X15: the first version holds exactly the confirmed files and bytes, whatever the git rules say."""

    def publish(self, files):
        source = self.root / 'source'
        source.mkdir()
        for rel, data in files.items():
            (source / rel).write_bytes(data)
        code = self.new('--name', 'Demo', '--github-url', str(self.bare), '--project-dir', str(source),
                        '--publish-files')
        self.assertEqual(code, 0, self.text)

    def blob(self, rel):
        return subprocess.run([self.real_git, '--git-dir', str(self.bare), 'show', f'main:{rel}'], check=True,
                              capture_output=True).stdout

    def test_an_ignored_file_is_still_published(self):  # the verifier's proof
        self.publish({'wanted.txt': b'x', '.gitignore': b'wanted.txt\n'})
        self.assertIn('Files: 2', self.text)
        self.assertEqual(self.published(), ['.gitignore', 'wanted.txt'])

    def test_end_of_lines_are_not_changed(self):
        self.publish({'wanted.txt': b'abc\r\n', '.gitattributes': b'*.txt text eol=lf\n'})
        self.assertEqual(self.blob('wanted.txt'), b'abc\r\n')

    def test_subfolders_names_and_executable_files(self):
        source = self.folder('source', {'b/z.txt': 'z', 'a.txt': 'a', 'a-b/c.txt': 'c', 'caf\u00e9.txt': 'e'})
        if os.name != 'nt':
            (source / 'run.sh').write_text('#!/bin/sh\n', encoding='utf-8')
            os.chmod(source / 'run.sh', 0o755)
        code = self.new('--name', 'Demo', '--github-url', str(self.bare), '--project-dir', str(source),
                        '--publish-files')
        self.assertEqual(code, 0, self.text)
        self.git('--git-dir', str(self.bare), 'fsck', '--strict')
        names = self.git('--git-dir', str(self.bare), '-c', 'core.quotepath=false', 'ls-tree', '-r', 'main')
        self.assertIn('caf\u00e9.txt', names)
        if os.name != 'nt':
            self.assertIn('100755 blob', [line for line in names.splitlines() if 'run.sh' in line][0])
        self.assertEqual(self.blob('b/z.txt'), b'z')

    def test_no_private_folder_is_left(self):
        private = self.root / 'temporary'
        private.mkdir()
        made = []

        def mkdtemp(*args, **kwargs):                       # the real one, in a folder only for this test
            made.append(tempfile.mkdtemp(*args, **{**kwargs, 'dir': str(private)}))
            return made[-1]

        with patch.object(wizard, 'tempfile', Mock(wraps=tempfile, mkdtemp=mkdtemp)):
            self.publish({'a.txt': b'a'})
        self.assertEqual([os.path.dirname(path) for path in made], [str(private)])      # made there, once
        self.assertEqual(os.listdir(private), [])


if __name__ == '__main__':
    unittest.main()
