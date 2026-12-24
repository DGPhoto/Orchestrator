"""V43: questions to Git leave no files; the logs that stay are limited, and cited ones are never removed."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from helpers import Env, read_json, write_json
from orchestrator.core import diskspace, gitops
from orchestrator.core.gitops import Git, GitError, read_only
from orchestrator.core.procs import ProcResult


def name(n, label='git'):
    """Log name of the command number ``n``: later numbers are newer."""
    return f'20260101T{n:012d}Z-{n:08x}-{label}'


class FakeGit:
    """Stands for run_process: writes the two log files as the real one does, without starting anything."""

    def __init__(self):
        self.count = 0
        self.code = 0
        self.size = 0
        self.stderr = ''

    def __call__(self, args, cwd, log_dir, label, **kw):
        self.count += 1
        Path(log_dir).mkdir(parents=True, exist_ok=True)
        out = Path(log_dir) / f'{name(self.count)}.log'
        err = out.with_name(out.stem + '.stderr.log')
        out.write_text('x' * self.size, encoding='utf-8')
        err.write_text(self.stderr, encoding='utf-8')
        return ProcResult(self.code, out, err, 0.0, stdout='answer', stderr=self.stderr)


class Folder(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.instance = Path(tmp.name)
        self.logs = self.instance / 'logs' / 'git' / '_integration'
        self.logs.mkdir(parents=True)

    def fill(self, first, last, size=0):
        for n in range(first, last + 1):
            (self.logs / f'{name(n)}.log').write_bytes(b'x' * size)
            (self.logs / f'{name(n)}.stderr.log').write_bytes(b'')

    def files(self):
        return sorted(p.name for p in self.logs.iterdir())


class Probes(Folder):
    def setUp(self):
        super().setUp()
        self.fake = FakeGit()
        p = patch.object(gitops, 'run_process', self.fake)
        p.start()
        self.addCleanup(p.stop)

    def git(self, files=None, size=None):
        logs = diskspace.GitLogs(self.instance, lambda: (files, size))
        logs.sweep(inline=True)
        return Git(self.logs, {}, logs=logs)

    def test_many_cycles_of_questions_leave_no_files(self):
        g = self.git()
        for _ in range(200):
            self.assertEqual(g.remote_url('.'), 'answer')
            g.sha('.')
            g.clean('.')
            g.branch('.')
            g.run('.', 'ls-remote', 'origin')
            g.ancestor('.', 'a', 'b')
        self.assertEqual(self.fake.count, 1200)
        self.assertEqual(self.files(), [])

    def test_no_as_an_answer_leaves_no_files(self):
        g = self.git()
        self.fake.code = 1
        for _ in range(50):
            self.assertFalse(g.ancestor('.', 'a', 'b'))
        self.assertEqual(self.files(), [])

    def test_failed_question_and_writes_keep_their_log(self):
        g = self.git()
        self.fake.code, self.fake.stderr = 128, 'fatal: broken'
        with self.assertRaises(GitError) as raised:
            g.sha('.')
        self.assertIn(self.files()[0], str(raised.exception))
        self.assertEqual((self.logs / self.files()[1]).read_text(encoding='utf-8'), 'fatal: broken')
        self.fake.code = 0
        for args in (('commit', '-m', 'x'), ('merge', 'x'), ('push', 'origin'), ('fetch', 'origin')):
            before = len(self.files())
            g.run('.', *args)
            self.assertEqual(len(self.files()), before + 2, args)

    def test_writes_stay_within_the_limit(self):
        g = self.git(files=20)
        for _ in range(300):
            g.fetch('.')
            self.assertLessEqual(len(self.files()), 20)
        self.assertIn(f'{name(300)}.log', self.files())

    def test_recent_failure_is_kept_until_its_message_is_saved(self):
        g = self.git(files=10)
        self.fake.code = 1
        g.run('.', 'merge', 'x', check=False)
        self.fake.code = 0
        for _ in range(60):
            g.fetch('.')
        self.assertIn(f'{name(1)}.log', self.files())
        self.assertIn(f'{name(1)}.stderr.log', self.files())
        self.assertNotIn(f'{name(2)}.log', self.files())

    def test_which_commands_only_read(self):
        for args in (('status', '--porcelain'), ('remote', 'get-url', 'origin'), ('branch', '-r', '--list', 'x'),
                     ('-c', 'a=b', '--git-dir', '/x', 'rev-parse', 'HEAD'), ('bundle', 'verify', '-q', 'x')):
            self.assertTrue(read_only(args), args)
        for args in (('remote', 'set-url', 'origin', 'x'), ('branch', '-f', 'x', 'y'), ('bundle', 'create', 'x'),
                     ('commit',), ('fetch', 'origin'), ('-c', 'status', 'add', '-A'), (), ('-c', 'status')):
            self.assertFalse(read_only(args), args)


class Limits(Folder):
    def prune(self, files=None, size=None, cited=frozenset(), before=None):
        return diskspace.prune_logs(self.logs, files, size, lambda: cited, before)

    def test_number(self):
        self.fill(1, 100)
        self.prune(files=20)
        left = self.files()
        self.assertEqual(len(left), 16)  # a little below the limit
        self.assertEqual(left[0], f'{name(93)}.log')
        self.assertEqual(self.prune(files=20), (0, 0))

    def test_total_size(self):
        self.fill(1, 10, size=1000)
        self.assertEqual(self.prune(size=5000)[1], 6000)
        self.assertEqual(self.files()[0], f'{name(7)}.log')

    def test_no_limit_and_under_the_limit(self):
        self.fill(1, 10, size=10)
        self.assertEqual(self.prune(), (0, 0))
        self.assertEqual(self.prune(files=20, size=100), (0, 0))
        self.assertEqual(len(self.files()), 20)

    def test_other_files_and_running_commands_are_not_touched(self):
        (self.logs / 'notes.log').write_text('mine', encoding='utf-8')
        self.fill(1, 30)
        self.prune(files=4, before=name(21))
        self.assertIn('notes.log', self.files())
        self.assertEqual(self.files()[0], f'{name(21)}.log')

    def test_cited_logs_stay(self):
        self.fill(1, 60)
        cite = [str(self.logs / f'{name(n)}.stderr.log') for n in range(1, 8)]
        write_json(self.instance / 'questions' / 'questions.json', {'next': 3, 'items': [
            {'id': 'Q-001', 'status': 'open', 'problem': f'git merge: exit 1; log {cite[0]}'},
            {'id': 'Q-002', 'status': 'answered', 'problem': f'log {cite[1]}'}]})
        write_json(self.instance / 'state' / 'tasks' / 'T1.json', {'blocked': {'reason': f'log {cite[2]} / x'}})
        write_json(self.instance / 'state' / 'service.json', {'quarantined': {'a': {'reason': cite[3]}}})
        write_json(self.instance / 'state' / 'services.json', {'network:app': {'reason': cite[4]}})
        # Windows paths, as they are written in JSON.
        write_json(self.instance / 'state' / 'tasks' / 'T2.json', {'waiting_reason': 'log C:\\logs\\' + Path(cite[5]).name})
        (self.instance / 'logs' / 'orchestrator.log').write_text(f'ERROR step failed: log {cite[6]}\n', encoding='utf-8')
        diskspace.prune_logs(self.logs, 10, None, lambda: diskspace.cited_logs(self.instance))
        for n in (1, 3, 4, 5, 6, 7):
            self.assertIn(f'{name(n)}.log', self.files())
            self.assertIn(f'{name(n)}.stderr.log', self.files())
        for n in (2, 8, 50):
            self.assertNotIn(f'{name(n)}.log', self.files())

    def test_nothing_is_removed_if_the_questions_cannot_be_read(self):
        self.fill(1, 30)
        path = self.instance / 'questions' / 'questions.json'
        path.parent.mkdir()
        path.write_text('{broken', encoding='utf-8')
        diskspace.prune_logs(self.logs, 4, None, lambda: diskspace.cited_logs(self.instance))
        self.assertEqual(len(self.files()), 60)

    def test_settings_and_defaults(self):
        self.assertEqual(diskspace.git_limits({}), (500, 20 * 1024 * 1024))
        self.assertEqual(diskspace.git_limits({'logging': {'git_max_files': 7, 'git_max_bytes': None}}), (7, None))
        for wrong in (0, -1, True, 'many', 1.5):
            self.assertEqual(diskspace.git_limits({'logging': {'git_max_files': wrong}})[0], 500)
        self.assertEqual(diskspace.min_free({}), 1024 ** 3)
        for wrong in (-1, True, 'much', float('nan'), float('inf')):
            self.assertEqual(diskspace.min_free({'monitoring': {'min_free_disk_bytes': wrong}}), 1024 ** 3)
        self.assertEqual(diskspace.min_free({'monitoring': {'min_free_disk_bytes': None}}), 0)


class Engine(Env):
    """Real Git, whole engine."""

    def setUp(self):
        super().setUp()
        self.logs = self.instance / 'logs' / 'git'

    def names(self, folder='_integration'):
        return sorted(p.name for p in (self.logs / folder).glob('*'))

    def test_idle_cycles_add_no_files(self):
        plan = self.plan()
        plan['tasks'].append(self.task('T2', ['other/*'], deps=['T1'],
                                       approval_required=[{'id': 'A1', 'role': 'product_owner', 'stage': 'start'}]))
        write_json(self.instance / 'plan.json', plan)
        svc = self.service()
        self.run_ticks(svc, 8)
        self.assertEqual(self.tstate(svc, 'T1')['status'], 'DONE')
        before = self.names()
        self.assertTrue(before)  # clone, push and merge keep theirs
        calls = []
        real = gitops.run_process
        with patch.object(gitops, 'run_process', side_effect=lambda *a, **k: calls.append(a) or real(*a, **k)):
            self.run_ticks(svc, 10)
        self.assertGreaterEqual(len(calls), 10)  # the engine does ask Git at every cycle
        self.assertEqual(self.names(), before)

    def test_files_left_by_an_older_version_are_removed_at_start(self):
        data = self.project()
        data['logging'] = {'git_max_files': 10}
        write_json(self.instance / 'project.json', data)
        for folder in ('_integration', 'T9'):
            (self.logs / folder).mkdir(parents=True)
            for n in range(1, 101):
                (self.logs / folder / f'{name(n)}.log').write_text('', encoding='utf-8')
        svc = self.service()
        for folder in ('_integration', 'T9'):
            self.assertEqual(len(self.names(folder)), 8)
        self.run_ticks(svc, 8)
        self.assertEqual(self.tstate(svc, 'T1')['status'], 'DONE')
        self.assertLessEqual(len(self.names()), 10)
        self.assertLessEqual(len(self.names('T1')), 10)

    def test_state_of_the_previous_version(self):
        """No V43 field in the saved state or in the settings."""
        svc = self.service()
        self.run_ticks(svc, 2)
        svc.release()
        state = read_json(self.instance / 'state' / 'service.json')
        self.assertNotIn('disk_low', json.dumps(state))
        again = self.service(approve=False)
        self.run_ticks(again, 8)
        self.assertEqual(self.tstate(again, 'T1')['status'], 'DONE')


if __name__ == '__main__':
    unittest.main()
