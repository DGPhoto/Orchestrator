"""V15A: quota warnings once per threshold and per reset period, robust state file."""
import json
import unittest
from unittest import mock

from test_v15a_support import LABELS, NOW, SESSION_RESET, TZ, WEEK_RESET, V15ACase, settings, usage, window
from orchestrator.core import quota_policy as qp


class Text(unittest.TestCase):
    def test_reset_time_is_local_and_english(self):
        self.assertEqual(qp.format_reset(WEEK_RESET, NOW, TZ), 'Tue 23:00')
        self.assertEqual(qp.format_reset(NOW + 6 * 86400 + 60, NOW, TZ), 'Sun Dec 27 13:01')

    def test_warning_sentence(self):
        self.assertEqual(qp.warning_text('claude-code', 'week', 75, WEEK_RESET, NOW, TZ, LABELS),
                         'Claude has used 75% of its weekly quota; resets Tue 23:00')
        self.assertEqual(qp.warning_text('codex', 'session', 50, SESSION_RESET, NOW, TZ, LABELS),
                         'Codex has used 50% of its session quota; resets Mon 16:00')


class Warnings(V15ACase):
    def test_default_thresholds_warn_once_each(self):
        self.assertEqual(self.run_policy(usage(claude_week=40)).warnings, [])
        self.assertEqual(self.run_policy(usage(claude_week=55)).warnings,
                         ['Claude has used 50% of its weekly quota; resets Tue 23:00'])
        self.assertEqual(self.run_policy(usage(claude_week=60)).warnings, [])
        self.assertEqual(self.run_policy(usage(claude_week=76), now=NOW + 60).warnings,
                         ['Claude has used 75% of its weekly quota; resets Tue 23:00'])
        self.assertEqual(self.run_policy(usage(claude_week=90), now=NOW + 120).warnings, [])

    def test_several_thresholds_at_once_give_one_line(self):
        result = self.run_policy(usage(codex_week=80))
        self.assertEqual(result.warnings, ['Codex has used 75% of its weekly quota; resets Tue 23:00'])
        self.assertEqual(self.run_policy(usage(codex_week=80)).warnings, [])

    def test_new_period_warns_again(self):
        self.run_policy(usage(claude_week=60))
        later = WEEK_RESET + 3600
        next_reset = WEEK_RESET + 7 * 86400
        use = {'claude-code': {'week': window(10, next_reset)}}
        self.assertEqual(self.run_policy(use, now=later).warnings, [])
        use = {'claude-code': {'week': window(52, next_reset)}}
        self.assertEqual(self.run_policy(use, now=later + 60).warnings,
                         ['Claude has used 50% of its weekly quota; resets Tue Dec 29 23:00'])

    def test_slightly_different_reset_is_the_same_period(self):
        self.run_policy(usage(claude_week=60))
        use = {'claude-code': {'week': window(61, WEEK_RESET + 600)}}
        self.assertEqual(self.run_policy(use).warnings, [])

    def test_session_and_week_are_separate(self):
        result = self.run_policy(usage(claude_week=51, claude_session=51))
        self.assertEqual(result.warnings, ['Claude has used 50% of its session quota; resets Mon 16:00',
                                           'Claude has used 50% of its weekly quota; resets Tue 23:00'])

    def test_custom_and_empty_thresholds(self):
        cfg = settings(warn_at_percent=[90])
        self.assertEqual(self.run_policy(usage(claude_week=80), cfg).warnings, [])
        self.assertEqual(len(self.run_policy(usage(claude_week=91), cfg).warnings), 1)
        self.assertEqual(self.run_policy(usage(codex_week=99), settings(warn_at_percent=[]),
                                         state=self.tmp / 'other.json').warnings, [])

    def test_provider_window_names_from_provider_limits(self):
        use = {'claude-code': {'settimana': window(77, WEEK_RESET), 'sessione': window(5, SESSION_RESET)}}
        self.assertEqual(self.run_policy(use).warnings,
                         ['Claude has used 75% of its weekly quota; resets Tue 23:00'])

    def test_invalid_or_expired_readings_are_ignored(self):
        use = {'claude-code': {'week': window(float('nan'), WEEK_RESET), 'session': window(90, NOW - 1)},
               'codex': 'garbage', 7: {}}
        self.assertEqual(self.run_policy(use).warnings, [])


class SharedQuota(V15ACase):
    def test_total_use_counts_and_each_project_warns_once(self):
        other = self.tmp / 'second-project' / 'quota-policy.json'
        use = usage(claude_week=52)  # the provider reports the use of all projects together
        self.assertEqual(len(self.run_policy(use).warnings), 1)
        self.assertEqual(len(self.run_policy(use, state=other).warnings), 1)
        self.assertEqual(self.run_policy(use).warnings, [])
        self.assertEqual(self.run_policy(use, state=other).warnings, [])

    def test_two_agents_on_one_provider_warn_once(self):
        roles = {'coder': 'claude-coder', 'reviewer': 'claude-reviewer'}
        self.assertEqual(len(self.run_policy(usage(claude_week=52), roles=roles).warnings), 1)


class StateFile(V15ACase):
    def test_corrupt_or_unexpected_file_is_tolerated(self):
        self.state.parent.mkdir(parents=True)
        for content in ('{not json', '[]', '{"warned": 5, "asked": [], "choices": {"coder": 1}}',
                        '{"warned": {"claude-code": {"week": {"resets_at": "x"}}}}', '\x00\xff'):
            self.state.write_bytes(content.encode('latin-1'))
            result = self.run_policy(usage(claude_week=52))
            self.assertEqual(len(result.warnings), 1, content)
            self.assertTrue(result.saved)
            self.assertEqual(json.loads(self.state.read_text(encoding='utf-8'))['version'], qp.STATE_VERSION)

    def test_unwritable_state_still_evaluates(self):
        self.state.mkdir(parents=True)  # a directory where the file should be
        result = self.run_policy(usage(claude_week=52))
        self.assertFalse(result.saved)
        self.assertEqual(len(result.warnings), 1)

    def test_old_periods_are_pruned(self):
        self.run_policy(usage(claude_week=60))
        self.run_policy({}, now=WEEK_RESET + qp.STATE_RETENTION + 1)
        self.assertEqual(qp.load_state(self.state)['warned'], {})

    def test_no_lock_file_left(self):
        self.run_policy(usage(claude_week=60))
        self.assertEqual(sorted(p.name for p in self.state.parent.iterdir()), ['quota-policy.json'])

    def test_lock_being_deleted_on_windows_is_retried(self):
        # Windows denies access for a moment while the previous owner deletes the lock file.
        real_open, calls = qp.os.open, []

        def busy_once(*args, **kwargs):
            calls.append(args)
            if len(calls) == 1:
                raise PermissionError(13, 'Access is denied')
            return real_open(*args, **kwargs)

        self.state.parent.mkdir(parents=True)
        lock = qp._StateLock(self.state)
        fake_os = mock.Mock(wraps=qp.os)
        fake_os.name, fake_os.open = 'nt', busy_once
        for flag in ('O_CREAT', 'O_EXCL', 'O_WRONLY'):
            setattr(fake_os, flag, getattr(qp.os, flag))
        with mock.patch.object(qp, 'os', fake_os), lock:
            self.assertTrue(lock.held)
        self.assertEqual(len(calls), 2)
        self.assertFalse(lock.path.exists())

    def test_stale_lock_is_removed(self):
        import os
        self.state.parent.mkdir(parents=True)
        lock = self.state.parent / 'quota-policy.json.lock'
        lock.write_text('123')
        os.utime(lock, (1, 1))
        self.assertEqual(len(self.run_policy(usage(claude_week=52)).warnings), 1)
        self.assertFalse(lock.exists())


if __name__ == '__main__':
    unittest.main()
