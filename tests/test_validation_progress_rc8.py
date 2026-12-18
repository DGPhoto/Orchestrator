"""Validation retry budget tracks stagnation, not an absolute failure count."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from helpers import Env, write_json
from orchestrator.core import managed
from orchestrator.core.validation import run_validation, validation_ok
from orchestrator.core.validation_progress import clear_progress, diagnostics, observe, record_failure, script_profile
from supervisor_runtime.releases import ReleaseChannel

SCRIPTS = {'verify': 'biome ci . && pnpm typecheck && pnpm test && pnpm db:evidence',
           'typecheck': 'tsc --noEmit -p tsconfig.json', 'test': 'vitest run',
           'db:evidence': 'node scripts/d1-evidence.mjs && node scripts/d1-contract.mjs'}
BIOME = 'src/a.ts format ━━━━━━━━━━━\nFound 1 error.\n'
TS = 'worker/data/tutor/tutor-port.ts(115,9): error TS2322: Type A is not assignable to B.\n'
TS2 = 'worker/data/tutor/tutor-port.ts(118,9): error TS2322: Type C is not assignable to B.\n'
VITEST = (' FAIL  tests/unit/engine/atomicity.test.ts > batch\n'
          ' FAIL  tests/unit/engine/atomicity.test.ts > interleaving\n'
          '      Tests 2 failed | 523 passed | 38 skipped (563)\n')


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.package = self.root / 'package.json'
        self.package.write_text(json.dumps({'scripts': SCRIPTS}), encoding='utf-8')
        self.profile = script_profile(['pnpm', 'verify'], self.root)
        self.t = {'base': 'base', 'counters': {'validation_failures': 0}}

    def report(self, stage, diagnostic='', *, profile=None, outer=0, complete=True):
        root = '$ ' + SCRIPTS['verify'] + '\n'
        for item in self.profile['stages'][:stage]:
            root += '$ ' + item['marker'] + '\n'
        evidence = observe(profile or self.profile, root + diagnostic, '', complete=complete)
        return [{'name': f'pass{i}', 'command': f'pass{i}', 'exit': 0} for i in range(outer)] + [
            {'name': 'verify', 'command': 'pnpm verify', 'exit': 1, 'progress': evidence}]

    def fail(self, stage, diagnostic='', **kw):
        return record_failure(self.t, self.report(stage, diagnostic, **kw), 'mandate')

    def test_t03_composite_progress_beyond_three_failures(self):
        self.assertEqual(self.fail(0, BIOME), (1, 1, 'baseline'))
        self.assertEqual(self.fail(1, TS + TS2), (0, 2, 'inner_stage'))
        self.assertEqual(self.fail(1, TS.replace('(115,9)', '(120,9)')), (0, 3, 'fewer_diagnostics'))
        self.assertEqual(self.fail(2, VITEST), (0, 4, 'inner_stage'))
        self.assertEqual(self.fail(3, 'database constraint failed'), (0, 5, 'inner_stage'))
        self.assertEqual(self.fail(3, 'same phase, different prose'), (1, 6, 'no_new_progress'))
        self.assertEqual(self.t['validation_progress']['best']['stage'], 'db:evidence')
        clear_progress(self.t)
        self.assertEqual(self.t['counters']['validation_failures'], 0)
        self.assertEqual(self.t['counters']['validation_failure_total'], 6)
        self.assertNotIn('validation_progress', self.t)

    def test_oscillation_and_restart_do_not_reset_best(self):
        self.fail(0, BIOME)
        self.fail(2, VITEST)
        self.t = json.loads(json.dumps(self.t))
        self.assertEqual(self.fail(1, TS)[0], 1)
        self.assertEqual(self.t['validation_progress']['reason'], 'regression')
        self.assertEqual(self.fail(2, VITEST)[0], 2)
        self.assertEqual(self.fail(0, BIOME)[0], 3)
        self.assertEqual(self.t['validation_progress']['best']['phase'], 2)

    def test_changed_diagnostic_does_not_count_as_progress(self):
        self.fail(1, TS + TS2)
        self.assertEqual(self.fail(1, TS.replace('Type A', 'New error'))[0], 2)
        self.assertEqual(self.fail(1, TS.replace('Type A', 'Another error'))[0], 3)

    def test_vitest_reduced_failures_without_skipping(self):
        self.fail(2, VITEST)
        one = (' FAIL  tests/unit/engine/atomicity.test.ts > batch\n'
               '      Tests 1 failed | 524 passed | 38 skipped (563)\n')
        self.assertEqual(self.fail(2, one)[2], 'fewer_diagnostics')
        self.t = {'base': 'base', 'counters': {'validation_failures': 0}}
        self.fail(2, VITEST)
        self.assertEqual(self.fail(2, one.replace('524 passed | 38 skipped', '523 passed | 39 skipped'))[0], 2)
        self.assertEqual(self.fail(2, one.replace('524 passed', '523 passed').replace('(563)', '(562)'))[0], 3)

    def test_profile_change_is_not_progress(self):
        self.fail(0, BIOME)
        self.package.write_text(json.dumps({'scripts': dict(SCRIPTS, typecheck='tsc --noEmit')}), encoding='utf-8')
        profile = script_profile(['pnpm', 'verify'], self.root)
        self.assertNotEqual(profile['signature'], self.profile['signature'])
        self.assertEqual(self.fail(3, 'different script', profile=profile)[0], 2)

    def test_unknown_shell_or_missing_root_never_guesses_stage(self):
        self.assertEqual(observe(self.profile, '$ vitest run\n', VITEST)['phase'], 0)
        for body in ('biome ci . || pnpm test', 'biome ci .; pnpm test', 'pnpm verify',
                     'biome ci .\npnpm test', 'biome ci . && pnpm test && pnpm test'):
            with self.subTest(body=body):
                self.package.write_text(json.dumps({'scripts': dict(SCRIPTS, verify=body)}), encoding='utf-8')
                self.assertEqual(script_profile(['pnpm', 'verify'], self.root)['stages'], [])

    def test_legacy_baseline_and_mandate_change(self):
        self.t['counters']['validation_failures'] = 2
        self.assertEqual(self.fail(1, TS)[0], 1)
        self.assertEqual(self.t['validation_progress']['legacy_or_previous_count'], 2)
        self.assertEqual(self.fail(1, TS)[0], 2)
        self.assertEqual(record_failure(self.t, self.report(0, BIOME), 'new mandate')[0], 1)
        self.t['base'] = 'new base'
        self.assertEqual(record_failure(self.t, self.report(0, BIOME), 'new mandate')[0], 1)

    def test_outer_step_progress_with_unknown_tools(self):
        self.fail(3, 'db failed')
        self.assertEqual(self.fail(0, 'later outer command failed', outer=1)[2], 'outer_step')
        self.assertEqual(self.fail(3, 'db regressed')[2], 'regression')

    def test_full_log_before_tail_and_timeout(self):
        text = '$ ' + SCRIPTS['verify'] + '\n$ ' + SCRIPTS['typecheck'] + '\n' + TS + 'x' * 6000
        r = SimpleNamespace(stdout=text, stderr='', returncode=1, timed_out=False, cancelled=False,
                            stdout_path=self.root / 'full.log')
        cfg = {'steps': [{'name': 'verify', 'command': ['pnpm', 'verify']}]}
        with patch('orchestrator.core.validation.run_process', return_value=r):
            results, steps = run_validation(cfg, self.root, self.root / 'logs', {})
        self.assertFalse(validation_ok(results, steps))
        self.assertNotIn('TS2322', results[0]['tail'])
        self.assertEqual(results[0]['progress']['phase'], 1)
        self.assertTrue(results[0]['progress']['metric']['ids'])
        r.timed_out = True
        with patch('orchestrator.core.validation.run_process', return_value=r):
            results, steps = run_validation(cfg, self.root, self.root / 'logs', {})
        self.assertFalse(validation_ok(results, steps))
        self.assertNotIn('metric', results[0]['progress'])

    def test_progress_hashes_do_not_displace_coder_evidence(self):
        from orchestrator.core.pipeline import Pipeline
        pipe = SimpleNamespace(cfg=SimpleNamespace(data={'develop': {'evidence_window_chars': 1000}}))
        t = {'validation': [{'tail': 'actionable error', 'progress': {'hashes': ['x' * 64] * 100}}]}
        evidence = Pipeline.evidence(pipe, t)
        self.assertIn('actionable error', evidence)
        self.assertNotIn('hashes', evidence)

    def test_incomplete_diagnostic_evidence(self):
        self.assertTrue(diagnostics('biome', BIOME)['ids'])
        self.assertIsNone(diagnostics('biome', BIOME.replace('1 error', '2 errors')))
        self.assertIsNone(diagnostics('vitest', 'Tests 1 failed | 9 passed (10)'))


class PipelineTests(Env):
    def test_five_distinct_failures_then_review_and_integration(self):
        cfg = self.project()
        cfg['validation']['steps'] = [
            {'name': 'stage' + str(i), 'command': [sys.executable, '-c',
                f'import pathlib,sys; sys.exit(0 if int(pathlib.Path("src/a.txt").read_text()) >= {i} else 1)']}
            for i in range(1, 6)]
        write_json(self.instance / 'project.json', cfg)
        self.set_scenario({'code': [{'write': {'src/a.txt': str(i)}, 'status': 'DONE'} for i in range(6)],
                           'review': [{'verdict': 'APPROVED'}]})
        svc = self.service()
        self.run_ticks(svc, 4)
        self.assertTrue(self.tstate(svc, 'T1').get('validation_progress'))
        svc.release()
        svc = self.service(approve=False)
        self.run_ticks(svc, 24)
        t = self.tstate(svc, 'T1')
        self.assertEqual(t['status'], 'DONE', t)
        self.assertEqual(t['counters']['validation_failure_total'], 5)
        self.assertEqual(t['counters']['validation_failures'], 0)
        self.assertEqual(len(self.prompts('code')), 6)
        self.assertEqual(len(self.prompts('review')), 1)
        self.assertFalse(svc.questions.items('open'))

    def test_stagnation_blocks_only_task_and_preserves_partial(self):
        cfg = self.project()
        cfg['validation']['steps'] = [
            {'name': 'fail', 'command': [sys.executable, '-c', 'raise SystemExit(1)']},
            {'name': 'pass', 'command': [sys.executable, '-c', 'raise SystemExit(0)']}]
        write_json(self.instance / 'project.json', cfg)
        plan = self.plan()
        plan['tasks'][0]['validation'] = ['fail']
        plan['tasks'].append(self.task('T2', ['lib/*'], prio='P2', validation=['pass']))
        write_json(self.instance / 'plan.json', plan)
        self.set_scenario({'code': [{'write': {'src/a.txt': 'partial', 'lib/b.txt': 'independent'}, 'status': 'DONE'}],
                           'review': [{'verdict': 'APPROVED'}]})
        svc = self.service()
        self.run_ticks(svc, 24)
        t1, t2 = (self.tstate(svc, tid) for tid in ('T1', 'T2'))
        self.assertEqual(t1['status'], 'BLOCKED_TECHNICAL', t1)
        self.assertEqual(t1['counters']['validation_failures'], 3)
        self.assertEqual(t2['status'], 'DONE', t2)
        self.assertEqual((svc.pipeline.repo_dir('T1') / 'src/a.txt').read_text(encoding='utf-8'), 'partial')
        self.assertFalse(svc.stopping)
        self.assertFalse(svc.svc.get('safe_mode'))
        self.assertEqual(len(svc.questions.open_for('T1')), 1)

    def test_quota_alarm_not_emitted_while_retry_running(self):
        svc = self.service()
        s = svc.services.get('alpha')
        s.update(status='WAITING_QUOTA', since=svc.clock.now() - 7 * 3600,
                 next_attempt=svc.clock.now(), reason='quota')
        svc.jobs['T1'] = SimpleNamespace(tid='T1', step='develop', agent='alpha')
        try:
            with patch.object(svc, 'notify') as notify:
                svc.update_status()
                self.assertFalse(any(c.args[0] == 'service_requires_human' for c in notify.call_args_list))
                svc.jobs.clear()
                svc.update_status()
                self.assertTrue(any(c.args[0] == 'service_requires_human' for c in notify.call_args_list))
        finally:
            svc.jobs.clear()


class SupervisorTests(unittest.TestCase):
    def test_manager_state_transient_permission_error_does_not_drain(self):
        service = SimpleNamespace(instance=Path('.'), manager_token='token', stopping=False)
        active = {'phase': 'ACTIVE', 'nonce': 'token', 'desired': 'RUN'}
        with patch.object(managed, 'read_json', side_effect=[PermissionError(), PermissionError(), active]) as read, \
             patch.object(managed.time, 'sleep'):
            managed.check_drain(service)
        self.assertEqual(read.call_count, 3)
        self.assertFalse(service.stopping)

    def test_manager_state_retry_is_bounded_and_does_not_ignore_stop(self):
        with patch.object(managed, 'read_json', side_effect=PermissionError()) as read, patch.object(managed.time, 'sleep'):
            with self.assertRaises(PermissionError):
                managed.state(Path('.'))
        self.assertEqual(read.call_count, 10)
        with patch.object(managed, 'read_json', side_effect=[PermissionError(), {'desired': 'STOPPED'}]), \
             patch.object(managed.time, 'sleep'):
            self.assertEqual(managed.state(Path('.'))['desired'], 'STOPPED')

    def test_release_git_never_prompts(self):
        with patch('supervisor_runtime.releases.subprocess.run', return_value=SimpleNamespace(stdout='ok')) as run:
            self.assertEqual(ReleaseChannel(Path('.'), 'repo', sys.executable).command('fetch'), 'ok')
        self.assertEqual(run.call_args.kwargs['env']['GIT_TERMINAL_PROMPT'], '0')
        self.assertEqual(run.call_args.kwargs['env']['GCM_INTERACTIVE'], 'never')


if __name__ == '__main__':
    unittest.main()
