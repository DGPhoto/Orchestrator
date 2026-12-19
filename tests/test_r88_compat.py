import json
import threading

try:
    from jsonschema import Draft202012Validator
except ModuleNotFoundError as exc:
    if exc.name != 'jsonschema':
        raise
    Draft202012Validator = None

from helpers import Env, ROOT, write_json
from orchestrator.core.config import ConfigError, load_config
from orchestrator.core.eventlog import read_events
from orchestrator.core.service import Job
from orchestrator.core.services import WAITING_QUOTA


class Compatibility(Env):
    def test_rc7_start_pending_reload_and_retry(self):
        cfg = self.project()
        cfg['agents']['alpha']['quota'].update(alarm_after_hours=0, backoff_seconds=[])
        cfg['monitoring']['config_reload_warn_seconds'] = 0
        path = self.instance / 'project.json'
        write_json(path, cfg)
        svc = self.service()
        svc.jobs['T1'] = Job('T1', 'develop', {}, {}, 0, threading.Event())
        cfg['workers']['development'] = 2
        write_json(path, cfg)
        for elapsed in (0, 3600):
            self.clock.advance(elapsed)
            self.assertFalse(svc._reload_config())
            pending = svc.svc['config_reload_pending']
            self.assertFalse(pending['warned'])
            self.assertNotIn('AVVISO', pending['message'])
            self.assertEqual(svc.config.data['workers']['development'], 1)
        del svc.jobs['T1']
        self.assertTrue(svc._reload_config())
        self.assertEqual(svc.config.data['workers']['development'], 2)
        events = [e['event'] for e in read_events(self.instance / 'logs')]
        self.assertIn('config_reloaded', events)
        self.assertNotIn('config_reload_warning', events)
        quota = svc.config.agents['alpha']['quota']
        self.assertEqual(quota['backoff_seconds'], [])
        self.assertEqual(quota['alarm_after_hours'], 0)
        for _ in range(2):
            svc.services.temporary('alpha', WAITING_QUOTA, 'quota', None, quota['backoff_seconds'])
            self.assertEqual(svc.services.get('alpha')['next_attempt'], self.clock.now() + 900)
            self.clock.advance(900)
            self.assertFalse(svc.services.waiting_alarm('alpha', quota['alarm_after_hours']))
            self.assertTrue(svc.services.waiting_alarm('alpha', 0.1))

    def test_schema_and_validator_boundaries(self):
        schema = json.loads((ROOT / 'schemas' / 'project.schema.json').read_text(encoding='utf-8'))
        validator = Draft202012Validator(schema) if Draft202012Validator else None
        props = schema['properties']
        quota = props['agents']['additionalProperties']['properties']['quota']['properties']
        monitoring = props['monitoring']['properties']
        positive = dict(type='number', exclusiveMinimum=0)
        string = dict(type='string', pattern=r'^[^\u0000]*$')
        # Keep the suite runnable with the standard library alone.
        cases = {
            'alarm_after_hours': (dict(type=['number', 'null'], minimum=0),
                                  [0, None, 0.5], [-1, False, True, '0', []]),
            'config_reload_warn_seconds': (dict(type='number', minimum=0, default=300),
                                           [0, 0.5], [-1, False, True, '0', None]),
            'backoff_seconds': (dict(type='array', items=positive),
                                [[], [0.1, 1]], [[0], [-1], [True], ['1'], None, False]),
            'min_remaining_percent': (dict(type='number', minimum=0, maximum=100),
                                      [0, 0.5, 100], [-1, 101, False, '0']),
            'usage_timeout_seconds': (positive, [0.1], [0, -1, True, '1']),
            'sessions_dir': (string, ['', 'dir'], ['a\x00', False]),
            'usage_command': (dict(type='array', minItems=1, prefixItems=[dict(string, minLength=1)],
                                   items=string), [['cmd', '']], [[], [''], ['a\x00'], ['cmd', '\x00'], [1]]),
        }
        for field, (rule, valid, invalid) in cases.items():
            warn = field == 'config_reload_warn_seconds'
            self.assertEqual((monitoring if warn else quota)[field], rule)
            for accepted, values in ((True, valid), (False, invalid)):
                for value in values:
                    with self.subTest(field=field, value=value):
                        cfg = self.project()
                        section = cfg['monitoring'] if warn else cfg['agents']['alpha']['quota']
                        section[field] = value
                        if validator is not None:
                            self.assertEqual(validator.is_valid(cfg), accepted)
                        write_json(self.instance / 'project.json', cfg)
                        if accepted:
                            load_config(self.instance)
                        else:
                            with self.assertRaisesRegex(ConfigError, field):
                                load_config(self.instance)
