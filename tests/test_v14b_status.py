"""V14B: state of a project read without starting it (engine, step, tasks, questions)."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from orchestrator.core import multiproject as mp
from orchestrator.core.util import ProcessLock

NOW = 1_800_000_000.0
ALIVE, DEAD = 4242, 4343


def pid_alive(pid):
    return pid == ALIVE


def put(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding='utf-8')


class FakeInstance:
    """A project folder with the files the engine writes, nothing else."""

    def __init__(self, root, name='alpha'):
        self.path = Path(root) / name
        (self.path / 'state').mkdir(parents=True)
        put(self.path / 'project.json', {'project': {'id': name, 'name': name}})
        self._locks = []

    def hold(self, lock='instance.lock'):
        held = ProcessLock(self.path / lock)
        assert held.try_acquire()
        self._locks.append(held)
        return held

    def release(self):
        for held in self._locks:
            held.release()
        self._locks = []

    def heartbeat(self, jobs=(), age=0, **extra):
        put(self.path / 'state' / 'heartbeat.json', {'epoch': NOW - age, 'jobs': list(jobs), **extra})

    def service(self, **data):
        put(self.path / 'state' / 'service.json', data)

    def plan(self, tasks, states):
        put(self.path / 'state' / 'plan' / 'current.json', {'tasks': tasks})
        for tid, status in states.items():
            put(self.path / 'state' / 'tasks' / f'{tid}.json', {'status': status})

    def questions(self, *statuses):
        put(self.path / 'questions' / 'questions.json',
            {'next': len(statuses) + 1, 'items': [{'id': f'Q-{i:03d}', 'status': s} for i, s in enumerate(statuses, 1)]})


class StatusCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.p = FakeInstance(self.root)
        self.addCleanup(self.p.release)

    def status(self, path=None):
        return mp.project_status(path or self.p.path, clock=lambda: NOW, pid_alive=pid_alive)


class Engine(StatusCase):
    def test_never_started_is_stopped_and_nothing_is_created(self):
        before = sorted(str(p) for p in self.p.path.rglob('*'))
        s = self.status()
        self.assertEqual((s.engine, s.step_running, s.active, s.busy), ('stopped', False, False, False))
        self.assertEqual(before, sorted(str(p) for p in self.p.path.rglob('*')), 'read only: no file created')

    def test_engine_lock_held_running_with_and_without_step(self):
        self.p.hold()
        self.p.heartbeat(['T03'])
        s = self.status()
        self.assertEqual((s.engine, s.step_running, s.jobs), ('running', True, ('T03',)))
        self.p.heartbeat([])
        s = self.status()
        self.assertEqual((s.engine, s.step_running, s.active), ('running', False, True))

    def test_supervisor_lock_counts_as_running(self):
        self.p.hold('supervisor.lock')
        self.p.heartbeat([])
        self.assertEqual(self.status().engine, 'running')

    def test_running_without_recent_heartbeat_has_unknown_step(self):
        self.p.hold()
        self.assertIsNone(self.status().step_running)
        self.p.heartbeat(['T01'], age=mp.HEARTBEAT_FRESH_SECONDS + 1)
        s = self.status()
        self.assertIsNone(s.step_running)
        self.assertTrue(s.busy)
        put(self.p.path / 'state' / 'heartbeat.json', '{broken')
        self.assertIsNone(self.status().step_running)

    def test_paused_and_safe_mode(self):
        self.p.hold()
        self.p.heartbeat([])
        self.p.service(paused=True)
        self.assertEqual(self.status().engine, 'paused')
        self.p.service(safe_mode=True)
        self.assertEqual(self.status().engine, 'paused')
        self.p.service(status='PAUSED')
        s = self.status()
        self.assertEqual(s.engine, 'paused')
        self.assertTrue(s.active)

    def test_paused_flag_of_a_stopped_engine_is_still_stopped(self):
        self.p.service(paused=True, status='STOPPED')
        self.assertEqual(self.status().engine, 'stopped')

    def test_background_start_in_progress(self):
        put(self.p.path / 'state' / 'launcher.json', {'pid': ALIVE, 'epoch': NOW - 5})
        s = self.status()
        self.assertEqual(s.engine, 'starting')
        self.assertIsNone(s.step_running, 'a starting engine may take a step at any moment')
        put(self.p.path / 'state' / 'launcher.json', {'pid': DEAD, 'epoch': NOW - 5})
        self.assertEqual(self.status().engine, 'stopped')
        put(self.p.path / 'state' / 'launcher.json', {'pid': ALIVE, 'epoch': NOW - mp.STARTING_GRACE_SECONDS - 1})
        self.assertEqual(self.status().engine, 'stopped')

    def test_recent_heartbeat_without_lock_is_not_proof_of_stop(self):
        self.p.service(status='RUNNING', pid=ALIVE)
        self.p.heartbeat([], pid=ALIVE)
        self.assertEqual(self.status().engine, 'unknown')
        self.p.heartbeat([])  # no pid in the heartbeat: still not proven
        self.assertEqual(self.status().engine, 'unknown')

    def test_crashed_engine_with_dead_process_is_stopped(self):
        self.p.service(status='RUNNING', pid=DEAD)
        self.p.heartbeat(['T02'], pid=DEAD)
        s = self.status()
        self.assertEqual((s.engine, s.step_running), ('stopped', False))

    def test_recorded_engine_process_alive_is_unknown(self):
        self.p.service(status='RUNNING', pid=ALIVE)
        self.p.heartbeat([], age=10_000)
        self.assertEqual(self.status().engine, 'unknown')
        self.p.service(status='STOPPED', pid=ALIVE)  # clean stop written by the engine
        self.assertEqual(self.status().engine, 'stopped')

    def test_older_engine_marker(self):
        put(self.p.path / 'RUNNING.lock', {'pid': ALIVE})
        self.assertEqual(self.status().engine, 'unknown')

    def test_unreadable_service_file_is_unknown(self):
        put(self.p.path / 'state' / 'service.json', '{not json')
        s = self.status()
        self.assertEqual((s.engine, s.step_running), ('unknown', None))
        self.assertTrue(s.active)

    def test_worker_processes_registered_mean_a_step(self):
        put(self.p.path / 'state' / 'processes' / 'w1.json', {'pid': DEAD})
        s = self.status()
        self.assertIs(s.step_running, True)
        self.assertTrue(s.active)

    def test_engine_version_switch_in_progress(self):
        put(self.p.path / 'manager' / 'state.json', {'phase': 'DRAIN'})
        s = self.status()
        self.assertEqual((s.engine, s.step_running), ('unknown', True))

    def test_missing_folder_is_unknown(self):
        s = self.status(self.root / 'gone')
        self.assertEqual((s.engine, s.step_running, s.active), ('unknown', None, True))
        self.assertFalse((self.root / 'gone').exists())

    @unittest.skipIf(os.name == 'nt' or (hasattr(os, 'geteuid') and os.geteuid() == 0),
                     'permissions are not enforced here')
    def test_lock_that_cannot_be_opened_is_unknown(self):
        lock = self.p.path / 'instance.lock'
        lock.write_text('')
        lock.chmod(0o000)
        self.addCleanup(lock.chmod, 0o600)
        self.assertEqual(self.status().engine, 'unknown')


class DoubtIsNeverStopped(StatusCase):
    """Evidence that exists but cannot be read is 'unknown', never 'missing'."""

    def assert_unknown(self, s):
        self.assertEqual((s.engine, s.step_running, s.active, s.busy), ('unknown', None, True, True))
        self.assertTrue(s.problems, 'the operator can see why')

    def test_damaged_launcher_record_after_a_clean_stop(self):
        self.p.service(status='STOPPED', pid=DEAD)
        for content in ('{broken', '[]', ''):
            put(self.p.path / 'state' / 'launcher.json', content)
            self.assert_unknown(self.status())

    def test_damaged_older_marker_after_a_clean_stop(self):
        self.p.service(status='STOPPED', pid=DEAD)
        for content in ('{broken', '[]', ''):
            put(self.p.path / 'RUNNING.lock', content)
            self.assert_unknown(self.status())

    def test_evidence_file_that_cannot_be_opened(self):
        # Simulated, so that it also holds on Windows (sharing violation) and as root.
        real = Path.read_text
        for name in ('launcher.json', 'RUNNING.lock', 'service.json', 'heartbeat.json'):
            def denied(path, *args, **kw):
                if path.name == name:
                    raise PermissionError(13, 'denied')
                return real(path, *args, **kw)
            with self.subTest(name), mock.patch.object(Path, 'read_text', denied):
                self.assert_unknown(self.status())

    def test_lock_file_that_cannot_be_examined(self):
        real = Path.stat

        def denied(path, *args, **kw):
            if path.name == 'instance.lock':
                raise PermissionError(13, 'denied')
            return real(path, *args, **kw)
        with mock.patch.object(Path, 'stat', denied):
            self.assert_unknown(self.status())

    def test_process_registry_that_cannot_be_listed(self):
        registry = self.p.path / 'state' / 'processes'
        registry.mkdir()
        self.assertIs(self.status().step_running, False, 'an empty registry is proof')

        def deny(real):
            def call(path='.', *args, **kw):
                if Path(path) == registry:
                    raise PermissionError(13, 'denied')
                return real(path, *args, **kw)
            return call
        with mock.patch('os.listdir', deny(os.listdir)), mock.patch('os.scandir', deny(os.scandir)):
            s = self.status()
        self.assertEqual((s.engine, s.step_running, s.active), ('stopped', None, True))
        self.assertIn('could not be checked', s.detail)
        self.assertTrue(s.problems)

    def test_process_registry_that_is_not_a_folder(self):
        put(self.p.path / 'state' / 'processes', 'x')
        self.assertIsNone(self.status().step_running)

    def test_failing_process_probe_does_not_raise(self):
        def overflow(pid):
            raise OverflowError('PID too large')
        self.p.service(status='RUNNING', pid=10 ** 30)
        self.assert_unknown(mp.project_status(self.p.path, clock=lambda: NOW, pid_alive=overflow))

    def test_heartbeat_of_an_earlier_stop_does_not_prove_the_new_session_stopped(self):
        self.p.heartbeat([], pid=DEAD, status='STOPPED')
        self.p.service(status='IDLE', pid=ALIVE)
        self.assertEqual(self.status().engine, 'unknown')


class HeartbeatOfAnotherSession(StatusCase):
    """With the engine running, only its own heartbeat proves that no step is in progress."""

    def setUp(self):
        super().setUp()
        self.p.hold()

    def test_restart_soon_after_a_clean_stop(self):
        self.p.service(status='IDLE', pid=ALIVE)
        self.p.heartbeat([], age=5, pid=DEAD, status='STOPPED')
        s = self.status()
        self.assertEqual((s.engine, s.step_running), ('running', None))
        self.p.heartbeat([], age=5, status='STOPPED')  # heartbeat without pid
        self.assertIsNone(self.status().step_running)

    def test_heartbeat_of_another_process(self):
        self.p.service(status='IDLE', pid=ALIVE)
        self.p.heartbeat([], pid=DEAD, status='RUNNING')
        self.assertIsNone(self.status().step_running)
        # Same check with a probe that calls every process alive: the two PIDs differ.
        s = mp.project_status(self.p.path, clock=lambda: NOW, pid_alive=lambda pid: True)
        self.assertIsNone(s.step_running)

    def test_lock_taken_but_service_file_still_of_the_crashed_session(self):
        self.p.service(status='RUNNING', pid=DEAD)
        self.p.heartbeat([], pid=DEAD, status='RUNNING')
        self.assertIsNone(self.status().step_running)

    def test_own_heartbeat_is_proof(self):
        self.p.service(status='RUNNING', pid=ALIVE)
        self.p.heartbeat([], pid=ALIVE, status='RUNNING')
        self.assertIs(self.status().step_running, False)

    def test_engine_waiting_for_its_last_steps_before_a_stop(self):
        self.p.service(status='STOPPED', pid=ALIVE)
        self.p.heartbeat(['T05'], pid=ALIVE, status='STOPPED')
        s = self.status()
        self.assertEqual((s.engine, s.step_running, s.jobs), ('running', True, ('T05',)))


class Counts(StatusCase):
    def test_tasks_done_and_total_like_ork_status(self):
        self.p.plan([{'id': 'T01'}, {'id': 'T02'}, {'id': 'T03', 'status': 'approved'},
                     {'id': 'T04', 'status': 'proposed'}, 'odd'],
                    {'T01': 'DONE', 'T02': 'DEVELOPING', 'T04': 'DONE'})
        s = self.status()
        self.assertEqual((s.tasks_done, s.tasks_total), (1, 3))

    def test_no_plan_is_zero(self):
        s = self.status()
        self.assertEqual((s.tasks_done, s.tasks_total, s.questions), (0, 0, 0))

    def test_open_questions(self):
        self.p.questions('open', 'answered', 'open', 'withdrawn')
        self.assertEqual(self.status().questions, 2)

    def test_damaged_files_give_none_not_zero(self):
        put(self.p.path / 'state' / 'plan' / 'current.json', '{')
        put(self.p.path / 'questions' / 'questions.json', {'items': 'x'})
        s = self.status()
        self.assertEqual((s.tasks_done, s.tasks_total, s.questions), (None, None, None))
        self.assertEqual(len(s.problems), 2)

    def test_names_from_service_then_project_then_folder(self):
        self.assertEqual(self.status().name, 'alpha')
        self.p.service(project_name='Shop')
        self.assertEqual(self.status().name, 'Shop')
        bare = self.root / 'bare'
        bare.mkdir()
        self.assertEqual(self.status(bare).name, 'bare')

    def test_older_state_files_without_new_keys(self):
        # A 3.x instance: heartbeat with utc only, service without pid, tasks without status.
        self.p.service(status='STOPPED')
        put(self.p.path / 'state' / 'heartbeat.json', {'utc': '2020-01-01T00:00:00Z'})
        self.p.plan([{'id': 'A'}], {})
        s = self.status()
        self.assertEqual((s.engine, s.step_running, s.tasks_done, s.tasks_total), ('stopped', False, 0, 1))


if __name__ == '__main__':
    unittest.main()
