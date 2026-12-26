"""V48 (D1): the engine saves the work also when git does not know the person, and cleans up after a refused commit."""
import os
import unittest
from unittest.mock import patch

from helpers import Env, git  # noqa: I001  (sets up the test environment first)
from orchestrator.core.gitops import Git, GitError
from orchestrator.core.storage import ENGINE_IDENTITY, GIT_EMAIL
from orchestrator.core.util import write_json

UNKNOWN = ('git commit -m: exit 128; log a.log / b.log\n'
           'Author identity unknown\n\n*** Please tell me who you are.\n\nfatal: empty ident name not allowed')


class CommitCase(Env):
    def setUp(self):
        super().setUp()
        # No name in the environment nor in the settings of the computer; HOME is already a temporary folder.
        clean = {k: v for k, v in os.environ.items() if not k.startswith(('GIT_', 'EMAIL', 'XDG_'))}
        clean.update(GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=str(self.root / 'gitconfig'))
        env = patch.dict(os.environ, clean, clear=True)
        env.start()
        self.addCleanup(env.stop)

    def person(self, name='Some Person', email=GIT_EMAIL):
        (self.root / 'gitconfig').write_text(f'[user]\n\tname = {name}\n\temail = {email}\n', encoding='utf-8')

    def without_identity(self):
        project = self.project()
        for agent in project['agents'].values():
            del agent['git_identity']
        write_json(self.instance / 'project.json', project)

    def signed(self, ref='dev'):
        return git(self.root, '--git-dir', str(self.remote), 'log', '-1', '--format=%an <%ae>|%cn <%ce>', ref)

    def refuse_commits(self, error=UNKNOWN):
        """git refuses every commit until the returned list is emptied."""
        real, broken = Git.run, [True]

        def run(g, cwd, *args, **kw):
            if broken and args and args[0] == 'commit':
                raise GitError(error)
            return real(g, cwd, *args, **kw)
        p = patch.object(Git, 'run', run)
        p.start()
        self.addCleanup(p.stop)
        return broken

    def staged(self, svc):
        return git(svc.pipeline.repo_dir('T1'), 'diff', '--cached', '--name-only')


class Identity(CommitCase):
    def test_first_task_on_a_computer_where_git_knows_nobody(self):
        self.without_identity()
        svc = self.service()
        self.run_ticks(svc)
        self.assertEqual(self.tstate(svc, 'T1')['status'], 'DONE')
        engine = f"{ENGINE_IDENTITY['name']} <{ENGINE_IDENTITY['email']}>"
        self.assertEqual(self.signed(), f'{engine}|{engine}')

    def test_the_person_known_by_git_still_signs(self):
        self.without_identity()
        self.person()
        svc = self.service()
        self.run_ticks(svc)
        person = f'Some Person <{GIT_EMAIL}>'  # told apart from the engine by the name
        self.assertEqual(self.signed(), f'{person}|{person}')

    def test_the_identity_of_the_settings_comes_first(self):
        self.person()
        svc = self.service()
        self.run_ticks(svc)
        self.assertTrue(self.signed().startswith('Alpha <'), self.signed())


class RefusedCommit(CommitCase):
    def test_nothing_stays_half_saved_and_the_question_says_what_to_do(self):
        broken = self.refuse_commits()
        svc = self.service()
        self.run_ticks(svc)
        t = self.tstate(svc, 'T1')
        self.assertEqual(t['status'], 'BLOCKED_TECHNICAL')
        self.assertEqual(self.staged(svc), '')
        self.assertNotIn('publish_journal', t)
        repo = svc.pipeline.repo_dir('T1')
        self.assertEqual((repo / 'src' / 'a.txt').read_text(), 'A')  # the work is still there
        [q] = svc.questions.items('open')
        self.assertIn('while its finished work was being saved', q['summary'])
        self.assertIn('git config --global user.name', q['context'])
        self.assertIn(str(repo), q['context'])
        self.assertNotIn('Traceback', q['context'])
        # The answer is enough: nothing has to be repaired by hand.
        broken.clear()
        self.assertTrue(self.control(svc, 'answer', question=q['id'], text='1')['ok'])
        self.run_ticks(svc)
        self.assertEqual(self.tstate(svc, 'T1')['status'], 'DONE')

    def test_another_refusal_quotes_git(self):
        self.refuse_commits('git commit -m: exit 1; log a.log / b.log\nerror: something is wrong\n')
        svc = self.service()
        self.run_ticks(svc)
        [q] = svc.questions.items('open')
        self.assertIn('git said: error: something is wrong', q['context'])
        self.assertIn('ork doctor', q['context'])
        self.assertNotIn('git config', q['context'])

    def test_a_full_disk_is_not_a_question(self):
        self.refuse_commits('git commit -m: exit 128; log a.log / b.log\nfatal: No space left on device\n')
        svc = self.service()
        self.run_ticks(svc, 4)
        self.assertEqual(svc.questions.items('open'), [])

    def test_task_stopped_by_an_earlier_version_goes_on(self):
        """The earlier version left the files staged and its journal in the state of the task."""
        broken = self.refuse_commits()
        svc = self.service()
        with patch.object(type(svc.pipeline), 'undo_staging', lambda *a: False):
            self.run_ticks(svc)
        self.assertEqual(self.staged(svc), 'src/a.txt')
        self.assertIn('publish_journal', self.tstate(svc, 'T1'))
        broken.clear()
        [q] = svc.questions.items('open')
        self.control(svc, 'answer', question=q['id'], text='1')
        self.assertEqual(svc.questions.items('open'), [])
        self.run_ticks(svc)
        self.assertEqual(self.tstate(svc, 'T1')['status'], 'DONE')

    def test_files_staged_by_someone_else_are_not_touched(self):
        self.refuse_commits()
        svc = self.service()
        self.run_ticks(svc)
        git(svc.pipeline.repo_dir('T1'), 'add', 'src/a.txt')  # no journal: it is not the work of the engine
        [q] = svc.questions.items('open')
        self.control(svc, 'answer', question=q['id'], text='1')
        self.assertEqual(self.staged(svc), 'src/a.txt')
        [q] = svc.questions.items('open')
        self.assertIn(str(svc.pipeline.repo_dir('T1')), q['context'])


class FailedChecks(CommitCase):
    def test_the_log_window_tells_why(self):
        project = self.project()
        project['validation'] = {'steps': [{'name': 'tests', 'command': [
            project['agents']['alpha']['command'][0], '-c',
            'import sys; print("first"); print("AssertionError: 1 != 2"); sys.exit(3)']}]}
        write_json(self.instance / 'project.json', project)
        svc = self.service()
        self.run_ticks(svc, 3)
        svc.log.flush()
        text = (self.instance / 'logs' / 'activity.log').read_text(encoding='utf-8')
        line = next(x for x in text.splitlines() if 'Checks failed' in x)
        for part in ('exit code 3', 'Command: ', 'AssertionError: 1 != 2'):
            self.assertIn(part, line)


if __name__ == '__main__':
    unittest.main()
