"""V14B: several projects together; safe answers for the update (V11A gate) and the installer."""
import tempfile
import unittest
from pathlib import Path

from orchestrator.core import multiproject as mp
from supervisor_runtime.projects import ActivityGate, ProjectActivity

from test_v14b_status import ALIVE, NOW, FakeInstance, pid_alive, put


class TwoProjectsBase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.a = FakeInstance(self.root, 'alpha')
        self.b = FakeInstance(self.root, 'beta')
        self.addCleanup(self.a.release)
        self.addCleanup(self.b.release)
        self.instances = [self.a.path, self.b.path]
        self.kw = {'clock': lambda: NOW, 'pid_alive': pid_alive}

    def names(self, statuses):
        return [s.name for s in statuses]


class TwoProjects(TwoProjectsBase):
    def test_both_stopped_is_the_only_all_clear(self):
        self.assertFalse(mp.any_step_running(self.instances, **self.kw))
        self.assertEqual(mp.active_projects(self.instances, **self.kw), [])

    def test_one_running_between_steps(self):
        self.a.hold()
        self.a.heartbeat([])
        self.assertFalse(mp.any_step_running(self.instances, **self.kw))
        self.assertEqual(self.names(mp.active_projects(self.instances, **self.kw)), ['alpha'])

    def test_one_with_a_step(self):
        self.b.hold()
        self.b.heartbeat(['T07'])
        self.assertTrue(mp.any_step_running(self.instances, **self.kw))
        self.assertEqual(self.names(mp.active_projects(self.instances, **self.kw)), ['beta'])

    def test_doubt_is_active(self):
        put(self.b.path / 'state' / 'service.json', '{')
        self.assertTrue(mp.any_step_running(self.instances, **self.kw))
        self.assertEqual(self.names(mp.active_projects(self.instances, **self.kw)), ['beta'])
        missing = self.root / 'gone'
        self.assertTrue(mp.any_step_running([self.a.path, missing], **self.kw))
        self.assertEqual(len(mp.active_projects([missing], **self.kw)), 1)

    def test_a_broken_list_of_projects_is_never_all_clear(self):
        def broken():
            raise OSError('cannot list')
        self.assertTrue(mp.any_step_running(broken, **self.kw))
        active = mp.active_projects(broken, **self.kw)
        self.assertEqual(len(active), 1)
        self.assertEqual(active[0].engine, 'unknown')

    def test_one_crashing_probe_does_not_hide_the_others(self):
        def crash(pid):
            raise RuntimeError('probe failed')
        put(self.a.path / 'state' / 'launcher.json', {'pid': ALIVE, 'epoch': NOW})
        out = mp.statuses(self.instances, clock=lambda: NOW, pid_alive=crash)
        self.assertEqual([s.engine for s in out], ['unknown', 'stopped'])

    def test_no_projects(self):
        self.assertFalse(mp.any_step_running([], **self.kw))
        self.assertEqual(mp.active_projects([], **self.kw), [])

    def test_same_name_twice_gets_distinct_names(self):
        put(self.b.path / 'state' / 'service.json', {'project_name': 'alpha'})
        self.assertEqual(self.names(mp.statuses(self.instances, **self.kw)), ['alpha', 'alpha (2)'])
        named = mp.statuses([('Shop', self.a.path), mp.Project(self.b.path, 'Site')], **self.kw)
        self.assertEqual(self.names(named), ['Shop', 'Site'])


class UpdateGate(TwoProjectsBase):
    """Integration with the V11A extension point, two fake instances in temporary folders."""

    def gate(self, instances=None):
        gate = ActivityGate()
        gate.add_source(mp.ProjectsSource(self.instances if instances is None else instances, **self.kw))
        return gate

    def test_gate_open_only_without_steps(self):
        self.assertTrue(self.gate().idle())
        self.a.hold()
        self.a.heartbeat([])
        report = self.gate().report()
        self.assertTrue(report.idle)
        self.assertTrue(all(isinstance(p, ProjectActivity) for p in report.projects))
        self.assertEqual([p.name for p in report.projects], ['alpha', 'beta'])

    def test_gate_closed_by_step_unknown_or_start(self):
        self.b.hold()
        self.b.heartbeat(['T01'])
        report = self.gate().report()
        self.assertFalse(report.idle)
        self.assertEqual(report.busy, ('beta',))
        self.b.release()
        self.b.heartbeat([], age=10_000)
        self.assertTrue(self.gate().idle())
        put(self.a.path / 'state' / 'launcher.json', {'pid': ALIVE, 'epoch': NOW})
        self.assertEqual(self.gate().report().busy, ('alpha',))

    def test_damaged_evidence_is_active_and_closes_the_gate(self):
        for name in ('state/launcher.json', 'RUNNING.lock'):
            with self.subTest(name):
                path = self.b.path / name
                put(path, '{broken')
                self.assertTrue(mp.any_step_running(self.instances, **self.kw))
                self.assertEqual(self.names(mp.active_projects(self.instances, **self.kw)), ['beta'])
                self.assertEqual(self.gate().report().busy, ('beta',))
                path.unlink()
                self.assertTrue(self.gate().idle())

    def test_restarted_engine_closes_the_gate_until_its_first_heartbeat(self):
        self.a.hold()
        self.a.service(status='IDLE', pid=ALIVE)
        self.a.heartbeat([], age=5, status='STOPPED')
        self.assertEqual(self.gate().report().busy, ('alpha',))
        self.a.heartbeat([], pid=ALIVE, status='RUNNING')
        self.assertTrue(self.gate().idle())

    def test_projects_listed_at_every_check(self):
        listed = [self.a.path]
        gate = self.gate(lambda: list(listed))
        self.assertTrue(gate.idle())
        self.b.hold()
        self.b.heartbeat(['T09'])
        self.assertTrue(gate.idle())
        listed.append(self.b.path)
        self.assertFalse(gate.idle(), 'a project added later is seen at the next check')

    def test_listing_failure_closes_the_gate(self):
        def broken():
            raise OSError('cannot list')
        self.assertFalse(self.gate(broken).idle())


if __name__ == '__main__':
    unittest.main()
