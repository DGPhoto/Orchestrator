import sys
import threading
from unittest.mock import patch

from helpers import Env, write_json
from orchestrator.core.eventlog import read_events
from orchestrator.core.service import Job
from orchestrator.core.state import STEP_DEVELOP, STEP_PUBLISH


class ReloadTests(Env):
    def setUp(self):
        super().setUp()
        self.path = self.instance / 'project.json'

    def events(self, name):
        return [r for r in read_events(self.instance / 'logs') if r['event'] == name]

    def test_reload_between_steps_after_restart_with_existing_state(self):
        first = self.service()
        first.shutdown()
        svc = self.service(approve=False)
        old = svc.adapter('alpha')
        data = self.project()
        data['workers']['development'] = 2
        data['agents']['alpha']['command'] = [sys.executable, 'private-argument']
        data['agents']['alpha']['commands']['code'].append('changed')
        data['validation']['steps'][0]['name'] = 'updated'
        write_json(self.path, data)
        with patch.object(svc, 'dispatch') as dispatch:
            svc.tick()
            dispatch.assert_called_once()
            svc.tick()
        self.assertEqual(svc.config.data['workers']['development'], 2)
        self.assertIs(svc.pipeline.cfg, svc.config)
        self.assertEqual(svc.pipeline.cfg.data['validation']['steps'][0]['name'], 'updated')
        self.assertIsNot(old, svc.adapter('alpha'))
        self.assertEqual(svc.adapter('alpha').cfg['commands'], data['agents']['alpha']['commands'])
        events = self.events('config_reloaded')
        self.assertEqual(len(events), 1)
        for field in ('workers.development', 'agents.alpha.command', 'validation.steps'):
            self.assertIn(field, events[0]['message'])
        self.assertNotIn('private-argument', str(events))

    def test_next_publish_runs_new_command(self):
        svc = self.service()
        svc.tick()
        marker = self.root / 'validated'
        data = self.project()
        data['validation']['steps'][0]['command'] = [
            sys.executable, '-c', 'import pathlib, sys; pathlib.Path(sys.argv[1]).touch()', str(marker)]
        write_json(self.path, data)
        svc.tick()
        self.assertTrue(marker.exists())

    def test_drain_and_reread_latest_edit(self):
        svc = self.service()
        original = svc.config
        with patch.object(svc, 'dispatch') as dispatch:
            for step in (STEP_DEVELOP, STEP_PUBLISH):
                svc.jobs['T1'] = Job('T1', step, {}, {}, 0, threading.Event())
                write_json(self.path, self.project(workers={'development': 2}))
                svc.tick()
                self.assertIs(svc.config, original)
                dispatch.assert_not_called()
            svc.jobs.clear()
            write_json(self.path, self.project(workers={'development': 3}))
            svc.tick()
            dispatch.assert_called_once()
        self.assertEqual(svc.config.data['workers']['development'], 3)
        self.assertEqual(len(self.events('config_reloaded')), 1)

    def test_invalid_and_incompatible_keep_last_good(self):
        plan = self.plan()
        plan['tasks'][0]['validation'] = ['check']
        write_json(self.instance / 'plan.json', plan)
        svc = self.service()
        original = svc.config
        with patch.object(svc, 'dispatch') as dispatch:
            self.path.write_bytes(b'{')
            svc.tick()
            svc.tick()
            self.path.unlink()
            svc.tick()
            for data in (self.project(workers={'development': 0}), self.project(validation={'steps': [1]}),
                         self.project(validation={'steps': [{'name': 'other', 'command': ['test']}]})):
                write_json(self.path, data)
                svc.tick()
                self.assertIs(svc.config, original)
            self.assertEqual(dispatch.call_count, 6)
            write_json(self.path, self.project(workers={'validation': 2}))
            svc.tick()
        self.assertEqual(svc.config.data['workers']['validation'], 2)
        errors = self.events('config_reload_rejected')
        self.assertEqual(len(errors), 5)
        self.assertTrue(all(e['level'] == 'ERROR' for e in errors))
        self.assertIn('T1', errors[-1]['message'])

    def test_forbidden_changes_reject_whole_edit(self):
        svc = self.service()
        original = svc.config
        with patch.object(svc, 'dispatch'):
            for field, mutate in (
                ('repositories', lambda d: d['repositories']['app'].update(url='another')),
                ('repositories', lambda d: d['repositories']['app']['integration_branches'].update(other={})),
                ('project', lambda d: d['project'].update(id='other')),
                ('agents.alpha.git_identity', lambda d: d['agents']['alpha']['git_identity'].update(name='X')),
                ('roles', lambda d: d['roles'].update(coder='beta', reviewer='alpha')),
            ):
                data = self.project(workers={'development': 2})
                mutate(data)
                write_json(self.path, data)
                svc.tick()
                self.assertIs(svc.config, original)
                message = self.events('config_reload_rejected')[-1]['message']
                self.assertIn('non consentita', message)
                self.assertIn(field, message)
