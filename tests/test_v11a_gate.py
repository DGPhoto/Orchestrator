"""V11A: an update waits until no active project has a step in progress."""
import os
import tempfile
import unittest
from pathlib import Path

from supervisor_runtime.local import Lock, write
from supervisor_runtime.projects import ActivityGate, InstanceActivity, ProjectActivity

NOW = 1_800_000_000


class FakeProject:
    """Stand-in for a future project registry entry (V14)."""

    def __init__(self, name, busy=False):
        self.name = name
        self.busy = busy

    def __call__(self):
        return ProjectActivity(self.name, self.busy)


class GateWithTwoProjects(unittest.TestCase):
    def test_idle_only_when_every_project_is_idle(self):
        a, b = FakeProject('alpha'), FakeProject('beta')
        gate = ActivityGate()
        gate.add_source(a)
        gate.add_source(b)
        self.assertTrue(gate.report().idle)
        b.busy = True
        report = gate.report()
        self.assertFalse(report.idle)
        self.assertEqual(report.busy, ('beta',))
        b.busy = None  # unknown counts as busy
        self.assertFalse(gate.idle())
        b.busy = False
        self.assertTrue(gate.idle())

    def test_source_listing_several_projects_and_none(self):
        gate = ActivityGate([lambda: [ProjectActivity('a', False), ProjectActivity('b', True)], lambda: None])
        self.assertEqual(gate.report().busy, ('b',))
        self.assertTrue(ActivityGate().idle(), 'no project at all: nothing to wait for')

    def test_crashing_or_odd_source_keeps_gate_closed(self):
        def broken():
            raise RuntimeError('boom')
        self.assertFalse(ActivityGate([broken]).idle())
        self.assertFalse(ActivityGate([lambda: 42]).idle())
        self.assertFalse(ActivityGate([lambda: ProjectActivity('x', 'yes')]).idle())
        with self.assertRaises(TypeError):
            ActivityGate().add_source('not callable')


class OneInstance(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.instance = Path(tmp.name) / 'project'
        (self.instance / 'state').mkdir(parents=True)
        self.now = NOW
        self.probe = InstanceActivity(self.instance, clock=lambda: self.now)

    def hold_engine_lock(self):
        lock = Lock(self.instance / 'instance.lock')
        self.assertTrue(lock.acquire())
        self.addCleanup(lock.release)

    def heartbeat(self, jobs, age=0):
        write(self.instance / 'state' / 'heartbeat.json', {'epoch': self.now - age, 'jobs': jobs})

    def test_not_running_is_idle_and_creates_no_lock_file(self):
        self.assertIs(self.probe().busy, False)
        self.assertFalse((self.instance / 'instance.lock').exists())

    def test_running_with_job_is_busy_then_idle_between_steps(self):
        self.hold_engine_lock()
        self.heartbeat(['T03'])
        self.assertIs(self.probe().busy, True)
        self.heartbeat([])
        self.assertIs(self.probe().busy, False)

    def test_stale_or_missing_heartbeat_while_running_is_unknown(self):
        self.hold_engine_lock()
        self.assertIsNone(self.probe().busy)
        self.heartbeat([], age=600)
        self.assertIsNone(self.probe().busy)

    def test_registered_worker_processes_are_busy_even_if_engine_stopped(self):
        write(self.instance / 'state' / 'processes' / 'T03.json', {'pid': 1})
        self.assertIs(self.probe().busy, True)

    def test_parent_in_the_middle_of_a_switch_is_busy(self):
        write(self.instance / 'manager' / 'state.json', {'schema': 1, 'phase': 'DRAIN'})
        self.assertIs(self.probe().busy, True)

    def test_running_marker_with_live_pid(self):
        write(self.instance / 'RUNNING.lock', {'pid': os.getpid()})
        self.heartbeat(['T01'])
        self.assertIs(self.probe().busy, True)

    def test_missing_folder_is_unknown(self):
        self.assertIsNone(InstanceActivity(self.instance / 'gone')().busy)

    def test_two_instances_through_the_gate(self):
        other = self.instance.parent / 'other'
        (other / 'state' / 'processes').mkdir(parents=True)
        gate = ActivityGate([self.probe, InstanceActivity(other, clock=lambda: self.now)])
        self.assertTrue(gate.idle())
        write(other / 'state' / 'processes' / 'T09.json', {'pid': 1})
        self.assertEqual(gate.report().busy, ('other',))


if __name__ == '__main__':
    unittest.main()
