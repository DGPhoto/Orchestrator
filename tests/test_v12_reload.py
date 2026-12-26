"""V12: agents, roles, governance and the other settings change between two tasks, without a restart."""
import threading
from unittest.mock import patch

import test_v23_conflicts as conflicts
from helpers import Env, agent, git, read_json, write_json
from orchestrator.core.config import ConfigError, ProjectConfig
from orchestrator.core.eventlog import read_events
from orchestrator.core.questions import OPEN, WITHDRAWN
from orchestrator.core.service import Job
from orchestrator.core.services import AVAILABLE, DISABLED, REQUIRES_HUMAN, WAITING_QUOTA
from orchestrator.core.state import DONE, READY, WAITING_SERVICE
from orchestrator.core.storage import GIT_EMAIL


class Reload(Env):
    def setUp(self):
        super().setUp()
        self.path = self.instance / 'project.json'

    def events(self, name):
        return [e for e in read_events(self.instance / 'logs') if e['event'] == name]

    def activity(self):
        return (self.instance / 'logs' / 'activity.log').read_text(encoding='utf-8')

    def edit(self, change=None, **over):
        data = self.project(**over)
        if change:
            change(data)
        write_json(self.path, data)
        return data

    def reload(self, svc, change=None, **over):
        """One turn of the engine after an edit, without starting any step."""
        data = self.edit(change, **over)
        with patch.object(svc, 'dispatch'):
            svc.tick()
        return data

    def swap(self, data):
        data['roles'].update(coder='beta', reviewer='alpha')

    def replace_alpha(self, data):
        data['agents']['gamma'] = agent(name='Gamma')
        del data['agents']['alpha']
        data['roles']['coder'] = 'gamma'

    def who(self, event):
        return [e['agent'] for e in self.events(event)]


class Adopted(Reload):
    def test_every_agent_field(self):
        svc = self.service()
        old = svc.adapter('alpha')
        (self.instance / 'coder.md').write_text('MY INSTRUCTIONS {{task_id}}', encoding='utf-8')

        def change(d):
            d['agents']['alpha'].update(instructions={'code': 'coder.md'}, capabilities=['code'], timeout_seconds=7,
                                        git_identity={'name': 'New Name', 'email': GIT_EMAIL})
            d['agents']['alpha']['quota']['alarm_after_hours'] = 1
        self.reload(svc, change)
        self.assertEqual(self.events('config_reload_rejected'), [])
        changes = self.events('config_reloaded')[0]['data']['changes']
        for field in ('capabilities', 'git_identity', 'instructions', 'quota', 'timeout_seconds'):
            self.assertIn(f'agents.alpha.{field}', changes)
        self.assertIsNot(svc.adapter('alpha'), old)
        self.run_ticks(svc, 6)
        self.assertEqual(self.tstate(svc, 'T1')['status'], DONE)
        self.assertIn('MY INSTRUCTIONS T1', self.prompts('code')[0])
        self.assertEqual(git(self.root, '--git-dir', str(self.remote), 'log', '-1', '--format=%an', 'dev'), 'New Name')

    def test_agent_added_and_removed(self):
        svc = self.service()
        self.reload(svc, self.replace_alpha)
        self.assertEqual(sorted(svc.config.agents), ['beta', 'gamma'])
        self.assertIs(svc.pipeline.cfg, svc.config)
        changes = self.events('config_reloaded')[0]['data']['changes']
        for text in ('agents.alpha: removed', 'agents.gamma: added', 'roles.author: alpha -> gamma'):
            self.assertIn(text, changes)
        self.run_ticks(svc, 6)
        self.assertEqual(self.tstate(svc, 'T1')['status'], DONE)
        self.assertEqual(self.who('develop_start'), ['gamma'])

    def test_other_settings(self):
        svc = self.service()

        def change(d):
            d['project']['name'] = 'New name'
            d.update(limits={'reviews': 9}, develop={'stall_limit': 5}, review={'max_fix_rounds': 8},
                     logging={'level': 'WARN'}, autonomy='supervised')
            d['monitoring']['report_every_seconds'] = 3
        self.reload(svc, change)
        self.assertEqual(self.events('config_reload_rejected'), [])
        self.assertEqual(svc.limits()['reviews'], 9)
        self.assertEqual(svc.config.data['develop']['stall_limit'], 5)
        self.assertEqual(svc.log.min_level, 30)
        self.assertEqual(svc.svc['project_name'], 'New name')
        self.assertEqual(svc.missing_approvals(svc.task('T1'), 'start'), ['START'])

    def test_live_loop_interval(self):
        svc = self.service()
        waits = []

        def sleep(seconds):
            waits.append(seconds)
            if len(waits) == 1:
                self.edit(lambda d: d['monitoring'].update(loop_seconds=9))
            else:
                svc.stopping = True
        with patch.object(svc, 'dispatch'), patch.object(svc.clock, 'sleep', sleep):
            svc.run_forever()
        self.assertEqual(waits, [0, 9])

    def test_governance(self):
        svc = self.service()

        def change(d):
            d['governance']['humans'] = {'ann': {'roles': ['operator', 'lead']}}
            d['governance'].update(plan_approvers=['lead'], default_human='ann',
                                   question_routing={'default': 'lead'})
        q, _ = svc.questions.ask(task='T1', recipient='technical_lead', problem='x')
        self.reload(svc, change)
        self.assertFalse(self.control(svc, 'pause', who='op')['ok'])
        self.assertTrue(self.control(svc, 'pause', who='ann')['ok'])
        self.assertTrue(svc.config.can_approve_plan('ann'))
        self.assertEqual(svc.svc['default_human'], 'ann')
        # Nobody has the role of the open question any more: it goes to the role now in charge.
        self.assertEqual(svc.questions.get(q['id'])['recipient'], 'lead')


class HandOver(Reload):
    def test_waiting_step_goes_to_the_new_agent(self):
        self.set_scenario({'code': [{'exit': 1, 'stderr': 'not logged in'},
                                    {'write': {'src/a.txt': 'A'}, 'status': 'DONE'}],
                           'review': [{'verdict': 'APPROVED'}]})
        svc = self.service()
        self.run_ticks(svc, 2)
        question = svc.questions.items(OPEN)[0]
        self.assertEqual(question['service'], 'alpha')
        self.assertEqual(self.tstate(svc, 'T1')['status'], WAITING_SERVICE)
        self.reload(svc, self.replace_alpha)
        self.assertEqual(self.tstate(svc, 'T1')['status'], READY)
        self.assertNotIn('waiting_reason', self.tstate(svc, 'T1'))
        self.assertEqual(svc.questions.get(question['id'])['status'], WITHDRAWN)
        self.assertNotIn('alpha', svc.services.data)
        self.run_ticks(svc, 6)
        self.assertEqual(self.tstate(svc, 'T1')['status'], DONE)
        self.assertEqual(self.who('develop_start'), ['alpha', 'gamma'])
        self.assertFalse(svc.svc['degraded'])

    def test_quota_wait_does_not_follow_the_role(self):
        self.set_scenario({'code': [{'exit': 1, 'stderr': 'usage limit'},
                                    {'write': {'src/a.txt': 'A'}, 'status': 'DONE'}],
                           'review': [{'verdict': 'APPROVED'}]})
        svc = self.service()
        self.run_ticks(svc, 2)
        self.assertEqual(svc.services.get('alpha')['status'], WAITING_QUOTA)

        def change(d):  # alpha stays in the list, without a role
            d['agents']['gamma'] = agent(name='Gamma')
            d['roles']['coder'] = 'gamma'
        self.edit(change)
        self.run_ticks(svc, 6)
        self.assertEqual(self.tstate(svc, 'T1')['status'], DONE)
        self.assertEqual(svc.services.get('alpha')['status'], WAITING_QUOTA)  # still true
        self.assertEqual(svc.svc['status'], 'WAITING_TASKS')

    def test_agent_removed_while_stopped(self):
        svc = self.service()
        svc.services.requires_human('alpha', 'auth')
        q, _ = svc.questions.ask(task=None, recipient='technical_lead', problem='x', kind='service')
        q['service'] = 'alpha'
        svc.questions.save()
        svc.shutdown()
        self.edit(self.replace_alpha)
        svc = self.service(approve=False)
        self.assertEqual(svc.questions.get(q['id'])['status'], WITHDRAWN)
        self.assertNotIn('alpha', svc.services.data)

    def test_other_program_with_the_same_name(self):
        svc = self.service()
        svc.services.requires_human('alpha', 'auth')
        svc.services.set_enabled('beta', False, 'op')

        def change(d):
            for aid in ('alpha', 'beta'):
                d['agents'][aid]['adapter'] = 'codex'
        self.reload(svc, change)
        self.assertEqual(svc.services.get('alpha')['status'], AVAILABLE)
        self.assertEqual(svc.services.get('beta')['status'], DISABLED)  # a decision of the operator

    def test_same_program_keeps_its_open_question(self):
        svc = self.service()
        svc.services.requires_human('alpha', 'auth')
        self.reload(svc, lambda d: d['agents']['alpha'].update(timeout_seconds=9))
        self.assertEqual(svc.services.get('alpha')['status'], REQUIRES_HUMAN)

    def test_unclear_reply_of_the_old_agent(self):
        self.set_scenario({'code': [{'write': {'src/a.txt': 'A'}, 'text': 'nothing clear'},
                                    {'write': {'src/a.txt': 'B'}, 'status': 'DONE'}],
                           'review': [{'verdict': 'APPROVED'}]})
        svc = self.service()
        svc.tick()
        self.assertIn('protocol_recovery', self.tstate(svc, 'T1'))
        (self.instance / 'gamma.md').write_text('GAMMA {{notices}}', encoding='utf-8')

        def change(d):
            self.replace_alpha(d)
            d['agents']['gamma']['instructions'] = {'code': 'gamma.md'}
        self.edit(change)
        self.run_ticks(svc, 6)
        self.assertEqual(self.tstate(svc, 'T1')['status'], DONE)
        self.assertEqual(svc.questions.items(OPEN), [])


class Independence(Reload):
    def test_swapped_roles_never_review_their_own_work(self):
        self.set_scenario({'code': [{'write': {'src/a.txt': 'A'}, 'status': 'DONE'},
                                    {'write': {'src/a.txt': 'B'}, 'status': 'DONE'}],
                           'review': [{'verdict': 'CHANGES_REQUIRED'}, {'verdict': 'APPROVED'}]})
        svc = self.service()
        svc.tick()  # alpha writes
        self.edit(self.swap)
        self.run_ticks(svc, 8)
        self.assertEqual(self.tstate(svc, 'T1')['status'], DONE)
        self.assertEqual(self.who('develop_start'), ['alpha', 'beta'])
        self.assertEqual(self.who('review_start'), ['beta', 'alpha'])
        steps = [e['agent'] for e in self.events('step_start') if e['data']['step'] == 'review']
        self.assertEqual(steps, ['beta', 'alpha'])  # limits and sessions are counted for the same agent
        authors = git(self.root, '--git-dir', str(self.remote), 'log', '-2', '--format=%an', 'dev').split()
        self.assertEqual(authors, ['Beta', 'Alpha'])

    def test_new_coder_that_cannot_review_looks_at_the_work_first(self):
        self.set_scenario({'code': [{'write': {'src/a.txt': 'A'}, 'status': 'DONE'}, {'status': 'DONE'}],
                           'review': [{'verdict': 'APPROVED'}]})
        svc = self.service()
        svc.tick()

        def change(d):
            self.swap(d)
            d['agents']['beta']['capabilities'] = ['code']
        self.edit(change)
        self.run_ticks(svc, 10)
        self.assertEqual(self.tstate(svc, 'T1')['status'], DONE)
        self.assertEqual(self.who('develop_start'), ['alpha', 'beta'])
        self.assertEqual(self.who('review_start'), ['alpha'])

    def test_work_saved_by_an_earlier_version(self):
        svc = self.service()
        self.run_ticks(svc, 2)
        t = self.tstate(svc, 'T1')
        t.pop('developed_by')
        svc.store.save_task(t)
        svc.shutdown()
        svc = self.service(approve=False)
        self.reload(svc, self.swap)
        self.assertEqual(self.tstate(svc, 'T1')['developed_by'], 'alpha')

    def test_gate_is_kept_only_with_the_same_mandate(self):
        for new_instructions in (False, True):
            with self.subTest(new_instructions=new_instructions):
                self.set_scenario({'code': [{'write': {'src/a.txt': 'A'}, 'status': 'DONE'}],
                                   'review': [{'verdict': 'APPROVED'}]})
                svc = self.service()
                self.run_ticks(svc, 3)
                svc.reap()
                self.assertEqual(self.tstate(svc, 'T1')['step'], 'integrate')
                (self.instance / 'review.md').write_text('STRICT {{verdicts}}', encoding='utf-8')

                def change(d):
                    self.replace_alpha(d)
                    if new_instructions:
                        d['agents']['beta']['instructions'] = {'review': 'review.md'}
                self.edit(change)
                svc.tick()
                svc.reap()
                t = self.tstate(svc, 'T1')
                self.assertEqual(t['status'] == DONE, not new_instructions)
                self.assertEqual(t['step'], 'develop' if new_instructions else None)
                svc.shutdown()
                self.tearDownInstance()

    def tearDownInstance(self):
        self.doCleanups()
        self.setUp()


class Crash(BaseException):
    """The engine dies: nothing is saved after this point."""


class InterruptedTurn(Reload):
    """alpha writes, the roles are swapped, beta is sent back to correct and its turn ends early with the files
    written. Then beta finds the work complete: the change is of beta, whatever ended the turn."""

    def start(self, second, third=None):
        self.set_scenario({'code': [{'write': {'src/a.txt': 'A'}, 'status': 'DONE'}, second, third or {'status': 'DONE'}],
                           'review': [{'verdict': 'CHANGES_REQUIRED'}, {'verdict': 'APPROVED'}]})
        svc = self.service()
        svc.tick()
        self.edit(self.swap)
        self.run_ticks(svc, 2)  # checks, then beta reviews the work of alpha
        svc.reap()
        self.assertEqual(self.who('review_start'), ['beta'])
        self.assertEqual(self.tstate(svc, 'T1')['step'], 'develop')
        self.assertEqual(self.tstate(svc, 'T1')['developed_by'], 'alpha')
        return svc

    def check(self, svc):
        self.run_ticks(svc, 8)
        t = self.tstate(svc, 'T1')
        self.assertEqual(t['status'], DONE)
        self.assertNotIn('coder_turn', t)
        self.assertEqual(self.who('develop_start'), ['alpha', 'beta', 'beta'])
        self.assertEqual(self.who('review_start'), ['beta', 'alpha'])
        authors = git(self.root, '--git-dir', str(self.remote), 'log', '-2', '--format=%an', 'dev').split()
        self.assertEqual(authors, ['Beta', 'Alpha'])

    def coder_turn(self, svc, effect):
        """One turn: the coder really runs and writes, then ``effect`` decides how the turn ends."""
        original = svc.pipeline.run_agent

        def run_agent(agent_id, mode, *args):
            res = original(agent_id, mode, *args)
            return effect(res) if mode == 'code' else res
        with patch.object(svc.pipeline, 'run_agent', run_agent):
            svc.tick()
            svc.reap()

    def ended(self, kind):
        def effect(res):
            res.kind = kind
            return res
        return effect

    def crash(self, svc):
        def effect(res):
            raise Crash
        with self.assertRaises(Crash):
            self.coder_turn(svc, effect)
        svc.release()

    def test_usage_limit(self):
        svc = self.start({'write': {'src/a.txt': 'B'}, 'exit': 1, 'stderr': 'usage limit'})
        svc.tick()
        svc.reap()
        self.assertEqual(self.tstate(svc, 'T1')['status'], WAITING_SERVICE)
        self.clock.advance(3600)
        self.check(svc)

    def test_ordinary_error(self):
        self.check(self.start({'write': {'src/a.txt': 'B'}, 'exit': 1, 'stderr': 'boom'}))

    def test_out_of_time(self):
        svc = self.start({'write': {'src/a.txt': 'B'}, 'status': 'DONE'})
        self.coder_turn(svc, self.ended('timeout'))
        self.assertEqual(self.tstate(svc, 'T1')['developed_by'], 'beta')
        self.check(svc)

    def test_stop_then_restart(self):
        svc = self.start({'write': {'src/a.txt': 'B'}, 'status': 'DONE'})

        def stop(res):
            svc.jobs['T1'].cancel.set()  # as with a real STOP: no Git command can run any more in this step
            return self.ended('cancelled')(res)
        self.coder_turn(svc, stop)
        self.assertEqual(len(self.events('interrupted')), 1)
        svc.shutdown()
        self.check(self.service(approve=False))

    def test_crash_of_the_engine(self):
        svc = self.start({'write': {'src/a.txt': 'B'}, 'status': 'DONE'})
        self.crash(svc)
        svc = self.service(approve=False)
        self.assertEqual(len(self.events('recovered')), 1)
        self.check(svc)

    def test_crash_keeps_the_request_of_the_operator(self):
        svc = self.start({'write': {'src/a.txt': 'B'}, 'status': 'DONE'})
        self.assertTrue(svc.cmd_redevelop('T1', 'USE BLUE', 'op')['ok'])
        self.crash(svc)
        self.check(self.service(approve=False))
        self.assertIn('USE BLUE', self.prompts('code')[2])

    def test_files_outside_the_task_do_not_make_an_author(self):
        svc = self.start({'write': {'other.txt': 'X'}, 'exit': 1, 'stderr': 'boom'},
                         {'write': {'other.txt': 'X'}, 'status': 'CANDIDATE'})
        self.run_ticks(svc, 2)
        svc.reap()
        self.assertEqual(self.who('develop_start'), ['alpha', 'beta', 'beta'])
        self.assertEqual(self.tstate(svc, 'T1')['developed_by'], 'alpha')

    def test_change_undone_belongs_to_the_author_of_the_commit(self):
        svc = self.start({'write': {'src/a.txt': 'B'}, 'exit': 1, 'stderr': 'boom'},
                         {'write': {'src/a.txt': 'A'}, 'status': 'CANDIDATE'})
        self.run_ticks(svc, 2)
        svc.reap()
        self.assertEqual(self.who('develop_start'), ['alpha', 'beta', 'beta'])
        self.assertEqual(self.tstate(svc, 'T1')['developed_by'], 'alpha')

    def test_altered_git_settings(self):
        svc = self.start({'write': {'src/a.txt': 'B'}, 'status': 'DONE'})
        config = svc.pipeline.repo_dir('T1') / '.git' / 'config'
        saved = config.read_bytes()

        def alter(res):
            config.write_bytes(saved + b'\n[user]\n\tname = x\n')
            return self.ended('timeout')(res)
        self.coder_turn(svc, alter)
        t = self.tstate(svc, 'T1')
        self.assertEqual(t['status'], 'BLOCKED_TECHNICAL')
        self.assertEqual(t['coder_turn']['agent'], 'beta')  # still open: closed when the clone is good again
        config.write_bytes(saved)
        question = svc.questions.items(OPEN)[0]
        self.assertTrue(self.control(svc, 'answer', question=question['id'], text='repaired')['ok'])
        self.check(svc)


class ConflictTurn(Reload, conflicts.Conflict):
    def test_merge_commit_and_review_follow_the_author(self):
        svc = self.ready({**conflicts.BOTH, 'exit': 1, 'stderr': 'boom'}, {'status': 'DONE'})
        self.reload(svc, self.swap)
        self.until(svc, lambda: self.who('develop_start')[-1] == 'beta')  # beta combines the changes, then fails
        self.assertIn('conflict_journal', self.tstate(svc, 'T1'))
        self.reload(svc)  # alpha is the coder again, and finds the conflict solved
        self.finish(svc)
        t = self.tstate(svc, 'T1')
        self.assertEqual(t['developed_by'], 'beta')
        self.assertEqual(self.who('develop_start')[-2:], ['beta', 'alpha'])
        self.assertEqual(git(self.repo(svc), 'log', '-1', '--format=%an', t['integrated_sha']), 'Beta')
        self.assertEqual(self.who('review_start')[-1], 'alpha')


class Refused(Reload):
    def refused(self, svc, change, *texts):
        before, count = svc.config, len(self.events('config_reload_rejected'))
        self.reload(svc, change)
        with patch.object(svc, 'dispatch') as dispatch:
            svc.tick()
            dispatch.assert_called_once()  # the engine goes on
        self.assertIs(svc.config, before)
        events = self.events('config_reload_rejected')
        self.assertEqual(len(events), count + 1)
        for text in texts:
            self.assertIn(text, events[-1]['message'])
        return events[-1]

    def test_restart_needed(self):
        svc = self.service()
        for field, change in (
                ('project.id', lambda d: d['project'].update(id='other')),
                ('repositories', lambda d: d['repositories']['app']['integration_branches'].update(other={})),
                ('storage', lambda d: d.update(storage={'mode': 'github', 'project_dir': 'x'}))):
            with self.subTest(field=field):
                def both(d):
                    self.swap(d)  # a good change in the same file is not applied by halves
                    change(d)
                event = self.refused(svc, both, field, 'only with a restart', 'ork stop', 'ork start')
                self.assertEqual(event['data']['restart'], [field])
                line = self.activity().splitlines()[-1]
                for text in ('ERROR', field + ' (', 'ork stop', 'ork start'):
                    self.assertIn(text, line)

    def test_storage(self):
        def config(**storage):
            return ProjectConfig(self.project(storage={'mode': 'github', 'project_dir': 'x', **storage}), self.instance)
        self.assertEqual(config().reload_changes(config(ignore=['*.log'], scan_seconds=9)),
                         ['storage.ignore', 'storage.scan_seconds'])
        with self.assertRaisesRegex(ConfigError, r'storage\.project_dir \('):
            config().reload_changes(config(project_dir='y'))

    def test_same_agent_for_both_roles(self):
        self.refused(self.service(), lambda d: d['roles'].update(reviewer='alpha'), 'must be two different agents')
        self.assertIn('The new settings have a problem and were not applied.', self.activity())

    def test_invalid_values(self):
        svc = self.service()
        for text, change in (
                ('roles.author', lambda d: d['agents'].pop('alpha')),
                ('capabilities', lambda d: d['agents']['alpha'].update(capabilities='code')),
                ('git_identity', lambda d: d['agents']['alpha'].update(git_identity={'name': 'X'})),
                ('nope', lambda d: d['agents']['alpha'].update(adapter='nope')),
                ('limits.reviews', lambda d: d.update(limits={'reviews': 'many'})),
                ('monitoring.report_every_seconds', lambda d: d['monitoring'].update(report_every_seconds='x')),
                ('operator_roles', lambda d: d['governance'].update(humans={'po': {'roles': ['product_owner']}})),
                ('default_human', lambda d: d['governance'].update(default_human='nobody'))):
            with self.subTest(text=text):
                event = self.refused(svc, change, text)
                self.assertEqual(event['data']['restart'], [])

    def test_missing_instructions_then_created(self):
        svc = self.service()

        def change(d):
            d['agents']['alpha']['instructions'] = {'code': 'later.md'}
        self.refused(svc, change, 'later.md')
        # The edit is not lost: it applies when the file is there, without another edit.
        (self.instance / 'later.md').write_text('LATER', encoding='utf-8')
        with patch.object(svc, 'dispatch'):
            svc.tick()
        self.assertEqual(svc.config.agents['alpha']['instructions'], {'code': 'later.md'})


class Running(Reload):
    def test_waits_for_the_running_step(self):
        svc = self.service()
        before = svc.config
        svc.jobs['T1'] = Job('T1', 'develop', {}, {}, 0, threading.Event())
        self.edit(self.swap)
        with patch.object(svc, 'dispatch') as dispatch:
            self.run_ticks(svc, 2)
            dispatch.assert_not_called()
            self.assertIs(svc.config, before)
            pending = self.events('config_reload_pending')
            self.assertEqual(len(pending), 1)
            self.assertEqual(self.activity().count('Settings changed, they will apply after the current task.'), 1)
            self.assertIn('T1', read_json(self.instance / 'state/heartbeat.json')['config_reload_pending']['message'])
            svc.jobs.clear()
            svc.tick()
            dispatch.assert_called_once()
        self.assertEqual(svc.config.role_agent('coder'), 'beta')

    def test_edit_during_a_real_step(self):
        svc = self.service()
        original = svc.pipeline.run_step

        def run_step(task, t, step, cancel):
            if step == 'develop':
                self.edit(self.replace_alpha)
            return original(task, t, step, cancel)
        with patch.object(svc.pipeline, 'run_step', run_step):
            svc.tick()
        self.assertEqual(svc.config.role_agent('coder'), 'alpha')
        self.run_ticks(svc, 6)
        self.assertEqual(self.tstate(svc, 'T1')['status'], DONE)
        self.assertEqual(self.who('develop_start'), ['alpha'])
        self.assertNotIn('alpha', svc.config.agents)


if __name__ == '__main__':
    import unittest
    unittest.main()
