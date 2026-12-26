"""V15A: missing readings, answers matching the options shown, unreadable or damaged state."""
import json
import unittest
from pathlib import Path
from unittest import mock

from test_v15a_support import NOW, ROLES, SESSION_RESET, WEEK_RESET, V15ACase, settings, usage, window
from orchestrator.core import quota_policy as qp

STOP = dict(stop_at_percent=90, coder_fallback='claude-coder')
# What provider_limits.read_limits can give after a timeout, or when one window is missing.
MISSING = {'no provider': {}, 'empty provider': {'codex': {}},
           'only the session': {'codex': {'sessione': window(5, SESSION_RESET)}}}


class MissingReading(V15ACase):
    def coder(self, use, **kwargs):
        return self.run_policy(use, settings(**STOP), **kwargs).decisions['author']

    def test_open_question_stays_open_and_can_be_answered(self):
        for name, use in MISSING.items():
            with self.subTest(name):
                self.state = self.tmp / f'{name}.json'
                self.assertEqual(self.coder(usage(codex_week=92)).action, qp.ASK)
                held = self.coder(use, now=NOW + 60)
                self.assertEqual((held.action, held.use_agent, held.resume_at), (qp.HOLD, None, WEEK_RESET))
                self.assertTrue(qp.record_choice(self.state, 'coder', 'wait', now=NOW + 90))
                self.assertEqual(self.coder(usage(codex_week=92), now=NOW + 120).action, qp.WAIT)

    def test_answers_stay_in_force(self):
        for choice, expected in (('wait', (qp.WAIT, None)), ('switch', (qp.SWITCH, 'claude-coder'))):
            for name, use in MISSING.items():
                with self.subTest(name, choice=choice):
                    self.state = self.tmp / f'{choice} {name}.json'
                    self.coder(usage(codex_week=92))
                    qp.record_choice(self.state, 'coder', choice, now=NOW)
                    decision = self.coder(use, now=NOW + 60)
                    self.assertEqual((decision.action, decision.use_agent), expected)

    def test_autonomous_stays_on_the_fallback(self):
        for name, use in MISSING.items():
            with self.subTest(name):
                self.state = self.tmp / f'{name}.json'
                for reading in (usage(codex_week=92), use, usage(codex_week=92)):
                    self.assertEqual(self.coder(reading, autonomy='autonomous').use_agent, 'claude-coder')

    def test_fallback_known_over_its_limit_is_not_used(self):
        self.coder(usage(codex_week=92, claude_week=95), autonomy='autonomous')
        self.assertEqual(self.coder({}, autonomy='autonomous').action, qp.WAIT)

    def test_block_ends_at_the_reset_or_with_a_reading_below_the_limit(self):
        self.coder(usage(codex_week=92))
        self.assertEqual(self.coder({}, now=WEEK_RESET + 1).action, qp.CONTINUE)
        self.state = self.tmp / 'second.json'
        self.coder(usage(codex_week=92))
        self.assertEqual(self.coder(usage(codex_week=3)).action, qp.CONTINUE)
        self.assertEqual(qp.load_state(self.state)['asked'], {})
        self.assertEqual(self.coder({}).action, qp.CONTINUE)

    def test_removed_limit_ends_the_block(self):
        self.coder(usage(codex_week=92))
        self.assertEqual(self.run_policy({}, settings()).decisions['author'].action, qp.CONTINUE)


class AnswerMatchesOptions(V15ACase):
    def test_fallback_available_later_can_be_chosen(self):
        cfg = settings(**STOP)
        first = self.run_policy(usage(codex_week=92, claude_session=95), cfg).decisions['author']
        self.assertEqual([o['id'] for o in first.options], ['wait', 'raise'])
        later = SESSION_RESET + 60
        held = self.run_policy(usage(codex_week=92), cfg, now=later).decisions['author']
        self.assertEqual((held.action, held.options[0]['id']), (qp.HOLD, 'switch'))
        self.assertTrue(qp.record_choice(self.state, 'coder', 'switch', now=later))
        self.assertEqual(self.run_policy(usage(codex_week=92), cfg, now=later).decisions['author'].use_agent,
                         'claude-coder')

    def test_fallback_changed_in_the_configuration(self):
        roles = {'coder': 'codex-coder', 'reviewer': 'codex-spare'}
        self.run_policy(usage(codex_week=92), settings(**STOP), roles=roles)
        cfg = settings(stop_at_percent=90, coder_fallback='claude-reviewer')
        held = self.run_policy(usage(codex_week=92), cfg, roles=roles).decisions['author']
        self.assertIn('"claude-reviewer"', held.options[0]['label'])
        qp.record_choice(self.state, 'coder', 'switch', now=NOW)
        self.assertEqual(self.run_policy(usage(codex_week=92), cfg, roles=roles).decisions['author'].use_agent,
                         'claude-reviewer')

    def test_raise_covers_a_window_blocked_after_the_question(self):
        cfg = settings(**STOP)
        self.run_policy(usage(codex_week=92), cfg)
        both = usage(codex_week=92, codex_session=95)
        self.assertEqual(self.run_policy(both, cfg).decisions['author'].action, qp.HOLD)
        qp.record_choice(self.state, 'coder', 'raise', now=NOW)
        self.assertEqual(self.run_policy(both, cfg).decisions['author'].action, qp.CONTINUE)

    def test_raise_must_exceed_the_use_and_leaves_the_question_open(self):
        self.run_policy(usage(codex_week=92), settings(**STOP))
        for value in (50, 92):
            with self.assertRaisesRegex(ValueError, r'already used \(92%\)'):
                qp.record_choice(self.state, 'coder', 'raise', now=NOW, raise_to=value)
        self.assertTrue(qp.record_choice(self.state, 'coder', 'raise', now=NOW, raise_to=95))
        # A higher limit configured afterwards is not lowered by the older answer.
        cfg = settings(stop_at_percent=98)
        self.assertEqual(self.run_policy(usage(codex_week=96), cfg).decisions['author'].action, qp.CONTINUE)

    def test_answer_belongs_to_the_provider_it_was_given_for(self):
        self.run_policy(usage(codex_week=92), settings(**STOP))
        qp.record_choice(self.state, 'coder', 'wait', now=NOW)
        roles = {**ROLES, 'author': 'claude-coder'}
        result = self.run_policy(usage(codex_week=92, claude_week=93), settings(**STOP), roles=roles)
        self.assertEqual(result.decisions['author'].action, qp.ASK)


class UnreadableState(V15ACase):
    def setUp(self):
        super().setUp()
        self.run_policy(usage(codex_week=92), settings(**STOP))
        qp.record_choice(self.state, 'coder', 'wait', now=NOW)
        self.run_policy(usage(codex_week=92, claude_week=95), settings(**STOP))   # opens the reviewer's question
        self.before = self.state.read_bytes()

    def denied(self, times):
        """The first `times` reads of the state file are refused, as Windows can do."""
        real, left = Path.read_text, [times]

        def read_text(path, *args, **kwargs):
            if path == self.state and left[0] > 0:
                left[0] -= 1
                raise PermissionError(13, 'Access is denied')
            return real(path, *args, **kwargs)

        for patch in (mock.patch.object(Path, 'read_text', read_text), mock.patch.object(qp.time, 'sleep')):
            patch.start()
            self.addCleanup(patch.stop)

    def test_momentary_error_is_retried(self):
        self.denied(2)
        result = self.run_policy(usage(codex_week=92), settings(**STOP))
        self.assertEqual(result.decisions['author'].action, qp.WAIT)
        self.assertEqual((result.saved, result.state_read), (True, True))

    def test_lasting_error_never_overwrites_the_answers(self):
        self.denied(1000)
        result = self.run_policy(usage(codex_week=92), settings(**STOP))
        self.assertEqual(self.state.read_bytes(), self.before)
        self.assertEqual((result.saved, result.state_read), (False, False))
        self.assertFalse(result.decisions['author'].may_start)
        with self.assertRaises(OSError):
            qp.record_choice(self.state, 'reviewer', 'wait', now=NOW)
        self.assertEqual(self.state.read_bytes(), self.before)


class DamagedState(V15ACase):
    def test_absurd_values_are_dropped(self):
        self.state.parent.mkdir(parents=True)
        huge = 10 ** 400
        for reset in (huge, 1e300, -5, float('nan')):
            pools = {'codex': {'week': {'resets_at': reset, 'thresholds': [huge], 'limit': huge, 'used_percent': 95}}}
            question = {'coder': {'provider': 'codex', 'until': reset, 'windows': {'week': reset},
                                  'choice': 'wait', 'at': huge}}
            content = {'warned': pools, 'raised': pools, 'readings': pools, 'asked': question, 'choices': question}
            with self.subTest(reset=str(reset)[:8]):
                self.state.write_text(json.dumps(content), encoding='utf-8')
                result = self.run_policy({}, settings(**STOP))
                self.assertTrue(result.saved)
                self.assertEqual(result.decisions['author'].action, qp.CONTINUE)
                self.assertEqual(json.loads(self.state.read_text(encoding='utf-8')), qp.empty_state())

    def test_unwritable_text_and_deep_nesting(self):
        self.state.parent.mkdir(parents=True)
        entry = {'week': {'resets_at': WEEK_RESET, 'used_percent': 95, 'thresholds': [50]}}
        lone = json.dumps({'warned': {'\ud800': entry}, 'readings': {'\ud800': entry}})
        for content in (lone, '[' * 200000):
            self.state.write_text(content, encoding='utf-8')
            self.assertTrue(self.run_policy({}, settings(**STOP)).saved)
            self.assertEqual(json.loads(self.state.read_text(encoding='utf-8')), qp.empty_state())

    def test_huge_usage_numbers_are_ignored(self):
        use = {'codex': {'week': window(10 ** 400, WEEK_RESET), 'session': window(95, 10 ** 400)}}
        self.assertEqual(self.run_policy(use, settings(**STOP)).decisions['author'].action, qp.CONTINUE)


if __name__ == '__main__':
    unittest.main()
