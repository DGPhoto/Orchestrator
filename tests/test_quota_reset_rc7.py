"""Independent rc6 review regressions; no changes to original failing assertions."""
import datetime as dt
import unittest
from unittest.mock import patch

from helpers import Env
from orchestrator.adapters.quota_reset import parse_reset, RESET_PARSER_VERSION
from orchestrator.core.services import WAITING_QUOTA, AVAILABLE

NOW = dt.datetime(2026, 12, 10, 8, 53, tzinfo=dt.timezone.utc).timestamp()
WEEKLY = dt.datetime(2026, 12, 15, 17, 0, tzinfo=dt.timezone.utc).timestamp()


class ParserReviewTests(unittest.TestCase):
    def test_retry_counters_are_not_clock_times(self):
        for text in ('retry 3/5', 'retry 2 of 5 in 30s', 'resets 15 Dec', 'retry 2'):
            with self.subTest(text=text):
                self.assertIsNone(parse_reset(text, NOW))

    def test_weekly_dates(self):
        with patch('orchestrator.adapters.quota_reset.ZoneInfo',
                   return_value=dt.timezone(dt.timedelta(hours=1))):
            for text in ('resets Dec 15, 6pm (Europe/Copenhagen)',
                         'resets 15 Dec, 18:00 (Europe/Copenhagen)',
                         'resets December 15 2026 at 18:00 (Europe/Copenhagen)'):
                with self.subTest(text=text):
                    self.assertEqual(parse_reset(text, NOW), WEEKLY)

    def test_year_boundary(self):
        now = dt.datetime(2026, 12, 30, 12, tzinfo=dt.timezone.utc).timestamp()
        with patch('orchestrator.adapters.quota_reset.ZoneInfo', return_value=dt.timezone.utc):
            self.assertEqual(parse_reset('resets Jan 2, 6pm (UTC)', now),
                             dt.datetime(2027, 1, 2, 18, tzinfo=dt.timezone.utc).timestamp())


class SchedulerReviewTests(Env):
    def test_elapsed_reset_during_reap(self):
        svc = self.service()
        now = self.clock.now()
        svc.services.temporary('alpha', WAITING_QUOTA, 'usage limit', now-120, [900])
        self.assertEqual(svc.services.get('alpha')['next_attempt'], now)
        self.assertTrue(svc.services.usable('alpha'))

    def test_configured_short_backoff(self):
        svc = self.service()
        now = self.clock.now()
        svc.services.temporary('alpha', WAITING_QUOTA, 'quota', None, [10])
        self.assertEqual(svc.services.get('alpha')['next_attempt'], now+10)
        self.clock.advance(20)
        svc.services.success('alpha', svc.services.get('alpha')['generation'])
        self.assertEqual(svc.services.status('alpha'), AVAILABLE)

    def test_repair_old_parser_false_positive(self):
        svc = self.service()
        now = self.clock.now()
        s = svc.services.get('alpha')
        s.update(status=WAITING_QUOTA, since=now, until=now+7200, next_attempt=now+7230,
                 reason='retry 3/5', reset_parser=2)
        svc.services.repair_waits({'alpha':[10]})
        self.assertEqual(s['next_attempt'], now+10)
        self.assertEqual(s['reset_parser'], RESET_PARSER_VERSION)
        self.assertIsNone(s['until'])
        svc.services.repair_waits({'alpha':[10]})
        self.assertEqual(s['next_attempt'], now+10)
