"""V33 (C59): secrets in ``env.set`` never reach validation, git or hooks.

``env.set`` applies to every child process, also validation, which runs code written by the agents.
  * validate() refuses names that look like secrets and points to ``env.agent_private``;
  * defence in depth: without an agent, build_env removes those names (and agent_private names)
    from the environment, with a WARN that never contains the value;
  * ``ork doctor`` explains the problem in plain English.
"""
import json
import os
import sys
import tempfile
import unittest
import weakref
from pathlib import Path
from unittest.mock import patch

from test_v03_support import V03Case  # noqa: I001  (sets up the test environment first)
from orchestrator.core import procs
from orchestrator.core.config import ConfigError, ProjectConfig, SECRET_IN_ENV_SET
from orchestrator.core.eventlog import EventLog
from orchestrator.core.procs import build_env, secret_like_name
from orchestrator.core.validation import run_validation

ROOT = Path(__file__).resolve().parents[1]
VALUE = 'value-v33-must-not-leak'
OTHER = 'other-v33-must-not-leak'
SECRET_NAMES = ('SERVICE_KEY', 'service_token', 'Deploy_Secret', 'DB_PASSWORD', 'VENDOR_API_KEY', 'TOKEN')
PLAIN_NAMES = ('PATH_EXTRA', 'MONKEY', 'KEYBOARD_LAYOUT', 'TOKENIZER_MODE', 'BUILD_MODE')


def example():
    return json.loads((ROOT / 'examples' / 'generic' / 'project.json').read_text(encoding='utf-8'))


class SecretNames(unittest.TestCase):
    def test_patterns_any_case(self):
        for name in SECRET_NAMES:
            self.assertTrue(secret_like_name(name), name)
        for name in PLAIN_NAMES:
            self.assertFalse(secret_like_name(name), name)
        self.assertFalse(secret_like_name(None))


class Validate(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def check(self, env):
        data = example()
        data['env'] = env
        return ProjectConfig(data, self.root)

    def test_secret_names_refused_with_hint(self):
        for name in SECRET_NAMES:
            with self.subTest(name=name):
                with self.assertRaises(ConfigError) as cm:
                    self.check({'set': {name: '$SOME_SOURCE'}})
                text = str(cm.exception)
                self.assertIn(f'env.set.{name}:', text)
                self.assertIn('env.agent_private', text)
                self.assertIn(SECRET_IN_ENV_SET, text)

    def test_secret_reference_refused(self):
        with self.assertRaises(ConfigError) as cm:
            self.check({'set': {'BUILD_HELPER': '$UPSTREAM_TOKEN'}})
        self.assertIn('env.set.BUILD_HELPER:', str(cm.exception))
        self.assertIn('env.agent_private', str(cm.exception))

    def test_existing_settings_unchanged(self):
        ProjectConfig(example(), self.root)
        self.check({'set': {'BUILD_MODE': '$CI_MODE', 'PATH_EXTRA': '$HOME_TOOLS'},
                    'agent_private': {'SERVICE_API_KEY': ['alpha']}, 'remove_prefixes': ['NPM_CONFIG_']})

    def test_plain_value_message_kept(self):
        with self.assertRaises(ConfigError) as cm:
            self.check({'set': {'TOKEN': 'abc'}})
        self.assertIn('never the value itself', str(cm.exception))


class BuildEnv(unittest.TestCase):
    def setUp(self):
        reset = patch.object(procs, '_env_warned', set())
        reset.start()
        self.addCleanup(reset.stop)
        env = patch.dict(os.environ, {'V33_SOURCE': VALUE, 'V33_PRIVATE_KEY': OTHER,
                                      'SERVICE_TOKEN': OTHER, 'V33_PLAIN': 'plain'})
        env.start()
        self.addCleanup(env.stop)
        self.warnings = []

    def build(self, cfg, agent_id=None, extra=None):
        return build_env(cfg, agent_id, extra, warn=self.warnings.append)

    def test_secret_name_never_reaches_non_agent_processes(self):
        cfg = {'set': {'SERVICE_TOKEN': '$V33_SOURCE', 'BUILD_MODE': '$V33_PLAIN'}}
        for extra in (None, {'ORCH_EVENT': 'task_done'}):  # validation and git; hooks
            self.warnings.clear()
            env = self.build(cfg, extra=extra)
            self.assertNotIn('SERVICE_TOKEN', {k.upper() for k in env})  # removed even from the engine environment
            # V33_SOURCE itself is plain engine environment (filtered by remove/agent_private as before).
            self.assertNotIn(VALUE, [v for k, v in env.items() if k != 'V33_SOURCE'])
            self.assertNotIn(OTHER, [v for k, v in env.items() if k != 'V33_PRIVATE_KEY'])
            self.assertEqual(env['BUILD_MODE'], 'plain')
            self.assertEqual(len(self.warnings), 1)
            self.assertIn('SERVICE_TOKEN', self.warnings[0])
            self.assertIn('env.agent_private', self.warnings[0])
            self.assertNotIn(VALUE, self.warnings[0])

    def test_secret_reference_never_reaches_non_agent_processes(self):
        env = self.build({'set': {'BUILD_HELPER': '$V33_PRIVATE_KEY'}})
        self.assertNotIn('BUILD_HELPER', env)
        self.assertEqual(len(self.warnings), 1)
        self.assertIn('BUILD_HELPER', self.warnings[0])
        self.assertNotIn(OTHER, self.warnings[0])

    def test_agents_keep_env_set(self):
        env = self.build({'set': {'SERVICE_TOKEN': '$V33_SOURCE'}}, agent_id='alpha')
        self.assertEqual(env['SERVICE_TOKEN'], VALUE)
        self.assertEqual(self.warnings, [])

    def test_agent_private_not_reintroduced_by_env_set(self):
        cfg = {'agent_private': {'V33_PRIVATE_KEY': ['alpha'], 'BUILD_SLOT': ['alpha']},
               'set': {'BUILD_SLOT': '$V33_PLAIN', 'BUILD_COPY': '$V33_PRIVATE_KEY'}}
        env = self.build(cfg)
        for name in ('V33_PRIVATE_KEY', 'BUILD_SLOT', 'BUILD_COPY'):
            self.assertNotIn(name, env)
        # SERVICE_TOKEN is in the engine environment and not configured: unchanged behaviour.
        self.assertNotIn(OTHER, [v for k, v in env.items() if k.upper() != 'SERVICE_TOKEN'])
        allowed = self.build(cfg, agent_id='alpha')
        self.assertEqual(allowed['V33_PRIVATE_KEY'], OTHER)
        self.assertEqual(allowed['BUILD_SLOT'], 'plain')
        self.assertEqual(allowed['BUILD_COPY'], OTHER)
        self.warnings.clear()
        other = self.build(cfg, agent_id='beta')
        self.assertNotIn('V33_PRIVATE_KEY', other)
        self.assertNotIn('BUILD_COPY', other)
        # This process is an agent that is not listed: the WARN must not blame validation, git or hooks.
        self.assertEqual(len(self.warnings), 2)
        for message in self.warnings:
            self.assertIn('env.agent_private', message)
            self.assertNotIn('validation', message)
            self.assertNotIn(OTHER, message)

    def test_warning_written_once_in_engine_log_without_value(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = EventLog(Path(tmp) / 'logs', echo=False)
            with patch('orchestrator.core.eventlog._LOGS', weakref.WeakSet([log])):
                for _ in range(3):
                    env = build_env({'set': {'SERVICE_TOKEN': '$V33_SOURCE'}})
                    self.assertNotIn('SERVICE_TOKEN', env)
            log.flush(5)
            text = (Path(tmp) / 'logs' / 'orchestrator.log').read_text(encoding='utf-8')
            events = (Path(tmp) / 'logs' / 'events.jsonl').read_text(encoding='utf-8')
        self.assertEqual(text.count('SERVICE_TOKEN'), 1, text)
        self.assertIn('WARN', text)
        self.assertNotIn(VALUE, text + events)
        self.assertNotIn(OTHER, text + events)


class ValidationProcess(unittest.TestCase):
    """End to end: the code run by validation cannot read the secret."""

    def test_validation_step_cannot_read_secrets(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'src').mkdir()
            names = ['SERVICE_TOKEN', 'V33_PRIVATE_KEY', 'BUILD_COPY', 'BUILD_MODE']
            code = f'import os; print(repr([os.environ.get(n) for n in {names!r}]))'
            step = {'name': 'check', 'command': [sys.executable, '-c', code]}
            cfg = {'agent_private': {'V33_PRIVATE_KEY': ['alpha']},
                   'set': {'SERVICE_TOKEN': '$V33_SOURCE', 'BUILD_COPY': '$V33_PRIVATE_KEY',
                           'BUILD_MODE': '$V33_PLAIN'}}
            with patch.dict(os.environ, {'V33_SOURCE': VALUE, 'V33_PRIVATE_KEY': OTHER, 'V33_PLAIN': 'plain'}), \
                    patch.object(procs, '_env_warned', set()), \
                    patch('orchestrator.core.eventlog._LOGS', weakref.WeakSet()):
                results, _ = run_validation({'steps': [step]}, root / 'src', root / 'logs' / 'validation' / 'T', cfg)
            self.assertEqual(results[0]['exit'], 0, results)
            out = Path(results[0]['log']).read_text(encoding='utf-8')
            self.assertEqual(out.strip(), repr([None, None, None, 'plain']))


class Doctor(V03Case):
    def setUp(self):
        super().setUp()
        self.which_map = {'git': '/usr/bin/git', 'claude': '/usr/bin/claude', 'codex': '/usr/bin/codex'}

    def test_doctor_explains_secret_in_env_set(self):
        data = json.loads((self.instance / 'project.json').read_text(encoding='utf-8'))
        data['env'] = {'set': {'SERVICE_API_KEY': '$V33_SOURCE', 'BUILD_MODE': '$V33_PLAIN'}}
        (self.instance / 'project.json').write_text(json.dumps(data), encoding='utf-8')
        with patch.dict(os.environ, {'V33_SOURCE': VALUE}):
            self.assertEqual(self.ork('doctor'), 1, self.text)
        text = self.text
        self.assertIn('ERROR  These variables in "env.set" look like secrets: SERVICE_API_KEY.', text)
        self.assertIn('tests and scripts that check the work', text)
        self.assertIn('Fix: Remove them from "env.set".', text)
        self.assertIn('"env.agent_private"', text)
        self.assertNotIn(VALUE, text)
        self.assertNotIn('BUILD_MODE', text.split('look like secrets:')[1].split('\n')[0])

    def test_doctor_unchanged_without_secrets(self):
        self.assertEqual(self.ork('doctor'), 0, self.text)
        self.assertNotIn('look like secrets', self.text)


if __name__ == '__main__':
    unittest.main()
