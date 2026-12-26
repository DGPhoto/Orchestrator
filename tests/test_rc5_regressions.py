"""RC4 review: same-tick subprocess logs and native parallel Git bootstrap.

No mocks of Git in the concurrency regressions: the clock is deliberately
coarse, as it can be on Windows, to make the earlier collision deterministic.
"""
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from unittest.mock import patch

from helpers import Env, git
from orchestrator.core import procs
from orchestrator.core.gitops import Git, GitError, IntegrityError


class LogIsolation(Env):
    def test_r1_overlapping_commands_at_identical_timestamp(self):
        logdir = self.instance / 'logs' / 'git' / '_integration'
        barrier = threading.Barrier(2)
        original = procs.tracked_popen

        @contextmanager
        def finish_together(*args, **kwargs):
            with original(*args, **kwargs) as proc:
                yield proc
                # Both children have completed before either result is read.
                barrier.wait(timeout=30)

        def command(value):
            with procs.process_scope(self.instance/'state'/'processes', value):
                return procs.run_process([sys.executable, '-c',
                                          f'import sys; print({value!r}); print({("err-"+value)!r}, file=sys.stderr)'],
                                         self.root, logdir, 'git', timeout=30)

        with patch.object(procs, 'stamp', return_value='20261209T220000000000Z'), \
             patch.object(procs, 'tracked_popen', finish_together), ThreadPoolExecutor(2) as pool:
            a, b = list(pool.map(command, ('dev', 'other')))
        self.assertEqual((a.returncode, b.returncode), (0, 0))
        self.assertEqual((a.stdout.strip(), b.stdout.strip()), ('dev', 'other'))
        self.assertEqual((a.stderr.strip(), b.stderr.strip()), ('err-dev', 'err-other'))
        self.assertEqual(len({a.stdout_path, a.stderr_path, b.stdout_path, b.stderr_path}), 4)
        for result in (a, b):
            self.assertEqual(result.stdout_path.read_text(encoding='utf-8'), result.stdout)
            self.assertEqual(result.stderr_path.read_text(encoding='utf-8'), result.stderr)
        self.assertEqual(procs.scan_processes(self.instance/'state'/'processes'), [])

    def test_r1_completed_command_log_never_overwritten_at_same_timestamp(self):
        with patch.object(procs, 'stamp', return_value='same-tick'):
            a = procs.run_process([sys.executable, '-c', 'print("first")'], self.root, self.root/'logs', 'git')
            b = procs.run_process([sys.executable, '-c', 'print("second")'], self.root, self.root/'logs', 'git')
        self.assertNotEqual(a.stdout_path, b.stdout_path)
        self.assertEqual(a.stdout_path.read_text(encoding='utf-8').strip(), 'first')
        self.assertEqual(b.stdout_path.read_text(encoding='utf-8').strip(), 'second')


class Bootstrap(Env):
    branches = ('dev', 'other')

    def test_r1_concurrent_integration_bootstrap_same_clock_tick(self):
        svc = self.service()
        barrier = threading.Barrier(2)
        def bootstrap(branch):
            with procs.process_scope(svc.process_registry, branch):
                barrier.wait(timeout=30)
                return svc.pipeline.ensure_integration('app', branch)

        # Runs natively on Windows too: two branches, one remote, one shared
        # Git log directory, actual clone/switch/push/record operations.
        with patch.object(procs, 'stamp', return_value='same-tick'), ThreadPoolExecutor(2) as pool:
            results = list(pool.map(bootstrap, self.branches))
        for branch, (clone, record) in zip(self.branches, results):
            self.assertEqual(git(clone, 'branch', '--show-current'), branch)
            self.assertEqual(git(clone, 'rev-parse', 'HEAD'), self.base)
            self.assertEqual(self.remote_sha(branch), self.base)
            self.assertEqual(record['head'], self.base)
            self.assertEqual(svc.store.integration('app', branch), record)
        self.assertEqual(procs.scan_processes(svc.process_registry), [])
        logdir = svc.pipeline.log_dir('_integration', 'git')
        # V43: only commands that write leave their two files: clone, switch and push of each branch.
        logs = set(logdir.glob('*.log'))
        self.assertEqual(len(logs), 12)
        # A command that fails keeps them too, even if it only reads: they are needed to find the cause.
        with self.assertRaises(GitError) as raised:
            svc.pipeline.git('_integration').run(results[0][0], 'rev-parse', '--verify', 'no-such-branch')
        failed = set(logdir.glob('*.log')) - logs
        self.assertEqual(len(failed), 2)
        self.assertTrue(any(p.name in str(raised.exception) and p.read_text(encoding='utf-8') for p in failed))

    def test_r1_switch_mismatch_preserves_evidence_and_never_adopts(self):
        svc = self.service()
        original = Git._run_result
        def wrong_branch(self, cwd, *args, **kwargs):
            result = original(self, cwd, *args, **kwargs)
            if args == ('branch', '--show-current'):
                result.stdout = 'wrong-branch\n'
                result.stdout_path.write_text(result.stdout, encoding='utf-8')
            return result
        with patch.object(Git, '_run_result', wrong_branch):
            with self.assertRaises(IntegrityError) as raised:
                svc.pipeline.ensure_integration('app', 'dev')
        detail = str(raised.exception)
        for fragment in ('Unexpected branch', 'wrong-branch', 'exit=0', 'stdout=', 'stderr=', 'switch:', '.log'):
            self.assertIn(fragment, detail)
        self.assertFalse(svc.pipeline.integration_dir('app', 'dev').exists())
        self.assertIsNone(svc.store.integration('app', 'dev'))
        self.assertEqual(git(self.root, '--git-dir', str(self.remote), 'branch', '--list', 'dev'), '')

    def test_r1_wrong_head_not_pushed_or_adopted(self):
        svc = self.service()
        original = Git._run_result
        def wrong_head(self, cwd, *args, **kwargs):
            result = original(self, cwd, *args, **kwargs)
            if args == ('rev-parse', 'HEAD'):
                result.stdout = '0'*40 + '\n'
                result.stdout_path.write_text(result.stdout, encoding='utf-8')
            return result
        with patch.object(Git, '_run_result', wrong_head):
            with self.assertRaisesRegex(IntegrityError, 'Unexpected HEAD.*switch:'):
                svc.pipeline.ensure_integration('app', 'dev')
        self.assertFalse(svc.pipeline.integration_dir('app', 'dev').exists())
        self.assertIsNone(svc.store.integration('app', 'dev'))
        self.assertEqual(git(self.root, '--git-dir', str(self.remote), 'branch', '--list', 'dev'), '')
