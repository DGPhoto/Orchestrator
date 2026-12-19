import datetime as dt
from contextlib import redirect_stdout
from io import StringIO
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from helpers import Env, write_json
from orchestrator.cli import cmd_status
from orchestrator.adapters.base import AgentResult, OK, QUOTA
from orchestrator.adapters.codex import CodexAdapter
from orchestrator.adapters.claude_code import ClaudeCodeAdapter
from orchestrator.adapters.provider_limits import blocking_reset, describe
from orchestrator.core.services import Services, WAITING_QUOTA
from orchestrator.core.state import Store, new_task_state
from orchestrator.core.util import iso

NOW = dt.datetime(2026, 12, 12, 15, 31, tzinfo=dt.timezone.utc).timestamp()


class ProviderLimits(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.clock = Mock()
        self.clock.now.return_value = NOW
        self.store = Store(self.root)
        self.services = Services(self.store, self.clock, Mock())
        self.cfg = {'quota': {'sessions_dir': str(self.root), 'min_remaining_percent': 10},
                    'command': [sys.executable, '-c', 'print("STATUS: DONE")']}
        self.codex = CodexAdapter('dev', self.cfg, {}, self.clock)

    def session(self, used, weekly=20):
        path = self.root / 'year/month/day/session.jsonl'
        path.parent.mkdir(parents=True, exist_ok=True)
        limits = {'primary': dict(used_percent=used, resets_at=NOW + 120),
                  'secondary': dict(used_percent=weekly, resets_at=NOW + 86400)}
        with path.open('a', encoding='utf8') as f:
            f.write(json.dumps({'payload': {'rate_limits': limits}}) + '\n')

    def test_gate_before_process_and_persisted_retry(self):
        self.session(2)
        self.session(91)
        with patch('orchestrator.adapters.base.run_process') as launch:
            result = self.codex.run('code', '', self.root, self.root / 'job')
            launch.assert_not_called()
        self.assertEqual(result.kind, QUOTA)
        self.services.temporary('dev', WAITING_QUOTA, result.detail, result.reset_at, [900])
        restored = Services(self.store, self.clock, Mock())
        restored.repair_waits({})
        self.assertIn('sessione 91%', restored.status('dev'))
        self.assertIn('settimana 20%', restored.status('dev'))
        self.assertEqual(restored.get('dev')['until'], NOW + 120)
        self.clock.now.return_value = NOW + 179
        self.assertFalse(restored.usable('dev'))
        self.clock.now.return_value += 1
        self.assertTrue(restored.usable('dev'))

    def test_threshold_boundary_review_and_invalid_input(self):
        self.assertEqual(self.codex.limits(NOW), {})
        self.session('99', True)
        self.assertEqual(self.codex.limits(NOW), {})
        self.session(90)
        self.assertIsNone(blocking_reset(self.codex.limits(NOW), 10))
        self.assertEqual(self.codex.limits(NOW + 86400), {})
        self.session(99)
        with patch.object(self.codex, 'limits', side_effect=AssertionError):
            with patch('orchestrator.adapters.base.run_process', side_effect=InterruptedError):
                with self.assertRaises(InterruptedError):
                    self.codex.run('review', '', self.root, self.root / 'job')

    def failure(self):
        proc = SimpleNamespace(returncode=1, stderr='usage limit, try again at 3:00 PM (UTC)', stdout='')
        return self.codex.finish('code', proc, {}, AgentResult(OK), NOW)

    def test_exact_wait_wins_over_concurrent_backoff_in_either_order(self):
        self.session(100)
        exact = self.failure().reset_at
        for sid, calls in [('first', [exact, None]), ('last', [None, exact])]:
            for reset in calls:
                self.services.temporary(sid, WAITING_QUOTA, 'usage limit', reset, [900])
            self.assertEqual(self.services.get(sid)['next_attempt'], NOW + 180)
            self.assertIn('sessione 100%', self.services.status(sid))

    def test_exact_weekly_overrides_rounded(self):
        self.session(100, 100)
        result = self.failure()
        self.services.temporary('dev', WAITING_QUOTA, result.detail, result.reset_at, [900])
        self.assertEqual(self.services.get('dev')['next_attempt'], NOW + 86460)

    @patch('orchestrator.adapters.quota_reset.ZoneInfo', return_value=dt.timezone.utc)
    def test_rc83_c01_live_and_rc85_restart(self, zone):
        result = self.failure()
        self.assertIsNone(result.reset_at)
        self.services.temporary('dev', WAITING_QUOTA, result.detail, result.reset_at, [600])
        state = self.services.get('dev')
        self.assertEqual(state['next_attempt'], NOW + 600)
        state.update(reset_parser=5, until=NOW + 84540, next_attempt=NOW + 84570)
        self.services.repair_waits({'dev': [600]})
        self.assertIsNone(state['until'])
        self.assertEqual(state['next_attempt'], NOW + 600)

    @patch('orchestrator.adapters.quota_reset.ZoneInfo', return_value=dt.timezone.utc)
    def test_claude_custom_command(self, zone):
        output = json.dumps({'result': 'Current session\n30% used · resets 4pm (UTC)\n'
                                       'Current week (all models)\n100% used · resets Dec 13, 9pm (UTC)'})
        cmd = [sys.executable, '-c', f'print({output!r})']
        adapter = ClaudeCodeAdapter('other', {'quota': {'usage_command': cmd}}, {}, self.clock)
        windows = adapter.limits(NOW)
        self.assertIn('sessione 30% usata, reset 2026-12-12T16:00:00Z', describe(windows))
        self.assertEqual(blocking_reset(windows), NOW + 106140)
        self.services.temporary('other', WAITING_QUOTA, '', blocking_reset(windows), [900])
        self.assertEqual(self.services.get('other')['next_attempt'], NOW + 106200)

    @patch('orchestrator.core.procs.shutil.which', return_value='claude')
    @patch('orchestrator.adapters.provider_limits.tracked_popen')
    @patch('orchestrator.adapters.provider_limits.kill_tree')
    def test_claude_fallback(self, kill, launch, which):
        adapter = ClaudeCodeAdapter('other', {}, {}, self.clock)
        proc = launch.return_value.__enter__.return_value
        proc.returncode = 0
        proc.communicate.return_value = (b'not JSON', None)
        self.assertEqual(adapter.limits(NOW), {})
        self.assertEqual(launch.call_args.args[0], ['claude', '-p', '/usage', '--output-format', 'json'])
        with patch('orchestrator.adapters.quota_reset.ZoneInfo', return_value=dt.timezone.utc):
            proc.communicate.return_value = (json.dumps({'result': 'Session: 100% used · resets 3:30pm (UTC)'}), None)
            self.assertEqual(adapter.limits(NOW), {})
        proc.communicate.side_effect = subprocess.TimeoutExpired('claude', 15)
        self.assertEqual(adapter.limits(NOW), {})
        proc.communicate.assert_called_with(timeout=15)
        kill.assert_called_once_with(proc)
        proc.wait.assert_called_once()

    @patch('orchestrator.core.procs.os', name='nt')
    @patch('orchestrator.core.procs.shutil.which', return_value='C:/Program Files/claude.cmd')
    @patch('orchestrator.adapters.provider_limits.tracked_popen')
    def test_windows_usage_shim(self, launch, which, platform):
        platform.name = 'nt'
        adapter = ClaudeCodeAdapter('other', {'quota': {'usage_timeout_seconds': 42}}, {}, self.clock)
        proc = launch.return_value.__enter__.return_value
        proc.returncode = 0
        proc.communicate.return_value = (b'{}', None)
        adapter.limits(NOW)
        which.assert_called_once_with('claude')
        self.assertEqual(launch.call_args.args[0], ['cmd.exe', '/d', '/c',
                         '"C:/Program Files/claude.cmd" -p /usage --output-format json'])
        proc.communicate.assert_called_once_with(timeout=42)


class WaitingStatus(Env):
    def test_status_and_resume(self):
        config = self.project()
        agent = config['agents']['alpha']
        agent['adapter'] = 'codex'
        agent['quota'].update(sessions_dir=str(self.root), min_remaining_percent=10)
        write_json(self.instance / 'project.json', config)
        now = self.clock.now()
        limits = {'primary': dict(used_percent=94, resets_at=now + 180),
                  'secondary': dict(used_percent=21, resets_at=now + 86400)}
        (self.root / 'session.jsonl').write_text(json.dumps({'rate_limits': limits}), encoding='utf8')
        svc = self.service()
        self.run_ticks(svc, 3)
        self.assertEqual(self.prompts('code'), [])
        output = StringIO()
        with redirect_stdout(output):
            cmd_status(self.instance)
        self.assertIn('sessione 94%', output.getvalue())
        self.assertIn('settimana 21%', output.getvalue())
        self.assertIn(iso(now + 240), output.getvalue())
        self.clock.advance(240)
        self.run_ticks(svc, 2)
        self.assertEqual(len(self.prompts('code')), 1)

    def test_available_agents_live_status(self):
        config = self.project()
        codex, claude = config['agents'].values()
        codex.update(adapter='codex')
        codex['quota']['sessions_dir'] = str(self.root)
        claude.update(adapter='claude-code')
        usage = json.dumps({'result': 'Session: 41% used · resets 4pm (UTC)\n'
                                      'Week: 63% used · resets Dec 13, 9pm (UTC)'})
        claude['quota']['usage_command'] = [sys.executable, '-c', f'print({usage!r})']
        write_json(self.instance / 'project.json', config)
        (self.root / 'session.jsonl').write_text(json.dumps({'rate_limits': {
            'primary': dict(used_percent=18, resets_at=NOW + 60),
            'secondary': dict(used_percent=32, resets_at=NOW + 86400)}}), encoding='utf8')
        output = StringIO()
        with patch('orchestrator.cli.time.time', return_value=NOW), redirect_stdout(output), \
                patch('orchestrator.adapters.quota_reset.ZoneInfo', return_value=dt.timezone.utc):
            self.assertEqual(cmd_status(self.instance), 0)
        self.assertIn('Limiti alpha: sessione 18%', output.getvalue())
        self.assertIn('settimana 32%', output.getvalue())
        self.assertIn('Limiti beta: sessione 41%', output.getvalue())
        self.assertIn('settimana 63%', output.getvalue())

    def test_weekly_gate_before_launch_and_one_probe_per_dispatch(self):
        config = self.project()
        agent = config['agents']['alpha']
        agent.update(adapter='claude-code')
        agent['quota']['min_remaining_percent'] = 10
        write_json(self.instance / 'project.json', config)
        svc = self.service()
        reset = self.clock.now() + 3600
        windows = {'settimana': dict(used_percent=91, resets_at=reset)}
        with patch.object(svc.adapter('alpha'), 'limits', side_effect=[windows, {}]) as probe:
            with patch.object(svc, 'launch', wraps=svc.launch) as launch:
                svc.tick()
                launch.assert_not_called()
                self.assertFalse(self.tstate(svc, 'T1').get('started'))
                self.assertEqual(self.tstate(svc, 'T1')['development_wait']['next_attempt'], reset + 60)
                self.assertTrue(svc.services.usable('alpha'))
                self.clock.advance(3659)
                svc.tick()
                launch.assert_not_called()
                self.clock.advance(1)
                svc.tick()
                launch.assert_called_once()
            self.assertEqual(probe.call_count, 2)
            self.assertEqual(len(self.prompts('code')), 1)

    def test_weekly_gate_allows_other_task_protocol_recovery(self):
        config = self.project()
        config['agents']['alpha']['quota']['min_remaining_percent'] = 10
        write_json(self.instance / 'project.json', config)
        plan = self.plan()
        plan['tasks'].append(self.task('T2', ['other/*']))
        write_json(self.instance / 'plan.json', plan)
        svc = self.service()
        recovery = new_task_state('T2')
        recovery.update(protocol_recovery={'mode': 'code'})
        svc.store.save_task(recovery)
        windows = {'settimana': dict(used_percent=91, resets_at=self.clock.now() + 86400)}
        with patch.object(svc.adapter('alpha'), 'limits', return_value=windows) as probe, \
                patch.object(svc, 'launch') as launch:
            svc.tick()
            self.assertIn('development_wait', self.tstate(svc, 'T1'))
            self.assertTrue(svc.services.usable('alpha'))
            launch.assert_called_once()
            self.assertEqual(launch.call_args.args[0]['id'], 'T2')
            probe.assert_called_once()
