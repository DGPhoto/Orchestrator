"""Regression for a quota reset contaminated by credential_expires_at."""
import datetime as dt
import unittest
from unittest.mock import patch

from orchestrator.adapters.quota_reset import parse_reset, RESET_PARSER_VERSION
from orchestrator.core.services import Services, WAITING_QUOTA, REQUIRES_HUMAN, DISABLED
from helpers import Env, read_json, write_json

NOW = dt.datetime(2026, 12, 10, 8, 53, tzinfo=dt.timezone.utc).timestamp()
RESET = dt.datetime(2026, 12, 10, 12, 50, tzinfo=dt.timezone.utc).timestamp()
BAD = dt.datetime(2027, 1, 5, 17, 12, 12, tzinfo=dt.timezone.utc).timestamp()
MESSAGE = 'credential_expires_at: 2027-01-05T17:12:12Z; usage limit; resets 1:50pm (Europe/Copenhagen)'


class ResetTests(unittest.TestCase):
    def test_incident(self):
        # IANA data may be absent on Windows: safe fallback is allowed.
        with patch('orchestrator.adapters.quota_reset.ZoneInfo', return_value=dt.timezone(dt.timedelta(hours=1))):
            self.assertEqual(parse_reset(MESSAGE, NOW), RESET)

    def test_unrelated_iso(self):
        for date in ('2027-01-05T17:12:12Z', '2026-12-11T12:00:00Z'):
            self.assertIsNone(parse_reset('usage limit; credential_expires_at: ' + date + '; reset unknown', NOW))
        self.assertIsNone(parse_reset('credential_reset_at: 2026-12-10T12:50:00Z', NOW))

    def test_formats(self):
        for text, value in [('try again in 30 minutes', NOW + 1800),
                            ('retry in 1 hour and 20 minutes', NOW + 4800),
                            ('reset at 2026-12-10T12:50:00Z', RESET),
                            ('{"reset_at":"2026-12-10T12:50:00Z"}', RESET),
                            ('{"resets_at":'+str(int(RESET))+'}', RESET),
                            ('reset at 2026-12-13T16:00:00Z',
                             dt.datetime(2026,12,13,16,tzinfo=dt.timezone.utc).timestamp())]:
            with self.subTest(text=text):
                self.assertEqual(parse_reset(text, NOW), value)

    def test_bounds_and_conflict(self):
        for text in ['reset at 2027-01-05T17:12:12Z', 'reset at 2026-12-09T12:00:00Z',
                     'retry in 30 minutes; retry in 2 hours', 'resets 1:50pm (Invalid/Zone)']:
            self.assertIsNone(parse_reset(text, NOW))

    def test_actual_adapter_failure_envelope(self):
        from types import SimpleNamespace
        from orchestrator.adapters.claude_code import ClaudeCodeAdapter
        from orchestrator.adapters.base import AgentResult, OK
        import json
        a = ClaudeCodeAdapter('a', {'command': ['claude']}, {})
        for rc in (0, 1):
            with patch('orchestrator.adapters.quota_reset.ZoneInfo', return_value=dt.timezone(dt.timedelta(hours=1))):
                res = a.finish('code', SimpleNamespace(returncode=rc, stderr='',
                    stdout=json.dumps({'type':'result', 'is_error':True, 'credential_expires_at':'2027-01-05T17:12:12Z',
                                       'result':'You have hit your session limit; resets 1:50pm (Europe/Copenhagen)'})),
                    {}, AgentResult(kind=OK), NOW)
                self.assertEqual(res.kind, 'quota')
                self.assertEqual(res.reset_at, RESET)


class WaitRecoveryTests(Env):
    def test_repair_legacy_wait_on_restart(self):
        svc = self.service()
        now = self.clock.now()
        s = svc.services.get('alpha')
        s.update(status=WAITING_QUOTA, since=now, last_attempt=now,
                 until=now+26*86400, next_attempt=now+26*86400+30, reason='usage limit; reset unknown', attempts=1)
        svc.services.save()
        svc.release()
        svc = self.service(approve=False)
        self.assertEqual(svc.services.get('alpha')['next_attempt'], now + 600)
        self.assertIsNone(svc.services.get('alpha')['until'])
        self.run_ticks(svc, 2)
        self.assertEqual(len(self.prompts('code')), 0)
        self.clock.advance(601)
        self.run_ticks(svc, 12)
        self.assertEqual(self.tstate(svc,'T1')['status'], 'DONE')

    def test_far_timestamp_cannot_dominate_retry(self):
        svc = self.service()
        now = self.clock.now()
        s = svc.services.get('alpha')
        s.update(status=WAITING_QUOTA, next_attempt=now+26*86400, until=now+26*86400, attempts=1)
        svc.services.temporary('alpha', WAITING_QUOTA, 'usage limit', now+26*86400, [600])
        self.assertEqual(s['next_attempt'], now+600)
        self.assertIsNone(s['until'])
        svc.services.temporary('alpha', WAITING_QUOTA, 'weekly limit', now+3*86400, [600])
        self.assertEqual(s['next_attempt'], now+3*86400+30)
        svc.services.temporary('alpha', WAITING_QUOTA, 'usage limit', None, [600])
        self.assertEqual(s['next_attempt'], now+3*86400+30)
        self.assertEqual(s['until'], now+3*86400)

    def test_repair_preserves_permanent_disabled_and_verified(self):
        svc = self.service()
        now = self.clock.now()
        svc.services.get('a').update(status=REQUIRES_HUMAN, next_attempt=None)
        svc.services.get('b').update(status=DISABLED, next_attempt=None)
        svc.services.get('c').update(status=WAITING_QUOTA, next_attempt=now+3600, until=now+3570, reset_parser=RESET_PARSER_VERSION)
        svc.services.repair_waits({})
        self.assertEqual(svc.services.get('a')['status'], REQUIRES_HUMAN)
        self.assertEqual(svc.services.get('b')['status'], DISABLED)
        self.assertEqual(svc.services.get('c')['next_attempt'], now+3600)
