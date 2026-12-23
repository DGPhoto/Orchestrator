"""V32, V4RC14-X01, X06, X07: nothing goes online without its own clear confirmation."""
import unittest
from unittest.mock import patch

from test_v32_support import Keys, RealGitCase, Result, V32Case
from orchestrator.core.storage import GIT_EMAIL
from orchestrator.ui import wizard

REMAINING = ('', '', '', '', '')     # coder, reviewer, coders, autonomy, check


class WhereTheFilesComeFrom(RealGitCase):
    """X01: a relative folder starts from where the command is given, never from the home folder."""

    def setUp(self):
        super().setUp()
        (self.home / 'unrelated.txt').write_text('private', encoding='utf-8')
        self.wanted = self.folder('work/wanted', {'wanted.txt': 'x'})

    def scripted(self, folder, *more):
        return self.new('--name', 'Demo', '--github-url', str(self.bare), '--project-dir', str(folder), *more)

    def test_the_dot_without_a_confirmation_publishes_nothing(self):  # the verifier's proof
        self.stand_in(self.wanted)
        self.assert_clean_stop(self.scripted('.'), 1)
        self.assertEqual(self.refs(), [])
        for text in ('--publish-files', str(self.wanted), str(self.bare), 'wanted.txt', 'Files: 1'):
            self.assertIn(text, self.text)
        self.assertNotIn('unrelated.txt', self.text)
        self.assertFalse(self.engine_instances.exists())

    def test_a_general_yes_does_not_publish(self):
        self.stand_in(self.wanted)
        self.assert_clean_stop(self.scripted('.', '--yes'), 1)
        self.assertEqual(self.refs(), [])

    def test_relative_forms_publish_only_the_folder_meant(self):
        for i, (start, typed) in enumerate(((self.wanted, '.'), (self.wanted, '../wanted'),
                                            (self.wanted.parent, 'wanted'), (self.wanted.parent, './wanted/'))):
            with self.subTest(typed=typed):
                self.bare = self.root / f'remote{i}.git'
                self.git('init', '-q', '--bare', str(self.bare))
                self.stand_in(start)
                self.assertEqual(self.new('--name', f'Demo {i}', '--github-url', str(self.bare), '--project-dir', typed,
                                          '--publish-files'), 0, self.text)
                self.assertEqual(self.published(), ['wanted.txt'])

    def test_home_and_what_contains_it_are_refused_in_every_form(self):
        link = self.link('innocent', self.home)
        (self.home / 'sub').mkdir()
        for start, typed in ((self.home, '.'), (self.home / 'sub', '..'), (self.root, 'innocent'), (self.root, '~'),
                             (self.root, str(self.home)), (self.root, str(link)),
                             (self.root, str(self.home) + '/sub/..'), (self.root, '.'), (self.root, '/')):
            with self.subTest(start=start, typed=typed):
                self.stand_in(start)
                self.assert_clean_stop(self.scripted(typed, '--yes', '--publish-files'), 2)
                self.assertEqual(self.refs(), [])
        self.assertFalse(self.engine_instances.exists())

    def test_personal_engine_settings_and_key_folders_are_refused(self):
        settings = self.system().settings.parent
        (self.root / 'config').mkdir(exist_ok=True)
        (self.root / 'config' / 'user-dirs.dirs').write_text('XDG_DOCUMENTS_DIR="$HOME/Documenti"\n', encoding='utf-8')
        for folder in (self.home / 'Documents', self.home / 'Desktop', self.home / 'Documenti', self.home / '.ssh',
                       self.home / '.ssh' / 'keys', self.root / 'engine', settings):
            with self.subTest(folder=folder):
                folder.mkdir(parents=True, exist_ok=True)
                (folder / 'file.txt').write_text('x', encoding='utf-8')
                self.assert_clean_stop(self.scripted(folder, '--yes', '--publish-files'), 2)
                self.assertEqual(self.refs(), [])

    def test_a_folder_inside_documents_is_fine(self):
        inner = self.home / 'Documents' / 'demo'
        inner.mkdir(parents=True)
        (inner / 'a.txt').write_text('x', encoding='utf-8')
        self.assertEqual(self.scripted('~/Documents/demo', '--publish-files'), 0, self.text)
        self.assertEqual(self.published(), ['a.txt'])

    def test_a_link_shows_the_real_folder(self):
        link = self.link('alias', self.wanted)
        self.assert_clean_stop(self.scripted(link), 1)
        self.assertIn(str(link), self.text)
        self.assertIn(f'really {self.wanted}', self.text)

    def test_local_project_in_the_dot(self):
        self.stand_in(self.home)
        self.assert_clean_stop(self.new(*self.LOCAL, '--project-dir', '.'), 2)
        self.assertFalse(self.engine_instances.exists())
        self.stand_in(self.wanted)
        self.assertEqual(self.new(*self.LOCAL, '--project-dir', '.'), 0, self.text)
        self.assertEqual(self.project('demo').data['storage']['project_dir'], str(self.wanted))


class InteractivePublication(RealGitCase):
    def setUp(self):
        super().setUp()
        self.wanted = self.folder('work/wanted', {f'f{i:02}.txt': 'x' for i in range(30)})

    def session(self, folder, *end):
        keys = Keys('Demo', '', '1', str(self.bare), str(folder), *REMAINING, *end)
        return self.orch_default('new-project', stdin=keys)

    def test_enter_to_the_end_publishes_nothing(self):  # the verifier's proof, on an ordinary folder
        self.session(self.wanted, '', '', '')
        self.assertEqual(self.refs(), [])
        for text in (str(self.wanted), str(self.bare), 'Files: 30', 'f00.txt', '... and 10 more',
                     'Put these 30 files online?', 'Nothing was created'):
            self.assertIn(text, self.text)
        self.assertFalse(self.engine_instances.exists())

    def test_documents_is_refused_and_asked_again(self):
        documents = self.home / 'Documents'
        documents.mkdir()
        (documents / 'letter.txt').write_text('x', encoding='utf-8')
        self.assertEqual(self.session(documents, '', ''), 0, self.text)   # one more Enter: start with a README
        self.assertIn('general folder for all your documents', self.text)
        self.assertEqual(self.published(), ['README.md'])

    def test_a_clear_yes_publishes(self):
        self.assertEqual(self.session(self.wanted, 'y', ''), 0, self.text)
        self.assertEqual(len(self.published()), 30)

    def test_yes_to_the_files_and_no_to_the_project(self):
        self.assertEqual(self.session(self.wanted, 'y', 'n'), 0, self.text)
        self.assertEqual(self.refs(), [])

    def test_files_changed_after_the_yes_are_not_published(self):
        def then(action):
            def at_last_question():
                action()
                return 'y'
            return at_last_question
        for name, action in (('new', lambda: (self.wanted / 'plan-b.txt').write_text('s', encoding='utf-8')),
                             ('edited', lambda: (self.wanted / 'f01.txt').write_text('other', encoding='utf-8')),
                             ('gone', lambda: (self.wanted / 'f02.txt').unlink())):
            with self.subTest(name):
                self.assert_clean_stop(self.session(self.wanted, 'y', then(action)), 1)
                self.assertIn('changed after you agreed', self.text)
                self.assertEqual(self.refs(), [])
                self.assertFalse(self.engine_instances.exists())

    def test_repository_filled_after_the_yes_is_not_touched(self):
        def filled():
            other = self.folder('other', {'theirs.txt': 'x'})
            for args in (['init', '-q'], ['symbolic-ref', 'HEAD', 'refs/heads/trunk'], ['add', '.'],
                         ['-c', 'user.name=t', '-c', f'user.email={GIT_EMAIL}', '-c', 'commit.gpgsign=false',
                          'commit', '-qm', 'x'], ['push', '-q', str(self.bare), 'trunk']):
                self.git('-C', str(other), *args)
            self.after = self.refs()
            return 'y'
        self.assert_clean_stop(self.session(self.wanted, 'y', filled), 1)
        self.assertIn('not empty any more', self.text)
        self.assertEqual(self.refs(), self.after)


class OnlyTags(RealGitCase):
    """X07: a repository without branches but with other references is not empty."""

    def blob(self):
        return self.git('--git-dir', str(self.bare), 'hash-object', '-w', '--stdin', input='precious').strip()

    def test_every_reference_counts(self):  # refs/tags/v1 is the verifier's proof
        source = self.folder('wanted', {'wanted.txt': 'x'})
        blob = self.blob()
        for ref in ('refs/tags/v1', 'refs/notes/commits', 'refs/custom/thing'):
            with self.subTest(ref):
                self.git('--git-dir', str(self.bare), 'update-ref', ref, blob)
                before = self.refs()
                self.assert_clean_stop(self.new('--name', 'Demo', '--github-url', str(self.bare), '--project-dir',
                                                str(source), '--yes', '--publish-files'), 1)
                self.assertIn('no branch', self.text)
                self.assertEqual(self.refs(), before)
                self.assertFalse(self.engine_instances.exists())
                self.git('--git-dir', str(self.bare), 'update-ref', '-d', ref)

    def test_interactive_asks_another_address(self):
        self.git('--git-dir', str(self.bare), 'update-ref', 'refs/tags/v1', self.blob())
        before = self.refs()
        self.assert_clean_stop(self.orch_default('new-project', stdin=Keys('Demo', '', '1', str(self.bare))), 1)
        self.assertIn('it holds: v1', self.text)
        self.assertEqual(self.refs(), before)


class CreationOnGitHub(V32Case):
    """X06: gh creates the repository only after everything else is settled, and is never forgotten."""
    START = ('Demo', '', '2', '', 'y')          # GitHub, new repository, private, yes
    URL = 'https://github.com/someone/demo.git'

    def setUp(self):
        super().setUp()
        self.which_map['gh'] = '/bin/gh'

    def created(self):
        return [c for c in self.calls('gh') if c[1:3] == ['repo', 'create']]

    def test_final_no_creates_nothing_online(self):  # the verifier's proof
        self.assertEqual(self.orch_default('new-project', stdin=Keys(*self.START, '', *REMAINING, 'n')), 0)
        self.assertIn('Nothing was created', self.text)
        self.assertEqual(self.created(), [])

    def test_interruptions_create_nothing_online(self):
        for keys in (self.START, (*self.START, '', '', '')):
            for end in ((), (KeyboardInterrupt(),)):
                with self.subTest(keys=len(keys), end=end):
                    self.assertNotEqual(self.orch_default('new-project', stdin=Keys(*keys, *end)), 0)
                    self.assertEqual(self.created(), [])

    def test_wrong_options_are_refused_before_creating(self):
        args = ('--name', 'Demo', '--create-github-repo', '--yes')
        for extra in (('--coders', '4'), ('--validation', '"open'), ('--project-dir', str(self.root / 'missing'))):
            with self.subTest(extra):
                self.assert_clean_stop(self.new(*args, *extra), 2)
                self.assertEqual(self.created(), [])

    def test_files_that_need_a_confirmation_stop_before_creating(self):
        source = self.folder('wanted', {'wanted.txt': 'x'})
        self.assert_clean_stop(self.new('--name', 'Demo', '--create-github-repo', '--yes', '--public', '--project-dir',
                                        str(source)), 1)
        self.assertIn('Everybody on the Internet', self.text)
        self.assertEqual(self.created(), [])

    def test_failure_after_the_creation_says_what_exists_and_how_to_go_on(self):
        real = self.fake_run

        def push_refused(argv, **kw):
            return Result(1, '', 'fatal: unable to access') if 'push' in argv else real(argv, **kw)
        self.assert_clean_stop(self.new('--name', 'Demo', '--create-github-repo', '--yes', run=push_refused), 1)
        self.assertEqual(len(self.created()), 1)
        for text in (self.URL, 'is still there', '--github-url'):
            self.assertIn(text, self.text)
        self.assertNotIn('Nothing was created', self.text)
        self.assertFalse(self.engine_instances.exists())
        self.assertEqual(self.new('--name', 'Demo', '--github-url', self.URL), 0, self.text)  # the way shown works

    def test_ctrl_c_after_the_creation_says_what_exists(self):
        with patch.object(wizard, 'first_version', side_effect=KeyboardInterrupt):
            self.assertEqual(self.new('--name', 'Demo', '--create-github-repo', '--yes'), 130)
        self.assertIn(f'{self.URL} was created', self.text)
        self.assertFalse(self.engine_instances.exists())

    def test_no_answer_from_github_is_not_called_nothing(self):
        real = self.fake_run
        for silent in (['repo', 'create'], 'push'):
            def run(argv, **kw):
                if argv[1:3] == silent or silent in argv:
                    raise TimeoutError('no answer')
                return real(argv, **kw)
            with self.subTest(silent):
                self.assert_clean_stop(self.new('--name', 'Demo', '--create-github-repo', '--yes', run=run), 1)
                self.assertIn('may already exist on GitHub' if silent != 'push' else 'may or may not be there', self.text)
                self.assertNotIn('Nothing was created', self.text)


if __name__ == '__main__':
    unittest.main()
