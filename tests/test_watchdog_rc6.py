"""Watchdog may recover a verified crash; it may never bypass STOP or locks."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from orchestrator.core.recovery import recovery_denial
from orchestrator.core.util import ProcessLock, write_json
from orchestrator.watchdog import inspect
from orchestrator.supervisor import supervise
from helpers import Env


class WatchdogTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.instance = Path(tmp.name)
        self.svc = {'plan': {'rev': 1}, 'pid': 999999, 'status': 'RUNNING'}
        self.save()
        write_json(self.instance / 'state' / 'plan' / 'current.json', {'tasks': []})
        write_json(self.instance / 'state' / 'heartbeat.json', {'epoch': 100, 'jobs': []})

    def save(self):
        write_json(self.instance / 'state' / 'service.json', self.svc)

    def test_verified_crash_and_live_pid(self):
        with patch('orchestrator.watchdog.pid_alive', return_value=False):
            self.assertEqual(inspect(self.instance, now=500)['state'], 'RECOVERABLE')
            self.assertEqual(inspect(self.instance, now=150)['state'], 'TRANSITION')
        with patch('orchestrator.watchdog.pid_alive', return_value=True):
            self.assertEqual(inspect(self.instance, now=500)['state'], 'UNCERTAIN')

    def test_stop_safe_pause_and_pending_request(self):
        for key in ('stop_requested', 'stopped_by_operator', 'safe_mode', 'paused'):
            self.svc[key] = True
            self.save()
            self.assertEqual(inspect(self.instance, now=500)['state'], 'HELD')
            del self.svc[key]
        self.save()
        write_json(self.instance / 'control' / 'inbox' / 'pending.json', {'cmd': 'stop'})
        self.assertIn('pending', recovery_denial(self.instance))

    def test_held_os_lock_never_starts_another(self):
        lock = ProcessLock(self.instance / 'instance.lock')
        self.assertTrue(lock.try_acquire())
        self.addCleanup(lock.release)
        self.assertEqual(inspect(self.instance, now=500)['state'], 'STALE_ACTIVE')
        with patch('orchestrator.supervisor.subprocess.call') as call:
            self.assertEqual(supervise(self.instance, automatic=True), 3)
            call.assert_not_called()

    def test_automatic_supervisor_does_not_restart_stop(self):
        self.svc['stop_requested'] = True
        self.save()
        with patch('orchestrator.supervisor.subprocess.call') as call:
            self.assertEqual(supervise(self.instance, automatic=True), 0)
            call.assert_not_called()

    def test_crash_budget_persists_hold(self):
        with patch('orchestrator.supervisor.subprocess.call', return_value=1) as call, \
             patch('orchestrator.supervisor.time.sleep'), patch('orchestrator.supervisor.time.monotonic', return_value=100):
            self.assertEqual(supervise(self.instance, automatic=True), 1)
            self.assertEqual(call.call_count, 6)
        self.assertIn('hold', recovery_denial(self.instance))
        self.assertEqual(inspect(self.instance, now=500)['state'], 'HELD')


class LockedStartupTests(Env):
    def test_auto_start_refuses_voluntary_stop(self):
        from orchestrator.core.service import Service, StartupRefused
        svc = self.service()
        svc.request_stop('op')
        svc.release()
        new = Service(self.instance, clock=self.clock, inline=True, echo=False)
        with self.assertRaises(StartupRefused):
            new.start(recover_only=True)
        self.assertTrue(new.store.service()['stop_requested'])
        self.assertIsNone(new._plock.fd)
