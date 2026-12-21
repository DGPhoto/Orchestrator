import json
import subprocess
import unittest
from unittest.mock import patch

from test_v03_support import FakeProc, V03Case  # noqa: I001  (sets up the test environment first)
from orchestrator.core.util import ProcessLock
from orchestrator.ui import commands


class Start(V03Case):
    def beat_after_spawn(self):
        def hook():
            if self.popen_calls:
                self.write_state('heartbeat.json', {'epoch': self.clock.now()})
        self.clock.hooks.append(hook)

    def test_start_runs_engine_in_background_records_pid_and_opens_log_window(self):
        self.beat_after_spawn()
        self.assertEqual(self.orch('start'), 0)
        self.assertEqual(len(self.popen_calls), 1)
        argv, kw = self.popen_calls[0]
        self.assertEqual(argv[:6], ['/usr/bin/python3', '-m', 'orchestrator', '--instance', str(self.instance), 'supervise'])
        self.assertTrue(kw['start_new_session'])
        self.assertEqual(kw['stdin'], subprocess.DEVNULL)
        self.assertEqual(kw['cwd'], str(self.root / 'engine'))
        record = json.loads((self.instance / 'state' / 'launcher.json').read_text(encoding='utf-8'))
        self.assertEqual(record['pid'], 4242)
        self.assertEqual(record['epoch'], 1_800_000_000.0)
        self.assertEqual(len(self.window_calls), 1)
        self.assertEqual(self.window_calls[0][0], self.instance)
        self.assertIn('running in the background (process 4242)', self.text)
        self.assertIn('orch stop', self.text)
        self.assertIn('If no window appears, follow the activity with: orch log', self.text)

    def test_no_log_window_option(self):
        self.beat_after_spawn()
        self.assertEqual(self.orch('start', '--no-log-window'), 0)
        self.assertEqual(self.window_calls, [])
        self.assertIn('orch log', self.text)

    def test_first_start_approves_plan_later_starts_do_not(self):
        self.beat_after_spawn()
        self.orch('start', '--no-log-window')
        self.assertIn('--approve-plan', self.popen_calls[-1][0])
        self.write_state('service.json', {'plan': {'rev': 1, 'sha': 'x'}})
        self.orch('start', '--no-log-window')
        self.assertNotIn('--approve-plan', self.popen_calls[-1][0])
        self.orch('start', '--no-log-window', '--approve-plan')
        self.assertIn('--approve-plan', self.popen_calls[-1][0])

    def test_already_running_never_starts_second_engine(self):
        for name in ('supervisor.lock', 'instance.lock'):
            lock = ProcessLock(self.instance / name)
            self.assertTrue(lock.try_acquire())
            try:
                self.assertEqual(self.orch('start'), commands.EXIT_BUSY)
            finally:
                lock.release()
            self.assertEqual(self.popen_calls, [])
            self.assertEqual(self.window_calls, [])
            self.assertIn('already running', self.text)

    def test_fresh_background_start_counts_as_running(self):
        self.write_state('launcher.json', {'pid': 99, 'epoch': self.clock.now() - 5})
        self.assertEqual(self.orch('start', pid_alive=lambda pid: pid == 99), commands.EXIT_BUSY)
        self.assertEqual(self.popen_calls, [])
        # An old record or a dead process does not block a start.
        self.beat_after_spawn()
        self.write_state('launcher.json', {'pid': 99, 'epoch': self.clock.now() - 5})
        self.assertEqual(self.orch('start', '--no-log-window'), 0)
        self.write_state('launcher.json', {'pid': 99, 'epoch': self.clock.now() - 3600})
        self.assertEqual(self.orch('start', '--no-log-window', pid_alive=lambda pid: True), 0)

    def test_concurrent_start_is_refused(self):
        guard = ProcessLock(self.instance / 'state' / 'launcher.lock')
        self.assertTrue(guard.try_acquire())
        self.addCleanup(guard.release)
        self.assertEqual(self.orch('start'), commands.EXIT_BUSY)
        self.assertEqual(self.popen_calls, [])

    def test_engine_that_exits_reports_failure_without_window(self):
        self.proc = FakeProc(code=2)
        log = self.instance / 'logs' / 'engine-console.log'
        log.parent.mkdir()
        log.write_text('Avvio rifiutato: example reason\n', encoding='utf-8')
        self.assertEqual(self.orch('start'), 1)
        self.assertIn('could not start', self.text)
        self.assertIn('example reason', self.text)
        self.assertIn('orch doctor', self.text)
        self.assertEqual(self.window_calls, [])

    def test_slow_start_still_opens_window(self):
        self.assertEqual(self.orch('start'), 0)
        self.assertIn('still starting', self.text)
        self.assertEqual(len(self.window_calls), 1)

    def test_windows_background_flags_and_breakaway_fallback(self):
        self.beat_after_spawn()
        self.assertEqual(self.orch('start', '--no-log-window', platform='win32'), 0)
        kw = self.popen_calls[0][1]
        self.assertNotIn('start_new_session', kw)
        flags = kw['creationflags']
        self.assertTrue(flags & commands.CREATE_NO_WINDOW and flags & commands.CREATE_NEW_PROCESS_GROUP)
        self.assertTrue(flags & commands.CREATE_BREAKAWAY_FROM_JOB)

        calls = []

        def refusing(argv, **kw):
            calls.append(kw['creationflags'])
            if kw['creationflags'] & commands.CREATE_BREAKAWAY_FROM_JOB:
                raise PermissionError('job forbids breakaway')
            return self.proc
        self.write_state('heartbeat.json', {})
        self.assertEqual(self.orch('start', '--no-log-window', platform='win32', popen=refusing), 0)
        self.assertEqual(len(calls), 2)
        self.assertFalse(calls[1] & commands.CREATE_BREAKAWAY_FROM_JOB)

    def test_engine_command_line_is_accepted_by_cli(self):
        # The background command is the existing supervise command, not a new mechanism.
        from orchestrator import cli
        self.beat_after_spawn()
        self.orch('start', '--no-log-window')
        argv = self.popen_calls[0][0][3:]
        with patch('orchestrator.supervisor.supervise', return_value=0) as sup:
            self.assertEqual(cli.main(argv), 0)
        sup.assert_called_once_with(self.instance, 'human')


class Stop(V03Case):
    def inbox(self):
        folder = self.instance / 'control' / 'inbox'
        return [json.loads(p.read_text(encoding='utf-8')) for p in sorted(folder.glob('*.json'))] if folder.exists() else []

    def test_stop_when_not_running_sends_nothing(self):
        self.assertEqual(self.orch('stop'), 0)
        self.assertIn('not running', self.text)
        self.assertEqual(self.inbox(), [])

    def test_stop_waits_and_confirms(self):
        lock = ProcessLock(self.instance / 'supervisor.lock')
        self.assertTrue(lock.try_acquire())
        start = self.clock.now()
        self.clock.hooks.append(lambda: self.clock.now() - start >= 3 and lock.release())
        self.addCleanup(lock.release)
        self.assertEqual(self.orch('stop'), 0)
        [req] = self.inbox()
        self.assertEqual((req['cmd'], req['by'], req['args']), ('stop', 'human', {'now': False}))
        self.assertIn('Waiting', self.text)
        self.assertIn('Orchestrator stopped.', self.text)

    def test_stop_now_and_timeout_message(self):
        lock = ProcessLock(self.instance / 'instance.lock')
        self.assertTrue(lock.try_acquire())
        self.addCleanup(lock.release)
        self.assertEqual(self.orch('stop', '--now', '--wait', '5'), 0)
        [req] = self.inbox()
        self.assertEqual(req['args'], {'now': True})
        self.assertIn('will stop by itself', self.text)
        self.assertNotIn('Orchestrator stopped.', self.text)

    def test_stop_refused_by_engine(self):
        lock = ProcessLock(self.instance / 'instance.lock')
        self.assertTrue(lock.try_acquire())
        self.addCleanup(lock.release)

        def refuse():
            [path] = (self.instance / 'control' / 'inbox').glob('*.json')
            out = self.instance / 'control' / 'processed' / path.name
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps({'result': {'ok': False, 'error': 'not allowed'}}), encoding='utf-8')
        self.clock.hooks.append(refuse)
        self.assertEqual(self.orch('stop', '--wait', '30'), 1)
        self.assertIn('refused: not allowed', self.text)

    def test_stop_during_background_start_is_queued_not_lost(self):
        self.write_state('launcher.json', {'pid': 7, 'epoch': self.clock.now()})
        alive = {'value': True}
        self.clock.hooks.append(lambda: alive.update(value=False))
        self.assertEqual(self.orch('stop', pid_alive=lambda pid: alive['value']), 0)
        self.assertEqual([r['cmd'] for r in self.inbox()], ['stop'])
        self.assertIn('Orchestrator stopped.', self.text)


class PauseResume(V03Case):
    def test_pause_and_resume_are_queued_when_stopped(self):
        self.assertEqual(self.orch('pause'), 0)
        self.assertIn('stay paused when it starts', self.text)
        self.assertEqual(self.orch('resume'), 0)
        self.assertIn('continue when it starts', self.text)
        reqs = [json.loads(p.read_text(encoding='utf-8')) for p in sorted((self.instance / 'control' / 'inbox').glob('*.json'))]
        self.assertEqual(sorted(r['cmd'] for r in reqs), ['pause', 'resume'])
        self.assertTrue(all(r['by'] == 'human' for r in reqs))

    def test_pause_confirmed_by_running_engine(self):
        lock = ProcessLock(self.instance / 'instance.lock')
        self.assertTrue(lock.try_acquire())
        self.addCleanup(lock.release)

        def accept():
            for path in (self.instance / 'control' / 'inbox').glob('*.json'):
                out = self.instance / 'control' / 'processed' / path.name
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text(json.dumps({'result': {'ok': True}}), encoding='utf-8')
        self.clock.hooks.append(accept)
        self.assertEqual(self.orch('pause'), 0)
        self.assertIn('Work is paused', self.text)


if __name__ == '__main__':
    unittest.main()
