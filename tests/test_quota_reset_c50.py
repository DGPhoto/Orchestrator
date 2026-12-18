"""C50: a rounded provider clock time that has just passed is imminent, not tomorrow."""
import datetime as dt
import unittest
from unittest.mock import patch

from helpers import Env
from orchestrator.adapters.quota_reset import (ROUNDED_RESET_GRACE, ROUNDED_RESET_RETRY,
                                               RESET_PARSER_VERSION, parse_reset)
from orchestrator.core.services import WAITING_QUOTA

CET = dt.timezone(dt.timedelta(hours=1))


def at(day, h, m, s=0):
    return dt.datetime(2026, 12, day, h, m, s, tzinfo=CET).timestamp()


class RoundedResetTests(unittest.TestCase):
    TEXTS = ("You've hit your usage limit. Try again at 3:00 PM (Europe/Copenhagen).",
             "You've hit your 5-hour limit · resets 3pm (Europe/Copenhagen)")

    def setUp(self):
        p = patch('orchestrator.adapters.quota_reset.ZoneInfo', return_value=CET)
        p.start()
        self.addCleanup(p.stop)

    def test_before_the_rounded_time_keeps_the_exact_time(self):
        for text in self.TEXTS:
            with self.subTest(text=text):
                self.assertEqual(parse_reset(text, at(12, 14, 59, 30)), at(12, 15, 0))

    def test_at_or_just_after_the_rounded_time_retries_shortly(self):
        for now in (at(12, 15, 0), at(12, 15, 0, 20), at(12, 15, 2), at(12, 15, 29, 59)):
            for text in self.TEXTS:
                with self.subTest(now=now, text=text):
                    self.assertEqual(parse_reset(text, now), now + ROUNDED_RESET_RETRY)

    def test_well_past_the_time_still_means_tomorrow(self):
        now = at(12, 15, 0) + ROUNDED_RESET_GRACE + 1
        for text in self.TEXTS:
            with self.subTest(text=text):
                self.assertEqual(parse_reset(text, now), at(13, 15, 0))

    def test_dated_weekly_reset_just_passed_is_not_next_year(self):
        text = "You've hit your weekly limit · resets Dec 13, 5pm (Europe/Copenhagen)"
        self.assertEqual(parse_reset(text, at(13, 16, 59)), at(13, 17, 0))
        now = at(13, 17, 0, 20)
        self.assertEqual(parse_reset(text, now), now + ROUNDED_RESET_RETRY)
        # Beyond the grace window the date is genuinely past: no guess, backoff.
        self.assertIsNone(parse_reset(text, at(13, 17, 0) + ROUNDED_RESET_GRACE + 1))

    def test_rounded_clock_across_midnight(self):
        now = at(13, 0, 1)
        self.assertEqual(parse_reset('resets 11:59pm (Europe/Copenhagen)', now),
                         now + ROUNDED_RESET_RETRY)
        self.assertEqual(parse_reset('resets 11:59pm (Europe/Copenhagen)', at(13, 0, 31)),
                         at(13, 23, 59))

    def test_rounded_dated_reset_across_new_year(self):
        now = dt.datetime(2027, 1, 1, 0, 1, tzinfo=CET).timestamp()
        for text in ('resets Dec 31, 11:59pm (Europe/Copenhagen)',
                     'resets Dec 31 2026, 11:59pm (Europe/Copenhagen)'):
            self.assertEqual(parse_reset(text, now), now + ROUNDED_RESET_RETRY)
        self.assertIsNone(parse_reset('resets Dec 31, 11:59pm (Europe/Copenhagen)', now + 3600))

    def test_relative_and_iso_evidence_unchanged(self):
        now = at(12, 15, 0, 20)
        self.assertEqual(parse_reset('usage limit, try again in 5 minutes', now), now + 300)
        self.assertIsNone(parse_reset('{"resets_at":"2026-12-12T14:00:00Z"}', now))


class RoundedResetRepairTests(Env):
    def test_persisted_next_day_wait_is_repaired_on_restart(self):
        svc = self.service()
        now = self.clock.now()
        observed = now - 120
        reason = "Sviluppo: quota (You've hit your usage limit. Try again at 3:00 PM (Europe/Copenhagen).)"
        local = dt.datetime.fromtimestamp(observed, CET)
        rounded = local.replace(second=0, microsecond=0) - dt.timedelta(minutes=1)
        reason = reason.replace('3:00 PM', rounded.strftime('%I:%M %p').lstrip('0'))
        s = svc.services.get('alpha')
        s.update(status=WAITING_QUOTA, since=observed, reset_observed_at=observed,
                 until=observed + 86340, next_attempt=observed + 86370, reason=reason,
                 reset_parser=RESET_PARSER_VERSION - 1)
        with patch('orchestrator.adapters.quota_reset.ZoneInfo', return_value=CET):
            svc.services.repair_waits({'alpha': [900]})
        self.assertEqual(s['next_attempt'], now)
        self.assertEqual(s['until'], observed + ROUNDED_RESET_RETRY)
        self.assertEqual(s['reset_parser'], RESET_PARSER_VERSION)
        with patch('orchestrator.adapters.quota_reset.ZoneInfo', return_value=CET):
            svc.services.repair_waits({'alpha': [900]})
        self.assertEqual(s['next_attempt'], now)


if __name__ == '__main__':
    unittest.main()
