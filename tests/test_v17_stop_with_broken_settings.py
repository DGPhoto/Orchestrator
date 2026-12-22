"""V17 / V4RC11-X02: stop, pause and resume keep working while project.json is invalid or unreadable.

The running engine keeps its last valid settings; the commands sign the request with the explicit
identity (--as, version 3 commands) or with the default of the settings in use (published by the
engine in state/service.json). The engine checks the roles again before applying anything.
"""
import io
import json
import os
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

from test_v03_support import V03Case  # noqa: I001  (sets up the test environment first)
from helpers import Env, write_json
from orchestrator import cli
from orchestrator.core.util import ProcessLock, read_json
from orchestrator.ui import commands

BROKEN = '{'


class BrokenSettingsSimpleCommands(V03Case):
    def running(self, name='instance.lock'):
        lock = ProcessLock(self.instance / name)
        self.assertTrue(lock.try_acquire())
        self.addCleanup(lock.release)

    def inbox(self):
        folder = self.instance / 'control' / 'inbox'
        return [json.loads(p.read_text(encoding='utf-8')) for p in sorted(folder.glob('*.json'))] if folder.exists() else []

    def break_settings(self):
        (self.instance / 'project.json').write_text(BROKEN, encoding='utf-8')

    def test_stop_is_sent_while_settings_are_invalid(self):
        self.running()
        self.break_settings()
        self.assertEqual(self.ork('stop', '--wait', '0'), 0)
        [req] = self.inbox()
        self.assertEqual((req['cmd'], req['by']), ('stop', 'human'))
        self.assertIn('sig', req)
        self.assertIn('Stopping', self.text)

    def test_stop_uses_default_of_settings_in_use(self):
        self.running('supervisor.lock')
        self.write_state('service.json', {'default_human': 'ops'})
        self.break_settings()
        self.assertEqual(self.ork('stop', '--now', '--wait', '0'), 0)
        [req] = self.inbox()
        self.assertEqual((req['cmd'], req['by'], req['args']), ('stop', 'ops', {'now': True}))

    def test_pause_and_resume_are_sent_while_settings_are_unreadable(self):
        self.running()
        self.break_settings()
        with patch('orchestrator.ui.commands.load_config', side_effect=PermissionError('denied')):
            self.assertEqual(self.ork('pause'), 0)
            self.assertEqual(self.ork('resume'), 0)
        self.assertEqual([(r['cmd'], r['by']) for r in self.inbox()], [('pause', 'human'), ('resume', 'human')])

    def test_stopped_engine_still_explains_the_problem_and_queues_nothing(self):
        self.break_settings()
        self.assertEqual(self.ork('pause'), 2)
        self.assertEqual(self.inbox(), [])
        self.assertIn('project.json', self.text)
        self.assertIn('ork doctor', self.text)
        self.assertNotIn('JSON valido', self.text)


class BrokenSettingsVersion3Commands(V03Case):
    def setUp(self):
        super().setUp()
        lock = ProcessLock(self.instance / 'instance.lock')
        self.assertTrue(lock.try_acquire())
        self.addCleanup(lock.release)
        (self.instance / 'project.json').write_text(BROKEN, encoding='utf-8')

    def legacy(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(['--instance', str(self.instance), *args])
        return code, out.getvalue() + err.getvalue()

    def requests(self):
        folder = self.instance / 'control' / 'inbox'
        return [json.loads(p.read_text(encoding='utf-8')) for p in sorted(folder.glob('*.json'))]

    def test_explicit_identity_is_sent_as_in_version_3(self):
        code, text = self.legacy('stop', '--as', 'human')
        self.assertEqual(code, 0, text)
        self.assertEqual([(r['cmd'], r['by']) for r in self.requests()], [('stop', 'human')])

    def test_default_comes_from_settings_in_use(self):
        self.write_state('service.json', {'default_human': 'ops'})
        for cmd in ('pause', 'resume', 'stop'):
            self.assertEqual(self.legacy(cmd)[0], 0)
        self.assertEqual([r['by'] for r in self.requests()], ['ops', 'ops', 'ops'])

    def test_other_commands_still_need_valid_settings(self):
        code, text = self.legacy('answer', 'Q-1', '--text', 'yes', '--as', 'human')
        self.assertEqual(code, 2)
        self.assertFalse((self.instance / 'control' / 'inbox').exists())

    def test_stopped_engine_is_not_bypassed(self):
        with patch('orchestrator.cli.engine_active', return_value=False):
            code, _ = self.legacy('stop', '--as', 'human')
        self.assertEqual(code, 2)
        self.assertFalse((self.instance / 'control' / 'inbox').exists())


class EngineKeepsCheckingRoles(Env):
    """End to end with the real engine: it publishes the identity of its settings, rejects an edit,
    then applies the stop sent while project.json is broken, and refuses IDs without a role."""

    def setUp(self):
        super().setUp()
        project = self.project()
        project['governance']['default_human'] = 'op'
        write_json(self.instance / 'project.json', project)
        self.svc = self.service()
        self.assertEqual(read_json(self.instance / 'state' / 'service.json')['default_human'], 'op')
        (self.instance / 'project.json').write_text(BROKEN, encoding='utf-8')
        self.svc._reload_config()
        self.assertEqual(self.svc.config.data['governance']['default_human'], 'op')  # previous settings kept

    def ork_stop(self):
        out = io.StringIO()
        ctx = commands.System(env={k: v for k, v in os.environ.items() if k != 'ORCH_INSTANCE'},
                              home_dir=self.root, stdout=out, stderr=out, sleep=lambda s: None,
                              now=self.clock.now, pid_alive=lambda pid: False)
        return commands.main(['--instance', str(self.instance), 'stop', '--wait', '0'], ctx), out.getvalue()

    def processed(self):
        folder = self.instance / 'control' / 'processed'
        return [read_json(p) for p in sorted(folder.glob('*.json'))]

    def test_stop_from_simple_command_is_applied(self):
        code, text = self.ork_stop()
        self.assertEqual(code, 0, text)
        self.svc.process_control()
        [done] = self.processed()
        self.assertEqual(done['request']['by'], 'op')
        self.assertTrue(done['result']['ok'])
        self.assertTrue(self.svc.stopping)

    def test_identity_without_role_or_unknown_is_refused_by_engine(self):
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(out):
            self.assertEqual(cli.main(['--instance', str(self.instance), 'stop', '--as', 'guest']), 0)
            self.assertEqual(cli.main(['--instance', str(self.instance), 'pause', '--as', 'absent']), 0)
        self.svc.process_control()
        results = {d['request']['by']: d['result'] for d in self.processed()}
        self.assertFalse(results['guest']['ok'])
        self.assertIn('not authorized', results['guest']['error'])
        self.assertFalse(results['absent']['ok'])
        self.assertIn('Unknown identity', results['absent']['error'])
        self.assertFalse(self.svc.stopping)
        self.assertFalse(self.svc.svc.get('paused'))

    def test_published_identity_is_the_one_in_use(self):
        # Identities cannot change while running: an edited default is rejected and not published.
        project = self.project()
        project['governance']['default_human'] = 'po'
        write_json(self.instance / 'project.json', project)
        self.svc._reload_config()
        self.svc.save_svc()
        self.assertEqual(read_json(self.instance / 'state' / 'service.json')['default_human'], 'op')
