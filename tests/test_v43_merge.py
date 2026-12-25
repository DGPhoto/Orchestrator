"""V43B: disk space together with the work merged after V43 (V12 settings, V23 conflicts, V29 answers, V33 secrets),
and a full disk that is always named as the cause (D2)."""
import errno
import json
import unittest
from unittest.mock import patch

from helpers import read_json, write_json
from test_v23_conflicts import BOTH, Conflict
from test_v43_disk import GB, DiskCase
from orchestrator.core import procs
from orchestrator.core.eventlog import read_events
from orchestrator.core.service import Service
from test_v03_support import V03Case

MB = 1024 ** 2


class MergeOfTheNewBase(Conflict):
    """The update of a task to the new base (V23) with the disk full."""

    def merge_logs(self):
        return sorted((self.instance / 'logs' / 'git' / 'T1').glob('*-refresh-merge*.log'))

    def test_full_disk_is_not_a_conflict(self):
        svc = self.ready(BOTH)
        svc.disk_free = lambda path: 50 * GB
        real, refused = procs.run_process, []

        def run(args, cwd, log_dir, label, **kw):
            result = real(args, cwd, log_dir, label, **kw)
            if label == 'refresh-merge' and not refused:
                refused.append(result)
                result.returncode, result.stderr = 128, 'fatal: write error: No space left on device'
            return result
        with patch.object(procs, 'run_process', run):
            self.until(svc, lambda: refused)
            t = self.tstate(svc, 'T1')
            self.assertEqual((t['status'], t['step'], t['counters'].get('errors')), ('READY', 'integrate', 0))
            self.assertNotIn('conflict_journal', t)
            self.assertEqual(svc.questions.items(), [])
            self.finish(svc)                            # the real conflict comes at the next attempt
        self.assertEqual(self.dev(svc, 'src/keep.txt'), 'one\ntwo')
        self.assertEqual(svc.questions.items(), [])

    def test_log_of_the_merge_is_protected_and_limited(self):
        svc = self.ready(BOTH)
        kept = []
        with patch.object(svc.pipeline.git_logs, 'prune', kept.append):
            self.until(svc, lambda: self.tstate(svc, 'T1').get('conflict_journal'))
        self.assertIn(self.instance / 'logs' / 'git' / 'T1', kept)
        out = [p.name for p in self.merge_logs() if not p.name.endswith('.stderr.log')]
        self.assertEqual(len(out), 1)
        self.assertIn(out[0][:-len('.log')], svc.pipeline.git_logs._failed)


class Engine(DiskCase):
    def failing_agent(self, free):
        self.set_scenario({'code': [{'exit': 1, 'stderr': 'write failed'}, {'write': {'src/a.txt': 'A'}, 'status': 'DONE'}],
                           'review': [{'verdict': 'APPROVED'}]})
        svc = self.service()
        run = svc.pipeline.run_agent

        def agent(*args):
            self.free = free
            return run(*args)
        with patch.object(svc.pipeline, 'run_agent', agent):
            self.run_ticks(svc, 2)
        return svc

    def test_agent_that_fails_on_a_full_disk_is_not_blamed(self):
        svc = self.failing_agent(100 * MB)
        t = self.tstate(svc, 'T1')
        self.assertEqual((t['status'], t['step'], t['counters'].get('agent_errors', 0)), ('READY', 'develop', 0))
        self.assertEqual(svc.svc['status'], 'PAUSED')
        text = (self.instance / 'logs' / 'activity.log').read_text(encoding='utf-8')
        self.assertIn('Work is paused. Disk almost full: 100.0 MB free', text)
        self.assertNotIn('The AI could not finish', text)
        self.free = 50 * GB
        self.clock.advance(61)
        self.run_ticks(svc, 9)
        self.assertEqual(self.tstate(svc, 'T1')['status'], 'DONE')

    def test_agent_that_fails_with_enough_space_is_counted_as_before(self):
        svc = self.failing_agent(50 * GB)
        self.assertEqual(self.tstate(svc, 'T1')['counters']['agent_errors'], 1)
        self.assertNotEqual(svc.svc['status'], 'PAUSED')

    def test_new_settings_refused_by_the_disk_are_applied_later(self):
        svc = self.service()
        svc.tick()
        svc.reap()
        t = self.tstate(svc, 'T1')
        del t['developed_by']                           # work of an earlier version
        svc.store.save_task(t)
        data = self.project()
        data['agents']['gamma'] = data['agents'].pop('alpha')
        data['roles']['coder'] = 'gamma'
        write_json(self.instance / 'project.json', data)
        disk = self.full(lambda p: p.name.startswith('T1.json'))
        disk.on = True
        svc.tick()
        self.assertGreater(disk.refused, 0)
        self.assertEqual(svc.svc['status'], 'PAUSED')
        self.assertEqual(svc.config.role_agent('coder'), 'alpha')
        self.assertIs(svc.pipeline.cfg, svc.config)
        disk.on = False
        self.clock.advance(61)
        self.run_ticks(svc, 9)
        self.assertEqual(svc.config.role_agent('coder'), 'gamma')
        t = self.tstate(svc, 'T1')
        self.assertEqual((t['status'], t['developed_by']), ('DONE', 'alpha'))
        events = [r['event'] for r in read_events(self.instance / 'logs')]
        self.assertEqual(events.count('config_reloaded'), 1)

    def test_threshold_changes_without_a_restart(self):
        svc = self.service()
        data = self.project()
        data['monitoring']['min_free_disk_bytes'] = 60 * GB
        write_json(self.instance / 'project.json', data)
        svc.tick()
        svc.tick()
        self.assertEqual(svc.svc['status'], 'PAUSED')
        self.assertIn('Disk almost full: 50.0 GB free, 66.0 GB needed', svc.svc['status_reason'])

    def test_choice_about_a_branch_waits_for_space(self):
        svc = self.service()
        q, _ = svc.questions.ask(task=None, recipient='technical_lead', kind='quarantine', topic='quarantine',
                                 values={'branch': 'dev (app)'}, problem='x', category='technical')
        q['quarantine'] = 'app:dev'
        svc.questions.save()
        full = OSError(errno.ENOSPC, 'No space left on device')
        with patch.object(Service, 'cmd_integration_accept', side_effect=full):
            request = self.request('a', 'answer', question=q['id'], text='1')
            svc.tick()
        self.assertTrue(request.exists())
        self.assertEqual(svc.questions.get(q['id'])['status'], 'open')
        self.clock.advance(61)
        with patch.object(Service, 'cmd_integration_accept', return_value={'ok': True}) as accept:
            self.run_ticks(svc, 2)
        self.assertEqual(accept.call_count, 1)
        self.assertFalse(request.exists())


class Commands(V03Case):
    def status(self, free, running='running', **state):
        self.write_state('service.json', state)
        with patch('orchestrator.ui.commands.engine_state', return_value=running):
            self.assertEqual(self.ork('status', disk_free=lambda path: free), 0)
        return self.text.splitlines()

    def test_status_names_the_disk_when_the_engine_could_not_save_it(self):
        lines = self.status(0)
        self.assertEqual(lines[0], 'Orchestrator: running, work is paused. Disk almost full: 0 KB free, 1.1 GB needed. '
                                   'Free some space, then Orkestrator continues by itself.')
        self.assertIn('Last error: not enough free space on the disk, see the first line', lines)
        self.assertNotIn('Last error: none', lines)

    def test_status_of_a_stopped_engine(self):
        first = self.status(0, 'stopped')[0]
        self.assertIn('stopped (start it with: ork start). Disk almost full: 0 KB free', first)
        self.assertIn('Free some space before you start it.', first)
        self.assertNotIn('by itself', first)

    def test_saved_reason_counts_only_while_the_engine_runs(self):
        low = {'since': 'x', 'message': 'Disk almost full: 0.3 GB free, 1.1 GB needed.'}
        first = {'stopped': 'Orchestrator: stopped (start it with: ork start)', 'starting': 'Orchestrator: starting'}
        for state, expected in first.items():
            for free in (50 * GB, None):                # crash or stop not saved, then space was freed
                with self.subTest(state=state, free=free):
                    lines = self.status(free, state, disk_low=low)
                    self.assertEqual(lines[0], expected)
                    self.assertIn('Last error: none', lines)
            with self.subTest(state=state, free='still low'):
                line = self.status(GB // 2, state, disk_low=low)[0]
                self.assertIn('Disk almost full: 0.5 GB free', line)
                self.assertNotIn('0.3 GB', line)
        lines = self.status(50 * GB, disk_low=low)
        self.assertEqual(lines[0], 'Orchestrator: running, work is paused. ' + low['message'])
        self.assertIn('Last error: not enough free space on the disk, see the first line', lines)

    def test_status_with_enough_or_unknown_space(self):
        for free in (50 * GB, None):
            lines = self.status(free)
            self.assertEqual(lines[0], 'Orchestrator: running')
            self.assertIn('Last error: none', lines)

    def test_status_follows_the_setting(self):
        path = self.instance / 'project.json'
        data = read_json(path)
        data.setdefault('monitoring', {})['min_free_disk_bytes'] = 0
        write_json(path, data)
        self.assertEqual(self.status(0)[0], 'Orchestrator: running')
        path.write_text('[]', encoding='utf-8')
        self.assertIn('Disk almost full', self.status(0)[0])

    def test_doctor_shows_the_secret_and_the_space(self):
        path = self.instance / 'project.json'
        data = json.loads(path.read_text(encoding='utf-8'))
        data['env'] = {'set': {'SERVICE_API_KEY': 'v43b-value'}}
        path.write_text(json.dumps(data), encoding='utf-8')
        self.assertEqual(self.ork('doctor', disk_free=lambda path: GB // 2), 1)
        self.assertIn('look like secrets: SERVICE_API_KEY.', self.text)
        self.assertIn('Disk almost full: 0.5 GB free', self.text)
        self.assertNotIn('v43b-value', self.text)


# The base classes of the other files are not run again here.
del DiskCase, Conflict, V03Case


if __name__ == '__main__':
    unittest.main()
