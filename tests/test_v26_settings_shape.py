"""V26 / V4RC11-X02 and X05 (verification V4RC1.3): valid JSON of the wrong shape in project.json.

The verifier's script K replaced the broken file '{' (fixed in V17) with syntactically valid JSON
of the wrong type: {"governance": null}, and "agents" or "validation" null. Both command lines then
stopped with a traceback (TypeError, AttributeError) instead of sending the stop, and pause
showed the traceback. Every variant below must:
  * be a ConfigError when loaded (never another exception);
  * not prevent stop, pause or resume while the engine runs (both command lines);
  * be explained in plain English when nothing runs, without internal text or a traceback.
"""
import io
import itertools
import json
import os
from contextlib import redirect_stderr, redirect_stdout

from test_v03_support import V03Case  # noqa: I001  (sets up the test environment first)
from helpers import Env, write_json
from orchestrator import cli
from orchestrator.core.config import ConfigError, load_config
from orchestrator.core.util import ProcessLock, read_json
from orchestrator.ui import commands


# Each case is a function of the valid example settings returning the text of project.json.
def _with(**over):
    def make(example):
        data = dict(example)
        data.update(over)
        return json.dumps(data)
    return make


def _governance(**over):
    def make(example):
        data = dict(example)
        data['governance'] = dict(example.get('governance') or {}, **over)
        return json.dumps(data)
    return make


def _agent(value):
    def make(example):
        data = dict(example)
        data['agents'] = {aid: value for aid in example['agents']}
        return json.dumps(data)
    return make


# The verifier's three cases first, then the variants of the same class.
VERIFIER = [('governance null', _with(governance=None)),
            ('agents null', _with(agents=None)),
            ('validation null', _with(validation=None))]
VARIANTS = [
    ('governance list', _with(governance=[])),
    ('governance text', _with(governance='human')),
    ('humans null', _governance(humans=None)),
    ('humans list', _governance(humans=['human'])),
    ('human not an object', _governance(humans={'human': 'operator'})),
    ('human roles null', _governance(humans={'human': {'roles': None}})),
    ('operator roles null', _governance(operator_roles=None)),
    ('plan approvers text', _governance(plan_approvers='operator')),
    ('question routing list', _governance(question_routing=[])),
    ('agents list', _with(agents=[])),
    ('agent is a list', _agent(['x'])),
    ('agent capabilities text', lambda ex: json.dumps(dict(ex, agents={
        a: dict(v, capabilities=7) for a, v in ex['agents'].items()}))),
    ('agent error patterns list', lambda ex: json.dumps(dict(ex, agents={
        a: dict(v, error_patterns=['x']) for a, v in ex['agents'].items()}))),
    ('repository not an object', lambda ex: json.dumps(dict(ex, repositories={
        r: 'url' for r in ex['repositories']}))),
    ('roles list', _with(roles=['coder'])),
    ('validation steps null', lambda ex: json.dumps(dict(ex, validation=dict(ex['validation'], steps=None)))),
    ('workers null', _with(workers=None)),
    ('env null', _with(env=None)),
    ('monitoring list', _with(monitoring=[])),
    ('review labels null', _with(review={'verdict_labels': None})),
    ('list instead of object', lambda ex: '[]'),
    ('null', lambda ex: 'null'),
    ('number', lambda ex: '7'),
    ('text', lambda ex: '"settings"'),
    ('deep nesting', lambda ex: '[' * 100000 + ']' * 100000),
]
CASES = VERIFIER + VARIANTS


class Loading(V03Case):
    def example(self):
        return json.loads((self.instance / 'project.json').read_text(encoding='utf-8'))

    def test_wrong_shape_is_a_settings_error(self):
        example = self.example()
        for label, make in CASES:
            with self.subTest(label):
                (self.instance / 'project.json').write_text(make(example), encoding='utf-8')
                with self.assertRaises(ConfigError):
                    load_config(self.instance)

    def test_valid_settings_and_accepted_nulls_still_load(self):
        # Guard: shapes accepted before V26 stay accepted (compatibility).
        example = self.example()
        load_config(self.instance)
        for data in (dict(example, roles=example['roles'], storage=None),
                     dict(example, env={'set': None, 'agent_private': None})):
            (self.instance / 'project.json').write_text(json.dumps(data), encoding='utf-8')
            load_config(self.instance)


class Shared(V03Case):
    def setUp(self):
        super().setUp()
        self.example = json.loads((self.instance / 'project.json').read_text(encoding='utf-8'))

    def running(self, name='instance.lock'):
        lock = ProcessLock(self.instance / name)
        self.assertTrue(lock.try_acquire())
        self.addCleanup(lock.release)

    def inbox(self):
        folder = self.instance / 'control' / 'inbox'
        return [json.loads(p.read_text(encoding='utf-8')) for p in sorted(folder.glob('*.json'))] if folder.exists() else []

    def clear_inbox(self):
        for p in (self.instance / 'control' / 'inbox').glob('*.json'):
            p.unlink()

    def write(self, make):
        (self.instance / 'project.json').write_text(make(self.example), encoding='utf-8')

    def legacy(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(['--instance', str(self.instance), *args])
        return code, out.getvalue() + err.getvalue()

    def assertPlain(self, text):
        for internal in ('Traceback', 'Error:', 'NoneType', 'Configurazione', 'oggetto', 'richiest',
                         'struttura', 'non valid'):
            self.assertNotIn(internal, text)


class SimpleCommandsWhileRunning(Shared):
    def test_stop_pause_resume_are_sent(self):
        self.running()
        self.write_state('service.json', {'default_human': 'ops'})
        for label, make in CASES:
            with self.subTest(label):
                self.write(make)
                self.assertEqual(self.ork('stop', '--wait', '0'), 0, self.text)
                self.assertEqual(self.ork('pause'), 0, self.text)
                self.assertEqual(self.ork('resume'), 0, self.text)
                self.assertEqual([(r['cmd'], r['by']) for r in self.inbox()],
                                 [('stop', 'ops'), ('pause', 'ops'), ('resume', 'ops')])
                self.assertNotIn('Traceback', self.text)
                self.clear_inbox()

    def test_stop_with_supervisor_only(self):
        self.running('supervisor.lock')
        self.write(VERIFIER[0][1])
        self.assertEqual(self.ork('stop', '--now', '--wait', '0'), 0, self.text)
        [req] = self.inbox()
        self.assertEqual((req['cmd'], req['by'], req['args']), ('stop', 'human', {'now': True}))


class Version3CommandsWhileRunning(Shared):
    def test_stop_pause_resume_are_sent(self):
        self.running()
        for label, make in CASES:
            with self.subTest(label):
                self.write(make)
                for args in (('stop', '--as', 'human'), ('stop',), ('pause',), ('resume', '--as', 'human')):
                    code, text = self.legacy(*args)
                    self.assertEqual(code, 0, text)
                    self.assertNotIn('Traceback', text)
                self.assertEqual([(r['cmd'], r['by']) for r in self.inbox()],
                                 [('stop', 'human'), ('stop', 'human'), ('pause', 'human'), ('resume', 'human')])
                self.clear_inbox()

    def test_other_commands_report_the_problem_without_traceback(self):
        self.running()
        for label, make in VERIFIER:
            with self.subTest(label):
                self.write(make)
                code, text = self.legacy('answer', 'Q-1', '--text', 'yes', '--as', 'human')
                self.assertEqual(code, 2, text)
                self.assertNotIn('Traceback', text)
                self.assertEqual(self.inbox(), [])


class NothingRunning(Shared):
    def test_simple_commands_explain_in_english(self):
        for label, make in CASES:
            with self.subTest(label):
                self.write(make)
                for cmd in ('pause', 'stop', 'resume'):
                    code = self.ork(cmd)
                    self.assertIn(code, (0, 2), self.text)
                    self.assertPlain(self.text)
                    if cmd != 'stop':
                        self.assertEqual(code, 2, self.text)
                        self.assertIn('project.json', self.text)
                        self.assertIn('ork doctor', self.text)
                self.assertEqual(self.inbox(), [])

    def test_names_the_wrong_setting(self):
        self.write(VERIFIER[0][1])
        self.assertEqual(self.ork('pause'), 2)
        self.assertIn('missing or wrong: governance.', self.text)
        self.write(_governance(operator_roles=None))
        self.assertEqual(self.ork('pause'), 2)
        self.assertIn('governance.operator_roles', self.text)
        self.write(lambda ex: '[]')
        self.assertEqual(self.ork('pause'), 2)
        self.assertIn('between { and }', self.text)

    def test_version3_commands_do_not_bypass_and_do_not_crash(self):
        for label, make in VERIFIER:
            with self.subTest(label):
                self.write(make)
                code, text = self.legacy('stop', '--as', 'human')
                self.assertEqual(code, 2, text)
                self.assertNotIn('Traceback', text)
                self.assertEqual(self.inbox(), [])

    def test_doctor_and_start_explain_without_traceback(self):
        for label, make in VERIFIER:
            with self.subTest(label):
                self.write(make)
                self.assertEqual(self.ork('doctor'), 1)
                self.assertPlain(self.text)
                self.assertEqual(self.ork('start', '--no-log-window'), 2)
                self.assertPlain(self.text)
                self.assertEqual(self.popen_calls, [])


class EngineAppliesTheStop(Env):
    """The verifier's sequence with the real engine: the rejected edit is valid JSON of the wrong
    shape; the stop from both command lines is applied, and the engine still checks the roles."""

    def setUp(self):
        super().setUp()
        project = self.project()
        project['governance']['default_human'] = 'op'
        self.valid = project
        write_json(self.instance / 'project.json', project)
        self.svc = self.service()

    def break_with(self, make):
        (self.instance / 'project.json').write_text(make(self.valid), encoding='utf-8')
        self.svc._reload_config()
        self.assertEqual(self.svc.config.data['governance']['default_human'], 'op')  # previous settings kept

    def processed(self):
        folder = self.instance / 'control' / 'processed'
        return [read_json(p) for p in sorted(folder.glob('*.json'))]

    def test_stop_from_simple_command_is_applied(self):
        for label, make in VERIFIER:
            with self.subTest(label):
                self.break_with(make)
                out = io.StringIO()
                ticks = itertools.count(self.clock.now(), 1.0)  # the wait for the engine ends at once
                ctx = commands.System(env={k: v for k, v in os.environ.items() if k != 'ORCH_INSTANCE'},
                                      home_dir=self.root, stdout=out, stderr=out, sleep=lambda s: None,
                                      now=lambda: next(ticks), pid_alive=lambda pid: False)
                code = commands.main(['--instance', str(self.instance), 'pause'], ctx)
                self.assertEqual(code, 0, out.getvalue())
        self.svc.process_control()
        self.assertTrue(all(d['result']['ok'] and d['request']['by'] == 'op' for d in self.processed()))
        self.assertTrue(self.svc.svc.get('paused'))

    def test_version3_stop_is_applied_and_roles_still_checked(self):
        self.break_with(VERIFIER[0][1])
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(out):
            self.assertEqual(cli.main(['--instance', str(self.instance), 'pause', '--as', 'guest']), 0, out.getvalue())
            self.assertEqual(cli.main(['--instance', str(self.instance), 'stop', '--as', 'op']), 0, out.getvalue())
        self.assertNotIn('Traceback', out.getvalue())
        self.svc.process_control()
        results = {d['request']['by']: d['result'] for d in self.processed()}
        self.assertFalse(results['guest']['ok'])
        self.assertTrue(results['op']['ok'])
        self.assertTrue(self.svc.stopping)
