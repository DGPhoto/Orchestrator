"""V15A: decisions per role at the stop limit, fallbacks, questions and automatic resume."""
import threading
import unittest

from test_v15a_support import AGENTS, LABELS, NOW, ROLES, SESSION_RESET, TZ, WEEK_RESET, V15ACase, settings, usage, window
from orchestrator.core import quota_policy as qp

STOP = dict(stop_at_percent=90, coder_fallback='claude-coder', reviewer_fallback='codex-spare')


class NoStopLimit(V15ACase):
    def test_3x_configuration_never_blocks(self):
        cfg, errors = qp.parse_settings(None)
        self.assertEqual(errors, [])
        self.assertEqual(cfg, qp.QuotaSettings((50, 75), None, None, None))
        for autonomy in (None, 'autonomous', 'balanced', 'supervised'):
            result = self.run_policy(usage(claude_week=100, codex_week=100, codex_session=100), cfg,
                                     autonomy=autonomy)
            for role, agent in ROLES.items():
                decision = result.decisions[role]
                self.assertEqual((decision.action, decision.use_agent), (qp.CONTINUE, agent))
                self.assertTrue(decision.may_start)

    def test_below_the_limit_continues(self):
        result = self.run_policy(usage(codex_week=89.9), settings(**STOP))
        self.assertEqual(result.decisions['author'].action, qp.CONTINUE)

    def test_no_usage_data_continues(self):
        result = self.run_policy({}, settings(**STOP))
        self.assertEqual({d.action for d in result.decisions.values()}, {qp.CONTINUE})


class Autonomous(V15ACase):
    def test_switches_to_fallback_under_its_limit(self):
        result = self.run_policy(usage(codex_week=91), settings(**STOP), autonomy='autonomous')
        coder = result.decisions['author']
        self.assertEqual((coder.action, coder.use_agent, coder.resume_at), (qp.SWITCH, 'claude-coder', WEEK_RESET))
        self.assertEqual(coder.message, 'Codex has used 91% of its weekly quota (limit 90%); resets Tue 23:00. '
                                        'The author now uses "claude-coder" until then.')
        # coder and reviewer now on the same provider: allowed, with a warning
        self.assertEqual(coder.warnings, ['The author and the reviewer now both use Claude: '
                                          'the review is less independent.'])
        self.assertEqual(result.decisions['reviewer'].action, qp.CONTINUE)

    def test_waits_when_fallback_is_over_its_limit_too(self):
        result = self.run_policy(usage(codex_week=95, claude_week=92), settings(**STOP), autonomy='autonomous')
        for role in ('author', 'reviewer'):
            # reviewer fallback codex-spare shares the blocked codex quota
            decision = result.decisions[role]
            self.assertEqual((decision.action, decision.use_agent, decision.resume_at), (qp.WAIT, None, WEEK_RESET))
            self.assertFalse(decision.may_start)
        self.assertIn('No new work starts with "codex-coder" until then.', result.decisions['author'].message)

    def test_waits_without_fallback(self):
        result = self.run_policy(usage(codex_week=95), settings(stop_at_percent=90), autonomy='autonomous')
        self.assertEqual(result.decisions['author'].action, qp.WAIT)

    def test_fallback_never_takes_the_other_role(self):
        cfg = settings(stop_at_percent=90, coder_fallback='claude-reviewer')
        result = self.run_policy(usage(codex_week=95), cfg, autonomy='autonomous')
        self.assertEqual(result.decisions['author'].action, qp.WAIT)

    def test_both_roles_cannot_switch_to_the_same_agent(self):
        roles = {'coder': 'codex-coder', 'reviewer': 'codex-spare'}
        cfg = settings(stop_at_percent=90, coder_fallback='claude-coder', reviewer_fallback='claude-coder')
        result = self.run_policy(usage(codex_week=95), cfg, roles=roles, autonomy='autonomous')
        self.assertEqual(result.decisions['author'].use_agent, 'claude-coder')
        self.assertEqual(result.decisions['reviewer'].action, qp.WAIT)

    def test_automatic_resume_after_reset(self):
        cfg = settings(**STOP)
        self.run_policy(usage(codex_week=95), cfg, autonomy='autonomous')
        # Same stale reading after the reset time: the window counts as renewed.
        result = self.run_policy(usage(codex_week=95), cfg, autonomy='autonomous', now=WEEK_RESET + 1)
        self.assertEqual((result.decisions['author'].action, result.decisions['author'].use_agent),
                         (qp.CONTINUE, 'codex-coder'))

    def test_session_limit_resumes_at_session_reset(self):
        result = self.run_policy(usage(codex_session=93), settings(stop_at_percent=90), autonomy='autonomous')
        self.assertEqual(result.decisions['author'].resume_at, SESSION_RESET)
        self.assertIn('session quota', result.decisions['author'].message)

    def test_both_windows_over_limit_resume_at_the_later_reset(self):
        result = self.run_policy(usage(codex_session=93, codex_week=91), settings(stop_at_percent=90),
                                 autonomy='autonomous')
        self.assertEqual(result.decisions['author'].resume_at, WEEK_RESET)
        self.assertEqual(result.decisions['author'].windows, ['session', 'week'])


class AskTheUser(V15ACase):
    def ask(self, autonomy='balanced', cfg=None, **use):
        return self.run_policy(usage(**(use or {'codex_week': 92})), cfg or settings(**STOP), autonomy=autonomy)

    def test_question_with_three_options_then_hold(self):
        for autonomy in ('balanced', 'supervised', None):
            with self.subTest(autonomy=autonomy):
                self.state = self.tmp / f'{autonomy}.json'
                coder = self.ask(autonomy).decisions['author']
                self.assertEqual((coder.action, coder.use_agent), (qp.ASK, None))
                self.assertEqual(coder.message, 'Codex has used 92% of its weekly quota (limit 90%); '
                                                'resets Tue 23:00. What should the author do?')
                self.assertEqual(coder.options, [
                    {'id': 'switch', 'label': 'Switch the author to "claude-coder" until the quota resets'},
                    {'id': 'wait', 'label': 'Wait until the quota resets (Tue 23:00)'},
                    {'id': 'raise', 'label': 'Raise the limit for this period'}])
                again = self.ask(autonomy).decisions['author']
                self.assertEqual((again.action, again.use_agent), (qp.HOLD, None))
                self.assertEqual(again.options, coder.options)

    def test_no_switch_option_when_fallback_is_over_its_limit(self):
        coder = self.ask(codex_week=92, claude_week=95).decisions['author']
        self.assertEqual([o['id'] for o in coder.options], ['wait', 'raise'])
        with self.assertRaises(ValueError):
            qp.record_choice(self.state, 'coder', 'switch', now=NOW)

    def test_no_raise_option_when_the_quota_is_used_up(self):
        # Raising to 100% would leave the agent blocked and ask the same question again.
        coder = self.ask(codex_week=100).decisions['author']
        self.assertEqual([o['id'] for o in coder.options], ['switch', 'wait'])

    def test_answer_switch(self):
        self.ask()
        self.assertTrue(qp.record_choice(self.state, 'coder', 'switch', now=NOW + 60))
        coder = self.ask().decisions['author']
        self.assertEqual((coder.action, coder.use_agent), (qp.SWITCH, 'claude-coder'))
        result = self.run_policy(usage(codex_week=92), settings(**STOP), now=WEEK_RESET + 1)
        self.assertEqual(result.decisions['author'].use_agent, 'codex-coder')  # back after the reset
        self.assertEqual(qp.load_state(self.state)['choices'], {})

    def test_answer_wait(self):
        self.ask()
        self.assertTrue(qp.record_choice(self.state, 'coder', 'wait', now=NOW + 60))
        coder = self.ask().decisions['author']
        self.assertEqual((coder.action, coder.resume_at), (qp.WAIT, WEEK_RESET))
        result = self.run_policy(usage(codex_week=92), settings(**STOP), now=WEEK_RESET + 1)
        self.assertEqual(result.decisions['author'].action, qp.CONTINUE)

    def test_answer_raise_for_this_period_only(self):
        self.ask()
        self.assertTrue(qp.record_choice(self.state, 'coder', 'raise', now=NOW + 60, raise_to=95))
        self.assertEqual(self.ask(codex_week=94).decisions['author'].action, qp.CONTINUE)
        self.assertEqual(self.ask(codex_week=96).decisions['author'].action, qp.ASK)  # new limit reached
        # next period: the configured 90% applies again
        nxt = {'codex': {'week': window(91, WEEK_RESET + 7 * 86400)}}
        result = self.run_policy(nxt, settings(**STOP), now=WEEK_RESET + 60)
        self.assertEqual(result.decisions['author'].action, qp.ASK)

    def test_raise_covers_each_blocking_window(self):
        self.ask(codex_week=92, codex_session=95)
        self.assertTrue(qp.record_choice(self.state, 'coder', 'raise', now=NOW + 60))
        self.assertEqual(self.ask(codex_week=92, codex_session=95).decisions['author'].action, qp.CONTINUE)

    def test_answer_after_reset_is_obsolete(self):
        self.ask()
        self.assertFalse(qp.record_choice(self.state, 'coder', 'wait', now=WEEK_RESET + 1))
        self.assertFalse(qp.record_choice(self.state, 'reviewer', 'wait', now=NOW))  # nothing asked
        with self.assertRaises(ValueError):
            qp.record_choice(self.state, 'coder', 'later', now=NOW)

    def test_question_closes_when_the_quota_resets(self):
        self.ask()
        self.run_policy(usage(codex_week=92), settings(**STOP), now=WEEK_RESET + 1)
        self.assertEqual(qp.load_state(self.state)['asked'], {})

    def test_new_period_asks_again(self):
        self.ask()
        self.assertEqual(self.ask().decisions['author'].action, qp.HOLD)
        nxt = {'codex': {'week': window(91, WEEK_RESET + 7 * 86400)}}
        self.assertEqual(self.run_policy(nxt, settings(**STOP), now=WEEK_RESET + 60).decisions['author'].action, qp.ASK)

    def test_answer_survives_a_concurrent_evaluation(self):
        self.ask()
        errors = []

        def engine():
            try:
                for i in range(30):
                    self.run_policy(usage(codex_week=92), settings(**STOP), now=NOW + i)
            except Exception as ex:  # pragma: no cover - reported below
                errors.append(ex)

        worker = threading.Thread(target=engine)
        worker.start()
        self.assertTrue(qp.record_choice(self.state, 'coder', 'wait', now=NOW + 5))
        worker.join()
        self.assertEqual(errors, [])
        self.assertEqual(qp.load_state(self.state)['choices']['author']['choice'], 'wait')
        self.assertEqual(self.ask().decisions['author'].action, qp.WAIT)

    def test_old_state_without_choices_is_read(self):
        self.state.parent.mkdir(parents=True)
        self.state.write_text('{"warned": {}}', encoding='utf-8')
        self.assertEqual(self.ask().decisions['author'].action, qp.ASK)


class Settings(unittest.TestCase):
    def test_invalid_values_are_reported_and_replaced(self):
        cfg, errors = qp.parse_settings({'warn_at_percent': [50, 'x'], 'stop_at_percent': 0,
                                         'coder_fallback': 3, 'reviewer_fallback': ''})
        self.assertEqual(cfg, qp.QuotaSettings())
        self.assertEqual(len(errors), 4)
        self.assertEqual(qp.parse_settings([])[1], ['quota: expected a section with settings'])
        self.assertEqual(qp.parse_settings({'warn_at_percent': [75, 50, 75]})[0].warn_at_percent, (50, 75))
        self.assertEqual(qp.parse_settings({'stop_at_percent': True})[0].stop_at_percent, None)

    def test_role_rules(self):
        cfg = settings(**STOP)
        self.assertEqual(qp.check_roles(ROLES, AGENTS, cfg, LABELS), ([], [
            'If the author switches to "claude-coder", the author and the reviewer both use Claude: '
            'the review is less independent.',
            'If the reviewer switches to "codex-spare", the author and the reviewer both use Codex: '
            'the review is less independent.']))
        errors, warnings = qp.check_roles({'coder': 'claude-coder', 'reviewer': 'claude-reviewer'},
                                          AGENTS, settings(), LABELS)
        self.assertEqual((errors, warnings), ([], ['The author and the reviewer both use Claude: '
                                                   'the review is less independent.']))
        errors, _ = qp.check_roles({'coder': 'codex-coder', 'reviewer': 'codex-coder'}, AGENTS, settings())
        self.assertEqual(errors, ['The author and the reviewer must be two different AI agents.'])
        for bad in ({'coder_fallback': 'ghost'}, {'coder_fallback': 'codex-coder'},
                    {'coder_fallback': 'claude-reviewer'},
                    {'coder_fallback': 'claude-coder', 'reviewer_fallback': 'claude-coder'}):
            errors, _ = qp.check_roles(ROLES, AGENTS, settings(**bad))
            self.assertTrue(errors, bad)

    def test_provider_labels(self):
        self.assertEqual(qp.provider_label('claude-code', LABELS), 'Claude')
        self.assertEqual(qp.provider_label('codex:work', LABELS), 'Codex')
        self.assertEqual(qp.provider_label('codex:work', {**LABELS, 'codex:work': 'Codex (work)'}), 'Codex (work)')
        self.assertEqual(qp.provider_label('other-ai:x', LABELS), 'other-ai')
        self.assertEqual(qp.provider_label('codex'), 'codex')  # the core knows no provider by name


if __name__ == '__main__':
    unittest.main()
