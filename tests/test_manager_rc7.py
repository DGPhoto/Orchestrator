"""RC7 parent state-machine regressions; no AI and no live remote provider."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from supervisor_runtime.local import read, write
from supervisor_runtime.manager import Manager
from supervisor_runtime.releases import ReleaseChannel, version_key


class Child:
    serial = 100

    def __init__(self):
        Child.serial += 1
        self.pid = Child.serial
        self.rc = None

    def poll(self):
        return self.rc


class Channel:
    def __init__(self, directory):
        self.engines = directory / 'engines'
        self.latest = None
        self.polls = 0
        self.offline = False

    def poll(self):
        self.polls += 1
        if self.offline:
            raise OSError('network unavailable')
        return self.latest

    def stage(self, record):
        dest = self.engines / record['tag'].split('/')[1]
        (dest / 'orchestrator').mkdir(parents=True, exist_ok=True)
        (dest / 'orchestrator' / '__init__.py').touch()
        return {**record, 'path': str(dest)}


class TestManager(Manager):
    def engine_locked(self):
        return bool(self.proc and self.proc.poll() is None) or getattr(self, 'adopted_lock', False)


class ManagerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.instance = self.root / 'instance'
        self.instance.mkdir()
        self.channel = Channel(self.root)
        self.now = 20000
        self.children = []
        self.commands = []
        self.service_path = self.instance / 'state' / 'service.json'
        self.plan = {'rev': 1, 'sha': 'plan-hash'}
        write(self.service_path, {'plan': self.plan})
        self.manager = self.new_manager()
        self.manager.start_session(True)
        self.release(7)

    def new_manager(self):
        return TestManager(self.instance, self.channel, sys.executable,
                           clock=lambda: self.now, spawn=self.spawn, sleeper=self.sleep, async_poll=False)

    def spawn(self, args, **kwargs):
        self.assertFalse(any(c.poll() is None for c in self.children), 'overlapping children')
        child = Child()
        self.children.append(child)
        self.commands.append((args, kwargs))
        return child

    def sleep(self, seconds):
        self.now += seconds
        if self.manager.proc and self.manager.s['phase'] in ('DRAIN', 'ABORT'):
            self.manager.proc.rc = 0

    def release(self, rc):
        self.channel.latest = {'tag': f'engine/3.0.0-rc{rc}', 'sha': f'{rc:040x}'}

    def heartbeat(self, jobs=None, child=None):
        child = child or self.manager.proc
        write(self.instance / 'state' / 'heartbeat.json',
              {'epoch': self.now, 'managed_nonce': self.manager.s['nonce'],
               'pid': child.pid, 'jobs': jobs or []})

    def ready(self):
        m = self.manager
        self.heartbeat()
        write(m.directory / 'ready.json', {'epoch': self.now, 'nonce': m.s['nonce'],
              'pid': m.proc.pid, 'ready': True, 'state_schema': 1, 'plan': self.plan,
              'version': m.s['launch']['tag'].split('/')[1]})

    def boot(self):
        m = self.manager
        m.step()
        self.assertEqual(m.s['phase'], 'PROBATION')
        self.ready()
        m.step()
        self.assertEqual(m.s['phase'], 'ACTIVE')

    def due(self):
        self.now = self.manager.s['next_poll']
        if self.manager.proc:
            self.heartbeat()

    def stop(self):
        write(self.service_path, {'plan': self.plan, 'stop_requested': True,
                                 'managed_stop_nonce': self.manager.s['nonce']})

    def test_slow_release_fetch_does_not_block_health(self):
        import threading
        self.boot()
        m = self.manager
        self.release(8)
        m.async_poll = True
        started = threading.Event()
        finish = threading.Event()
        original = self.channel.poll
        def delayed():
            started.set()
            finish.wait(5)
            return original()
        self.channel.poll = delayed
        self.due()
        try:
            m.step()
            self.assertTrue(started.wait(2))
            self.now += 30
            self.heartbeat()
            m.step()
            self.assertEqual(m.s['engine_health'], 'HEALTHY')
            self.assertEqual(m.s['phase'], 'ACTIVE')
        finally:
            finish.set()
            m.poll_worker.join(6)
        m.step()
        self.assertEqual(m.s['phase'], 'DRAIN')

    def test_hourly_poll_and_network_loss(self):
        self.boot()
        m = self.manager
        self.assertEqual(self.channel.polls, 1)
        self.assertEqual(m.s['next_poll'] - m.s['last_poll'], 3600)
        self.now += 3599
        self.heartbeat()
        m.step()
        self.assertEqual(self.channel.polls, 1)
        self.channel.offline = True
        self.due()
        m.step()
        self.assertEqual(self.channel.polls, 2)
        self.assertEqual(m.s['phase'], 'ACTIVE')
        self.assertEqual(len(self.children), 1)
        self.assertTrue(m.s['network_error'])

    def test_drain_waits_for_develop_validate_or_quota(self):
        # The engine owns job admission; the parent must not replace a live child.
        self.boot()
        m = self.manager
        self.release(8)
        self.due()
        self.heartbeat(['T03:develop', 'T04:publish'])
        m.step()
        self.assertEqual(m.s['phase'], 'DRAIN')
        m.step()
        self.assertEqual(len(self.children), 1)
        self.assertEqual(m.s['active']['tag'], 'engine/3.0.0-rc7')
        m.proc.rc = 0
        m.step()
        self.assertEqual(m.s['phase'], 'PROBATION')
        self.assertEqual(m.s['active']['tag'], 'engine/3.0.0-rc7')
        self.ready()
        m.step()
        self.assertEqual(m.s['active']['tag'], 'engine/3.0.0-rc8')
        self.assertEqual(len(self.children), 2)
        self.assertEqual(m.s['last_engine']['tag'], 'engine/3.0.0-rc7')

    def test_quota_wait_does_not_prevent_update(self):
        self.boot()
        write(self.service_path, {'plan': self.plan, 'status': 'WAITING_QUOTA'})
        self.release(8)
        self.due()
        self.manager.step()
        self.assertEqual(self.manager.s['phase'], 'DRAIN')

    def test_failed_probation_rolls_back_once(self):
        self.boot()
        m = self.manager
        self.release(8)
        self.due()
        m.step()
        m.proc.rc = 0
        m.step()
        m.proc.rc = 2
        m.step()
        self.assertEqual(m.s['phase'], 'ABORT')
        m.step()
        self.assertEqual(m.s['launch']['tag'], 'engine/3.0.0-rc7')
        self.ready()
        m.step()
        self.assertEqual(m.s['active']['tag'], 'engine/3.0.0-rc7')
        self.assertEqual(m.s['failed_tag'], 'engine/3.0.0-rc8')
        self.due()
        m.step()
        self.assertEqual(len(self.children), 3)
        self.assertEqual(m.s['phase'], 'ACTIVE')

    def test_stop_before_and_during_update(self):
        self.boot()
        m = self.manager
        self.release(8)
        self.due()
        self.stop()
        m.step()
        self.assertEqual(m.s['desired'], 'STOPPED')
        self.assertEqual(m.s['phase'], 'DRAIN')
        m.proc.rc = 0
        m.step()
        m.step()
        self.assertEqual(m.s['phase'], 'IDLE')
        self.assertEqual(len(self.children), 1)
        # Explicit operator restart is allowed, but a fresh STOP still wins.
        m.start_session(True)
        m.step()
        self.assertEqual(m.s['phase'], 'PROBATION')
        self.stop()
        m.step()
        self.assertEqual(m.s['phase'], 'ABORT')
        m.proc.rc = 0
        m.step()
        self.assertEqual(m.s['desired'], 'STOPPED')
        self.assertEqual(m.s['phase'], 'IDLE')
        self.assertEqual(len(self.children), 2)

    def test_recover_parent_journal_drain_and_probation(self):
        self.boot()
        m = self.manager
        self.release(8)
        self.due()
        m.step()
        self.assertEqual(m.s['phase'], 'DRAIN')
        # Parent vanished after durable drain request; old engine finished.
        m.proc.rc = 0
        self.manager = self.new_manager()
        m = self.manager
        m.step(poll=False)
        self.assertEqual(m.s['phase'], 'PROBATION')
        self.ready()
        child = m.proc
        # Parent vanished before activation; live child is adopted by lock+nonce.
        self.manager = self.new_manager()
        m = self.manager
        m.adopted_lock = True
        with patch('supervisor_runtime.manager.pid_exists', return_value=True):
            m.step(poll=False)
        self.assertEqual(m.s['phase'], 'ACTIVE')
        self.assertEqual(m.s['active']['tag'], 'engine/3.0.0-rc8')
        self.assertEqual(len(self.children), 2)
        child.rc = 0

    def test_recover_parent_journal_abort(self):
        self.boot()
        m = self.manager
        self.release(8)
        self.due()
        m.step()
        m.proc.rc = 0
        m.step()
        m.proc.rc = 2
        m.step()
        self.assertEqual(m.s['phase'], 'ABORT')
        self.manager = self.new_manager()
        self.manager.step(poll=False)
        self.assertEqual(self.manager.s['launch']['tag'], 'engine/3.0.0-rc7')
        self.assertEqual(len(self.children), 3)

    def test_six_short_crashes_park_and_keep_polling(self):
        self.boot()
        m = self.manager
        for n in range(1, 7):
            m.proc.rc = 1
            m.step(poll=False)
            self.assertEqual(m.s['crashes'], n)
            if n < 6:
                self.now = m.s['retry_at']
                m.step(poll=False)
                self.ready()
                m.step(poll=False)
        self.assertEqual(m.s['desired'], 'MAINTENANCE')
        self.assertEqual(m.s['phase'], 'IDLE')
        self.release(8)
        self.due()
        m.step()
        self.assertEqual(m.s['available']['tag'], 'engine/3.0.0-rc8')
        self.assertEqual(len(self.children), 6)

    def test_console_close_resumes_on_next_manual_start(self):
        self.boot()
        m = self.manager
        m.close()
        self.assertEqual(m.s['desired'], 'MAINTENANCE')
        self.assertTrue(m.s['manual_close'])
        self.manager = self.new_manager()
        self.manager.start_session()
        self.assertEqual(self.manager.s['desired'], 'RUN')
        self.manager.step()
        self.assertEqual(self.manager.s['phase'], 'PROBATION')

    def test_pending_workers_prevent_replacement(self):
        self.boot()
        m = self.manager
        self.release(8)
        self.due()
        m.step()
        m.proc.rc = 0
        write(self.instance / 'state' / 'processes' / 'residual.json', {'pid': 123})
        m.step()
        self.assertEqual(m.s['desired'], 'MAINTENANCE')
        self.assertEqual(len(self.children), 1)


class GitChannelTests(unittest.TestCase):
    def test_real_local_git_tag_and_versioned_archive(self):
        self.assertLess(version_key('engine/3.0.0-rc9'), version_key('engine/3.0.0-rc10'))
        self.assertLess(version_key('engine/3.0.0-rc99'), version_key('engine/3.0.0'))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / 'source'
            source.mkdir()
            def git(*args):
                subprocess.run(['git', '-c', 'user.name=Test', '-c', 'user.email=t@example.invalid', *args],
                               cwd=source, check=True, capture_output=True)
            git('init', '-q')
            package = source / 'orchestrator'
            package.mkdir()
            (package / '__init__.py').write_text('', encoding='utf-8')
            entry = package / '__main__.py'
            entry.write_text("print('3.0.0-rc7')\n", encoding='utf-8')
            git('add', '.')
            git('commit', '-qm', 'rc7')
            git('tag', 'engine/3.0.0-rc7')
            channel = ReleaseChannel(root / 'runtime', str(source), sys.executable)
            first = channel.stage(channel.poll())
            entry.write_text("print('3.0.0-rc10')\n", encoding='utf-8')
            git('add', '.')
            git('commit', '-qm', 'rc10')
            git('tag', 'engine/3.0.0-rc10')
            git('tag', 'other/99.0.0')
            second = channel.stage(channel.poll())
            self.assertEqual(second['tag'], 'engine/3.0.0-rc10')
            self.assertNotEqual(first['path'], second['path'])
            self.assertIn('rc7', (Path(first['path']) / 'orchestrator' / '__main__.py').read_text(encoding='utf-8'))
