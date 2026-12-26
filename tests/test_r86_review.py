import io
import sys
import threading
import time
from contextlib import redirect_stdout
from types import SimpleNamespace
from unittest.mock import patch

from helpers import Env, REAL_HOME, probe_bash, read_json, unittest, write_json
from orchestrator.cli import cmd_status
from orchestrator.adapters.quota_reset import parse_reset
from orchestrator.core.eventlog import read_events
from orchestrator.core.service import Job
from orchestrator.core.services import WAITING_QUOTA
from orchestrator.core.state import new_task_state
from orchestrator.core.validation import bash_warning, run_validation


class Isolation(unittest.TestCase):
    def test_guard(self):
        for exe in ('claude', '/bin/codex.exe'):
            with self.assertRaises(AssertionError):
                sys.audit('subprocess.Popen', exe, [exe], None, None)
        for event in ('os.scandir', 'open'):
            with self.assertRaises(AssertionError):
                sys.audit(event, str(REAL_HOME / '.codex' / 'sessions'))

    def test_bash_probe(self):
        for output, usable in ((b'[][ok]', False), (b'[3][]', False), (b'[3][ok]\n', True)):
            with patch('helpers.subprocess.run', return_value=SimpleNamespace(stdout=output, returncode=0)):
                self.assertEqual(probe_bash(), usable)

    def test_resolution(self):
        for platform, path, warn in [('linux', '/usr/bin/bash', False),
                                     ('win32', 'C:/Windows/System32/bash.exe', True),
                                     ('win32', 'C:/Local/Microsoft/WindowsApps/bash.exe', True),
                                     ('win32', 'C:/Program Files/Git/bin/bash.exe', False)]:
            with patch.object(sys, 'platform', platform), patch('shutil.which', return_value=path):
                self.assertEqual(bool(bash_warning(['bash'])), warn)


class Review(Env):
    def test_reset_and_backoff(self):
        svc = self.service()
        for hour in (1, 3, 5, 9, 18, 23):
            now = time.mktime((2026, 1, 15, hour, 0, 0, 0, 0, -1))
            reset = parse_reset('resets 5:20am', now, scheduling=True)
            if hour <= 5:
                self.assertEqual(reset, now + (5-hour)*3600 + 1200)
            else:
                self.assertIsNone(reset)
                svc.services.temporary('alpha', WAITING_QUOTA, 'quota', reset, [600])
                self.assertEqual(svc.services.get('alpha')['next_attempt'], self.clock.now() + 600)

    def test_deferred_review(self):
        svc = self.service()
        self.run_ticks(svc, 3)
        job = svc.jobs['T1']
        self.assertEqual(job.step, 'review')
        self.assertEqual(job.state['verdict'], 'APPROVED')
        self.assertTrue(self.control(svc, 'task-redevelop', task='T1', reason='rifare')['deferred'])
        pending = svc.store.task('T1')['redevelop_pending']
        self.assertEqual(pending['by'], 'op')
        self.assertTrue(pending['at'])
        svc.reap()
        state = svc.store.task('T1')
        self.assertEqual(state['last_redevelop'], pending)
        self.assertEqual(state['step'], 'develop')
        self.assertIn('rifare', state['feedback'])
        svc.tick()
        self.assertEqual(svc.jobs['T1'].step, 'develop')
        self.assertEqual(self.remote_sha('dev'), self.base)

    def test_recover_pending_without_inbox(self):
        svc = self.service()
        state = new_task_state('T1')
        self.assertNotIn('redevelop_pending', state)
        state.update(step='review', status='READY')
        svc.store.save_task(state)
        svc.jobs['T1'] = Job('T1', 'review', svc.task('T1'), state, 0, threading.Event())
        self.assertTrue(svc.cmd_redevelop('T1', 'rifare', 'op')['deferred'])
        # A stale worker checkpoint must not overwrite the durable request.
        state.update(step='integrate', verdict='APPROVED')
        svc.save_task(state)
        svc.jobs.clear()
        svc.release()
        restarted = self.service(approve=False)
        with patch.object(restarted, '_run_job'):
            restarted.tick()
        self.assertEqual(restarted.jobs['T1'].step, 'develop')
        self.assertIn('rifare', restarted.store.task('T1')['feedback'])

    def test_pending_after_publish_commit(self):
        svc = self.service()
        svc.tick()
        svc.reap()
        before = svc.store.task('T1')
        svc.tick()
        svc.reap()
        committed = svc.store.task('T1')['expected_head']
        self.assertNotEqual(committed, before['expected_head'])
        # Crash dopo commit, prima del salvataggio del nuovo HEAD.
        pending = dict(reason='rifare', by='op', at='2026-01-15T00:00:00Z')
        before.update(publish_journal=dict(prev=before['expected_head'], paths=['src/a.txt']),
                      redevelop_pending=pending)
        svc.store.save_task(before)
        svc.tick()
        self.assertIn('T1', svc.jobs)
        svc.reap()
        state = svc.store.task('T1')
        self.assertEqual(state['expected_head'], committed)
        self.assertNotIn('publish_journal', state)
        self.assertEqual(state['last_redevelop'], pending)
        self.assertEqual((state['status'], state['step']), ('READY', 'develop'))
        self.assertEqual(self.remote_sha('dev'), self.base)

    def test_pending_before_integration_merge(self):
        svc = self.service()
        self.run_ticks(svc, 3)
        svc.reap()
        t = svc.store.task('T1')
        t['integration_journal'] = dict(branch='dev', base=t['base'], candidate=t['candidate'])
        t['redevelop_pending'] = dict(reason='rifare', by='op', at='2026-01-15T00:00:00Z')
        svc.store.save_task(t)
        svc.tick()
        svc.reap()
        state = svc.store.task('T1')
        self.assertNotIn('integration_journal', state)
        self.assertEqual(state['step'], 'develop')
        self.assertEqual(self.remote_sha('dev'), self.base)

    def test_pending_after_integration_push(self):
        svc = self.service()
        self.run_ticks(svc, 3)
        svc.reap()
        before = svc.store.task('T1')
        svc.tick()
        svc.reap()
        self.assertEqual(self.remote_sha('dev'), before['candidate'])
        before['integration_journal'] = dict(branch='dev', base=before['base'], candidate=before['candidate'])
        before['redevelop_pending'] = dict(reason='rifare', by='op', at='2026-01-15T00:00:00Z')
        svc.store.save_task(before)
        svc.tick()
        svc.reap()
        state = svc.store.task('T1')
        self.assertEqual(state['status'], 'DONE')
        self.assertNotIn('integration_journal', state)
        self.assertNotIn('redevelop_pending', state)
        self.assertIn('redevelop_superseded', [e['event'] for e in read_events(self.instance / 'logs')])

    def test_pending_refresh_without_merge(self):
        svc = self.service()
        self.run_ticks(svc, 3)
        svc.reap()
        t = svc.store.task('T1')
        t['refresh_journal'] = dict(prev_head=t['expected_head'], merge_with=t['base'])
        t['redevelop_pending'] = dict(reason='rifare', by='op', at='2026-01-15T00:00:00Z')
        svc.store.save_task(t)
        svc.tick()
        svc.reap()
        state = svc.store.task('T1')
        self.assertNotIn('refresh_journal', state)
        self.assertEqual(state['step'], 'develop')
        self.assertEqual(self.remote_sha('dev'), self.base)

    def test_pending_reload(self):
        path = self.instance / 'project.json'
        cfg = self.project()
        cfg['monitoring']['config_reload_warn_seconds'] = 10
        write_json(path, cfg)
        svc = self.service()
        svc.jobs['T1'] = Job('T1', 'develop', {}, {}, 0, threading.Event())
        cfg['workers']['development'] = 2
        write_json(path, cfg)
        svc.tick()
        message = 'project.json will be read again after: T1 (develop)'
        with redirect_stdout(io.StringIO()) as out:
            cmd_status(self.instance)
        self.assertIn(message, out.getvalue())
        self.assertIn(message, (self.instance / 'PROGRESS.md').read_text(encoding='utf-8'))
        hb = read_json(self.instance / 'state/heartbeat.json')
        self.assertEqual(hb['config_reload_pending']['message'], message)
        self.assertFalse(hb['config_reload_pending']['warned'])
        self.clock.advance(10)
        self.run_ticks(svc, 2)
        events = [e['event'] for e in read_events(self.instance / 'logs')]
        self.assertEqual(events.count('config_reload_pending'), 1)
        self.assertEqual(events.count('config_reload_warning'), 1)
        cfg['workers']['development'] = 3
        write_json(path, cfg)
        svc.tick()
        events = [e['event'] for e in read_events(self.instance / 'logs')]
        self.assertEqual(events.count('config_reload_pending'), 2)
        self.assertTrue(svc.svc['config_reload_pending']['warned'])
        self.assertEqual(svc.svc['config_reload_pending']['since'], hb['config_reload_pending']['since'])
        svc.jobs.clear()
        with patch.object(svc, 'dispatch'):
            svc.tick()
        self.assertNotIn('config_reload_pending', svc.svc)
        self.assertEqual(svc.config.data['workers']['development'], 3)

    def test_wsl_log_and_status(self):
        cfg = self.project()
        command = ['bash', 'run.sh']
        cfg['validation']['steps'][0]['command'] = command
        write_json(self.instance / 'project.json', cfg)
        log = self.root / 'out.log'
        log.touch()
        result = SimpleNamespace(stdout='', stderr='', returncode=0, timed_out=False,
                                 cancelled=False, stdout_path=log)
        with patch.object(sys, 'platform', 'win32'), patch('shutil.which', return_value='C:/Windows/System32/bash.exe'), \
                patch('orchestrator.core.validation.run_process', return_value=result) as run:
            run_validation(cfg['validation'], self.root, self.root, {})
            self.assertEqual(run.call_args.args[0], command)
            with redirect_stdout(io.StringIO()) as out:
                cmd_status(self.instance)
        self.assertIn('WSL', out.getvalue())
        for file in (log, self.root / 'tests-live.log'):
            self.assertIn('WSL', file.read_text(encoding='utf-8'))
