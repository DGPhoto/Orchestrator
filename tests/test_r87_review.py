import os
import site
import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import helpers
from helpers import Env, probe_bash, write_json
from orchestrator.adapters import base
from orchestrator.adapters.claude_code import ClaudeCodeAdapter
from orchestrator.core.config import ConfigError, load_config
from orchestrator.core.eventlog import read_events
from orchestrator.core.service import Job
from orchestrator.core.state import new_task_state
from orchestrator.core.validation import bash_warning


class Isolation(unittest.TestCase):
    def test_probe_uses_resolved_path(self):
        for platform in ('linux', 'win32'):
            exe = str(helpers.ROOT / 'Git Bash' / 'bin' / 'bash.exe')
            with self.subTest(platform=platform), patch.object(sys, 'platform', platform), \
                    patch('shutil.which', return_value=exe), \
                    patch('subprocess.run', return_value=SimpleNamespace(returncode=1)) as run:
                self.assertFalse(probe_bash())
                self.assertEqual(run.call_args.args[0][0], exe)
                self.assertIn(exe, probe_bash.reason)
        with patch('shutil.which', return_value=None), patch('subprocess.run') as run:
            self.assertFalse(probe_bash())
            run.assert_not_called()

    def test_warning_uses_engine(self):
        with patch.object(sys, 'platform', 'win32'), \
                patch('orchestrator.core.validation.resolve_command',
                      return_value=['C:/Windows/System32/bash.exe']) as resolve:
            self.assertIn('WSL', bash_warning(['bash']))
            resolve.assert_called_once_with(['bash'])

    def test_python_paths_under_home(self):
        for root in (sys.prefix, site.getusersitepackages()):
            if root:
                with patch.object(helpers, 'REAL_HOME', Path(root)):
                    helpers.provider_guard('open', (os.path.join(root, 'module.py'),))

    def test_default_usage_without_quota(self):
        adapter = ClaudeCodeAdapter('agent', {'command': ['fake']}, {})
        with patch.object(base, 'read_limits', helpers._read_limits), \
                patch('orchestrator.adapters.provider_limits._claude', return_value={}) as usage:
            adapter.limits(1700000000)
            self.assertEqual(usage.call_args.args[0], ['claude', '-p', '/usage', '--output-format', 'json'])


class Review(Env):
    def events(self, name):
        return [e for e in read_events(self.instance / 'logs') if e['event'] == name]

    def test_reload_deadline_survives_edits(self):
        cfg = self.project()
        cfg['monitoring']['config_reload_warn_seconds'] = 10
        path = self.instance / 'project.json'
        write_json(path, cfg)
        svc = self.service()
        svc.jobs['T1'] = Job('T1', 'develop', {}, {}, 0, threading.Event())
        start = self.clock.now()
        for workers, elapsed in enumerate((0, 9, 10, 11), 2):
            self.clock.advance(start + elapsed - self.clock.now())
            cfg['workers']['development'] = workers
            write_json(path, cfg)
            self.assertFalse(svc._reload_config())
            pending = svc.svc['config_reload_pending']
            self.assertEqual(pending['since'], start)
            self.assertEqual(pending['warned'], elapsed >= 10)
            self.assertEqual('AVVISO' in pending['message'], elapsed >= 10)
        self.assertEqual(len(self.events('config_reload_warning')), 1)

    def test_deferred_reason_and_application(self):
        svc = self.service()
        svc.tick()
        self.assertTrue(self.control(svc, 'task-redevelop', task='T1', reason='prima')['deferred'])
        pending = svc.store.task('T1')['redevelop_pending']
        second = self.control(svc, 'task-redevelop', task='T1', reason='seconda')
        self.assertFalse(second['ok'])
        self.assertIn('prima', second['error'])
        self.assertEqual(svc.store.task('T1')['redevelop_pending'], pending)
        svc.reap()
        self.assertEqual(svc.store.task('T1')['last_redevelop'], pending)
        self.assertEqual(len(self.events('redevelop_applied')), 1)
        svc.process_control()
        self.assertEqual(len(self.events('redevelop_applied')), 1)

    def test_dispatch_logs_refusal_once(self):
        svc = self.service()
        state = new_task_state('T1')
        state['redevelop_pending'] = dict(reason='prima', by='op', at='2026-01-15T00:00:00Z')
        svc.store.save_task(state)
        svc._process_holds['T1'] = []
        svc.dispatch()
        svc.dispatch()
        self.assertEqual(len(self.events('redevelop_skipped')), 1)
        self.assertEqual(svc.store.task('T1')['redevelop_pending'], state['redevelop_pending'])
        svc._process_holds.clear()
        with patch.object(svc, '_run_job'):
            svc.dispatch()
        self.assertEqual(len(self.events('redevelop_applied')), 1)

    def test_rc7_and_valid_boundaries(self):
        cfg = self.project()
        for agent in cfg['agents'].values():
            del agent['quota']
        path = self.instance / 'project.json'
        write_json(path, cfg)
        self.assertTrue(load_config(self.instance).agents['alpha']['quota']['backoff_seconds'])
        for minimum in (0, 0.5, 100):
            cfg['agents']['alpha']['quota'] = dict(min_remaining_percent=minimum, alarm_after_hours=None)
            write_json(path, cfg)
            self.assertEqual(load_config(self.instance).agents['alpha']['quota']['min_remaining_percent'], minimum)

    def test_invalid_start_and_reload(self):
        svc = self.service()
        original = svc.config
        cases = dict(min_remaining_percent=[-1, 101, True, '10', None],
                     usage_command=[[], [1], [''], 'cmd', ['cmd', False]],
                     usage_timeout_seconds=[False, 0, -1], sessions_dir=[[], None],
                     alarm_after_hours=[-1, '1'], backoff_seconds=[[], [0], [True], '1'],
                     config_reload_warn_seconds=[0, -1, True, '10', None],
                     quota=[None, []], monitoring=[None])
        for key, values in cases.items():
            for value in values:
                with self.subTest(key=key, value=value):
                    cfg = self.project()
                    agent = cfg['agents']['alpha']
                    if key == 'monitoring':
                        cfg[key] = value
                    elif key == 'config_reload_warn_seconds':
                        cfg['monitoring'][key] = value
                    elif key == 'quota':
                        agent[key] = value
                    else:
                        agent['quota'][key] = value
                    write_json(self.instance / 'project.json', cfg)
                    with self.assertRaisesRegex(ConfigError, key):
                        load_config(self.instance)
                    count = len(self.events('config_reload_rejected'))
                    svc._reload_config()
                    self.assertIs(svc.config, original)
                    self.assertEqual(len(self.events('config_reload_rejected')), count + 1)
