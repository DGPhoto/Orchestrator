"""V50: the role that does the work is called author; coder, its earlier name, is accepted wherever it is read."""
import argparse
import contextlib
import copy
import io
import json
import re
import unittest
from unittest.mock import patch

from helpers import ROOT, Env, read_json, write_json  # noqa: I001  (sets up the test environment first)
from test_v06_wizard import WizardCase
from test_v15a_support import AGENTS, NOW, WEEK_RESET, V15ACase, settings, usage
from test_v40_english import texts
from orchestrator.core import quota_policy as qp
from orchestrator.core.config import ConfigError, ProjectConfig, load_config
from orchestrator.core.eventlog import read_events
from orchestrator.core.pipeline import DEFAULT_CODER_TEMPLATE, DEFAULT_REVIEWER_TEMPLATE
from orchestrator.core.plan import compare_revisions, delta, plan_hash, validate_plan
from orchestrator.core.state import DONE
from orchestrator.core.util import canonical_json, sha256_bytes
from orchestrator.ui import menu, wizard
from orchestrator.ui.commands import settings_problem

NAMES = ('author', 'coder')


class Names(Env):
    """Settings and plan with the new name, the earlier one, or both."""

    def config(self, **roles):
        return ProjectConfig(self.project(roles={**roles, 'reviewer': 'beta'}), self.instance)

    def test_both_names_give_the_same_settings(self):
        for roles in ({'author': 'alpha'}, {'coder': 'alpha'}, {'author': 'alpha', 'coder': 'alpha'}):
            with self.subTest(roles):
                cfg = self.config(**roles)
                self.assertEqual(cfg.data['roles'], {'author': 'alpha', 'reviewer': 'beta'})
                self.assertEqual([cfg.role_agent(name) for name in NAMES], ['alpha', 'alpha'])

    def test_two_different_values_are_refused_with_a_clear_reason(self):
        with self.assertRaises(ConfigError) as ctx:
            self.config(author='alpha', coder='gamma')
        self.assertIn('keep only roles.author', str(ctx.exception))
        for name in ('roles.author', 'roles.coder', 'different value'):
            self.assertIn(name, settings_problem(ctx.exception))

    def test_reading_does_not_write_the_file(self):
        path = self.instance / 'project.json'
        write_json(path, self.project(roles={'coder': 'alpha', 'reviewer': 'beta'}))
        before = path.read_bytes()
        cfg = load_config(self.instance)
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(cfg.raw['roles'], {'coder': 'alpha', 'reviewer': 'beta'})

    def test_nobody_reviews_the_own_work_whatever_the_name(self):
        for name in NAMES:
            with self.subTest(name), self.assertRaises(ConfigError) as ctx:
                self.config(**{name: 'beta'})
            self.assertIn('the author and the reviewer must be two different agents', str(ctx.exception))

    def test_a_missing_role_is_named_author(self):
        with self.assertRaises(ConfigError) as ctx:
            self.config()
        self.assertEqual(ctx.exception.fields, ['roles.author'])

    def test_the_new_name_is_not_a_change_of_the_settings(self):
        old, new = self.config(coder='alpha'), self.config(author='alpha')
        self.assertEqual(old.reload_changes(new), [])

    def test_required_roles_of_the_plan(self):
        old, new = ({'schema_version': 1, 'tasks': [self.task('T1', ['src/*'], prio='P1', required_roles=[name, 'reviewer'])]}
                    for name in ('coder', 'author'))
        for key in NAMES:
            for plan in (old, new):
                self.assertEqual(validate_plan(plan, self.config(**{key: 'alpha'}))[0], [])
        # The fingerprint is the one an earlier version saved; the name alone changes nothing, also for finished tasks.
        self.assertEqual(plan_hash(old), sha256_bytes(canonical_json(old).encode('utf-8')))
        self.assertEqual(plan_hash(new), plan_hash(old))
        self.assertEqual(delta(old, new)['changed'], {})
        self.assertEqual(compare_revisions(old, new, ['T1']), [])
        other = copy.deepcopy(new)
        other['tasks'][0]['required_roles'] = ['reviewer']
        self.assertEqual(delta(old, other)['changed'], {'T1': ['required_roles']})
        other['tasks'][0]['required_roles'] = ['tester']
        self.assertIn('T1: role not configured tester', validate_plan(other, self.config(author='alpha'))[0])

    def test_schema(self):
        roles = read_json(ROOT / 'schemas' / 'project.schema.json')['properties']['roles']
        self.assertEqual(roles['required'], ['reviewer'])
        self.assertEqual(roles['anyOf'], [{'required': ['author']}, {'required': ['coder']}])


class Resume(Env):
    """A project of rc1 with a task half way: it goes on, with the earlier name or with the new one."""

    def setUp(self):
        super().setUp()
        plan = self.plan()
        plan['tasks'][0]['required_roles'] = ['coder', 'reviewer']
        write_json(self.instance / 'plan.json', plan)

    def fresh(self):
        self.doCleanups()
        self.setUp()

    def use(self, name):
        data = self.project()
        data['roles'] = {name: 'alpha', 'reviewer': 'beta'}
        write_json(self.instance / 'project.json', data)

    def events(self, name):
        return [e for e in read_events(self.instance / 'logs') if e['event'] == name]

    def rc1_mandate(self, svc):
        """The fingerprint as rc1 computes it, written out here on purpose."""
        task = {k: v for k, v in svc.task('T1').items() if k not in ('priority', 'status', 'stream')}
        return sha256_bytes(canonical_json({
            'task': {**task, 'required_roles': ['coder', 'reviewer']}, 'description': task['description'],
            'validation': svc.config.data['validation'],
            'coder': DEFAULT_CODER_TEMPLATE, 'reviewer': DEFAULT_REVIEWER_TEMPLATE}).encode('utf-8'))

    def test_half_way_through_the_development(self):
        for name in NAMES:
            with self.subTest(name):
                self.fresh()
                self.use('coder')
                self.set_scenario({'code': [{'write': {'src/a.txt': 'half'}, 'status': 'DONE'}, {'status': 'DONE'}],
                                   'review': [{'verdict': 'APPROVED'}]})
                svc = self.service()
                original = svc.pipeline.run_agent

                def stopped(*args):
                    res = original(*args)
                    svc.jobs['T1'].cancel.set()
                    res.kind = 'cancelled'
                    return res
                with patch.object(svc.pipeline, 'run_agent', stopped):
                    svc.tick()
                    svc.reap()
                t = self.tstate(svc, 'T1')
                self.assertEqual((t['step'], t['coder_turn']['agent']), ('develop', 'alpha'))  # key saved by rc1
                svc.shutdown()

                self.use(name)
                svc = self.service(approve=False)
                self.run_ticks(svc, 8)
                t = self.tstate(svc, 'T1')
                self.assertEqual((t['status'], t['developed_by']), (DONE, 'alpha'))
                self.assertIn('RIPRESA', self.prompts('code')[1])
                self.assertEqual([e['agent'] for e in self.events('review_start')], ['beta'])

    def test_half_way_through_the_review(self):
        for name in NAMES:
            with self.subTest(name):
                self.fresh()
                self.use('coder')
                svc = self.service()
                self.run_ticks(svc, 2)
                svc.reap()
                before = copy.deepcopy(self.tstate(svc, 'T1'))
                self.assertEqual(before['step'], 'review')
                self.assertEqual(before['validation_mandate'], self.rc1_mandate(svc))
                self.assertEqual(before['coder_report']['sha'], before['candidate'])
                svc.shutdown()

                self.use(name)
                svc = self.service(approve=False)
                if name == 'author':  # the plan gets the new name too
                    plan = json.loads(json.dumps(svc.plan).replace('"coder"', '"author"'))
                    self.assertNotEqual(plan, svc.plan)
                    self.assertEqual(svc.check_plan(plan)[0], [])
                    svc.install_plan(plan, 'op', 'new name')
                self.assertEqual(svc.pipeline.mandate(svc.task('T1')), before['validation_mandate'])
                self.run_ticks(svc, 6)
                t = self.tstate(svc, 'T1')
                self.assertEqual((t['status'], t['candidate']), (DONE, before['candidate']))
                self.assertEqual((len(self.prompts('code')), len(self.prompts('review'))), (1, 1))

    def test_the_new_name_while_the_engine_runs(self):
        self.use('coder')
        svc = self.service()
        svc.tick()
        self.use('author')
        self.run_ticks(svc, 8)
        self.assertEqual(self.tstate(svc, 'T1')['status'], DONE)
        self.assertEqual(len(self.prompts('code')), 1)
        self.assertEqual(self.events('config_reloaded') + self.events('config_reload_rejected'), [])

    def test_nothing_a_person_reads_has_the_earlier_name(self):
        self.use('coder')
        svc = self.service()
        self.run_ticks(svc, 8)
        svc.log.flush()
        svc.reports(force=True)
        seen = [p for pattern in ('*.md', '*.html', 'logs/activity.log', 'logs/orchestrator.log')
                for p in self.instance.glob(pattern)]
        self.assertIn('PROGRESS.md', [p.name for p in seen])
        self.assertIn('dashboard.html', [p.name for p in seen])
        for path in seen:
            self.assertNotRegex(path.read_text(encoding='utf-8'), r'(?i)\bcoders?\b', path.name)

    def test_review_instructions_with_either_placeholder(self):
        self.use('author')
        svc = self.service()
        t = {'candidate': 'abc', 'coder_report': {'sha': 'abc', 'text': 'my report'}}
        for name in ('author_report', 'coder_report'):
            with patch.object(svc.pipeline, 'template', return_value='start {{%s}} end' % name):
                prompt = svc.pipeline.review_prompt(svc.task('T1'), t, {})
            self.assertEqual(prompt.count('my report'), 1)
            self.assertLess(prompt.index('my report'), prompt.index('end'))


class Quota(V15ACase):
    def policy(self, name, fallback, **kwargs):
        return self.run_policy(usage(codex_week=92), settings(stop_at_percent=90, **{fallback: 'claude-coder'}),
                               roles={name: 'codex-coder', 'reviewer': 'claude-reviewer'}, **kwargs).decisions['author']

    def test_either_name_gives_the_same_decision(self):
        for name in NAMES:
            decision = self.policy(name, f'{name}_fallback', autonomy='autonomous')
            self.assertEqual((decision.role, decision.use_agent), ('author', 'claude-coder'))
            self.assertIn('The author now uses', decision.message)

    def test_different_values(self):
        _, errors = qp.parse_settings({'author_fallback': 'a', 'coder_fallback': 'b'})
        self.assertEqual(len(errors), 1)
        self.assertIn('keep only quota.author_fallback', errors[0])

    def test_never_the_same_agent(self):
        for name in NAMES:
            errors, _ = qp.check_roles({name: 'codex-coder', 'reviewer': 'codex-coder'}, AGENTS, settings())
            self.assertEqual(errors, ['The author and the reviewer must be two different AI agents.'])

    def test_an_answer_saved_by_rc1_is_kept(self):
        write_json(self.state, {'version': 1, 'choices': {'coder': {
            'choice': 'wait', 'agent': None, 'provider': 'codex', 'until': WEEK_RESET, 'at': NOW}}})
        self.assertEqual(self.policy('author', 'author_fallback').action, qp.WAIT)

    def test_a_question_saved_by_rc1_can_be_answered(self):
        for name in NAMES:
            write_json(self.state, {'version': 1, 'asked': {'coder': {
                'provider': 'codex', 'until': WEEK_RESET, 'windows': {'week': WEEK_RESET}, 'fallback': None, 'at': NOW}}})
            self.assertEqual(self.policy('author', 'author_fallback').action, qp.HOLD)
            self.assertTrue(qp.record_choice(self.state, name, 'wait', now=NOW + 1))


class NewProject(WizardCase):
    ARGS = ('--name', 'My app', '--storage', 'local', '--yes')

    def test_options_with_either_name(self):
        for one, many in (('--author', '--authors'), ('--coder', '--coders')):
            with self.subTest(one):
                self.assertEqual(self.new(*self.ARGS[:1], one[2:], *self.ARGS[2:], one, 'claude', many, '2'), 0, self.text)
                instance = self.engine_instances / one[2:]
                saved = read_json(instance / 'project.json')
                self.assertEqual(saved['roles'], {'author': 'claude', 'reviewer': 'codex'})
                self.assertEqual(saved['workers']['development'], 2)
                self.assertTrue((instance / 'templates' / 'author.md').is_file())
                self.assertFalse((instance / 'templates' / 'coder.md').exists())

    def parse(self, *args):
        parser = argparse.ArgumentParser()
        wizard.add_options(parser)
        return parser.parse_args(args)

    def test_both_options(self):
        self.assertEqual(self.parse('--author', 'claude', '--coder', 'claude').author, 'claude')
        for args in (('--author', 'claude', '--coder', 'codex'), ('--coders', '1', '--authors', '2')):
            with self.subTest(args), contextlib.redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit):
                self.parse(*args)
            self.assertIn('keep only --author', err.getvalue())

    def test_one_program_for_both_jobs(self):
        self.which_map.pop('codex')
        self.assertEqual(self.new(*self.ARGS), 0, self.text)
        cfg = self.project()
        self.assertEqual(cfg.data['roles'], {'author': 'claude-author', 'reviewer': 'claude-reviewer'})
        self.assertNotRegex(self.text, r'(?i)\bcoders?\b')
        for aid in ('claude-author', 'claude-coder'):  # names given by the wizard, now and in rc1
            cfg.agents[aid] = cfg.agents['claude-author']
            self.assertEqual(menu.assistant_name(cfg, aid), 'Claude (Claude Code)')


class Texts(unittest.TestCase):
    """The earlier name is left only as a synonym and in what is already saved."""
    WORD = re.compile(r'(?i)(?<![a-z])coders?(?![a-z])')
    ALLOWED = {
        'coder', 'coder_fallback', '--coder', '--coders', '{{coder_report}}',
        'coder_turn', 'coder_report', 'pending_coder_report',                       # saved state
        'RAPPORTO DEL CODER (SHA ', '\nFINE RAPPORTO DEL CODER',                    # for the AI reviewer
        'AI assistant that writes the code (--coder is the earlier name)',
        'how many tasks can be written at the same time (--coders is the earlier name)'}

    def test_program(self):
        for path in sorted(ROOT.glob('orchestrator/**/*.py')):
            found = [(line, text) for line, _, _, text in texts(path)
                     if self.WORD.search(text) and text not in self.ALLOWED]
            self.assertEqual(found, [], path.name)

    def test_guides(self):
        for name in ('README.md', 'docs/V4-RELEASE-NOTES.md', 'docs/guide/QUICKSTART-EN.md', 'docs/guide/GUIDA-RAPIDA-IT.md'):
            text = (ROOT / name).read_text(encoding='utf-8')
            self.assertEqual(self.WORD.findall(text.replace('`coder`', '')), [], name)


if __name__ == '__main__':
    unittest.main()
