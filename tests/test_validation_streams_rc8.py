"""RC8 independent review: lifecycle markers and diagnostics on both streams."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from orchestrator.core.procs import run_process
from orchestrator.core.validation import run_validation, validation_ok
from orchestrator.core.validation_progress import diagnostics, observe, record_failure, script_profile

FIXTURE = Path(__file__).parent / 'fixtures' / 'pnpm_windows_streams_synthetic.json'
DATA = json.loads(FIXTURE.read_text(encoding='utf-8'))
SCRIPTS = DATA['scripts']
ROOT = '$ ' + SCRIPTS['verify'] + '\n'
TYPECHECK = '$ ' + SCRIPTS['typecheck'] + '\n'
TEST = '$ ' + SCRIPTS['test'] + '\n'
DB = '$ ' + SCRIPTS['db:evidence'] + '\n'
TS = 'src/a.ts(12,9): error TS2322: Type A is not assignable to B.\n'
TS2 = 'src/a.ts(15,9): error TS2322: Type C is not assignable to B.\n'
BIOME = 'src/a.ts format ━━━━━━━━━━━\nFound 1 error.\n'
VITEST = ' FAIL  tests/unit/a.test.ts > batch\n      Tests 1 failed | 524 passed | 38 skipped (563)\n'


class StreamTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.package = self.root / 'package.json'
        self.package.write_text(json.dumps({'scripts': SCRIPTS}), encoding='utf-8')
        self.profile = script_profile(['pnpm', 'verify'], self.root)

    def metric_count(self, evidence):
        metric = evidence.get('metric')
        return sum(metric['ids'].values()) if metric else None

    def test_windows_style_stderr_lifecycle_replay(self):
        t = {'base': 'base', 'counters': {'validation_failures': 0}}
        for index, row in enumerate(DATA['attempts'], 1):
            with self.subTest(attempt=index):
                evidence = observe(self.profile, row['stdout'], row['stderr'])
                self.assertEqual(evidence['stage'], row['stage'])
                self.assertEqual(self.metric_count(evidence), row['metric_count'])
                result = {'name': 'verify', 'command': 'pnpm verify', 'exit': 1, 'progress': evidence}
                count, total, _ = record_failure(t, [result], 'mandate')
                self.assertEqual((count, total), (row['stagnation'], index))
                t = json.loads(json.dumps(t))  # durable task state after each attempt

    def test_mixed_channels_serial_prefix(self):
        # Do not impose stdout-before-stderr chronology: markers on either
        # channel are checked against the configured serial graph.
        evidence = observe(self.profile, TYPECHECK + TS, ROOT)
        self.assertEqual(evidence['stage'], 'typecheck')
        self.assertEqual(self.metric_count(evidence), 1)
        evidence = observe(self.profile, ROOT + TEST + VITEST, TYPECHECK)
        self.assertEqual(evidence['stage'], 'test')
        self.assertEqual(self.metric_count(evidence), 1)

    def test_mirrored_markers_and_diagnostics(self):
        text = ROOT + TYPECHECK + TYPECHECK + TS + TS2 + 'Found 2 errors.\n'
        evidence = observe(self.profile, text, text.replace('\n', '\r\n'))
        self.assertEqual(evidence['phase'], 1)
        self.assertEqual(self.metric_count(evidence), 2)
        self.assertEqual(evidence['metric'], diagnostics('tsc', TS + TS2))

    def test_distinct_locations_not_deduplicated(self):
        metric = diagnostics('tsc', TS, TS.replace('(12,9)', '(13,9)'))
        self.assertEqual(sum(metric['ids'].values()), 2)
        self.assertEqual(len(metric['ids']), 1)

    def test_repeated_record_in_one_stream_retains_multiplicity(self):
        metric = diagnostics('tsc', TS + TS, TS)
        self.assertEqual(sum(metric['ids'].values()), 2)

    def test_partially_mirrored_diagnostics(self):
        metric = diagnostics('tsc', TS + TS2, TS2 + 'Found 2 errors.\n')
        self.assertEqual(sum(metric['ids'].values()), 2)
        self.assertEqual(metric, diagnostics('tsc', TS + TS2))

    def test_biome_and_vitest_mirrors(self):
        self.assertEqual(diagnostics('biome', BIOME, BIOME), diagnostics('biome', BIOME))
        self.assertEqual(diagnostics('vitest', VITEST, VITEST), diagnostics('vitest', VITEST))
        # Vitest's failing test names and final summary can be split.
        first, rest = VITEST.split('\n', 1)
        self.assertEqual(diagnostics('vitest', rest, first), diagnostics('vitest', VITEST))

    def test_conflicting_summaries_no_metric(self):
        self.assertIsNone(diagnostics('tsc', TS + 'Found 1 error.\n', 'Found 2 errors.\n'))
        self.assertIsNone(diagnostics('biome', BIOME, 'Found 2 errors.\n'))
        self.assertIsNone(diagnostics('vitest', VITEST, 'Tests 2 failed | 523 passed | 38 skipped (563)\n'))

    def test_missing_root_or_gap_no_progress(self):
        for out, err in ((TYPECHECK, TEST + VITEST), (ROOT, TEST + DB), (ROOT + TYPECHECK, DB)):
            with self.subTest(out=out, err=err):
                evidence = observe(self.profile, out, err)
                self.assertEqual(evidence['phase'], 0)
                self.assertNotIn('metric', evidence)

    def test_backward_marker_no_progress(self):
        for out, err in ((ROOT + TYPECHECK + TEST, TEST + TYPECHECK),
                         (ROOT + TYPECHECK + ROOT, TEST), (ROOT + TEST + TYPECHECK, '')):
            with self.subTest(out=out, err=err):
                self.assertEqual(observe(self.profile, out, err)['phase'], 0)

    def test_repeated_tool_kind_unattributed_diagnostics(self):
        scripts = {'verify': 'tsc --noEmit && pnpm next', 'next': 'tsc --noEmit -p other.json'}
        self.package.write_text(json.dumps({'scripts': scripts}), encoding='utf-8')
        profile = script_profile(['pnpm', 'verify'], self.root)
        markers = '$ ' + scripts['verify'] + '\n$ ' + scripts['next'] + '\n'
        evidence = observe(profile, TS, markers)
        self.assertEqual(evidence['stage'], 'next')
        self.assertNotIn('metric', evidence)
        evidence = observe(profile, markers + TS, '')
        self.assertEqual(self.metric_count(evidence), 1)

    def test_timeout_does_not_supply_metric(self):
        evidence = observe(self.profile, TS, ROOT + TYPECHECK, complete=False)
        self.assertEqual(evidence['phase'], 1)
        self.assertNotIn('metric', evidence)

    def test_run_validation_reads_stderr_markers_and_full_stdout(self):
        r = SimpleNamespace(stdout=TS + 'x' * 6000, stderr=ROOT + TYPECHECK,
                            returncode=1, timed_out=False, cancelled=False,
                            stdout_path=self.root / 'full.log')
        cfg = {'steps': [{'name': 'verify', 'command': ['pnpm', 'verify']}]}
        with patch('orchestrator.core.validation.run_process', return_value=r):
            results, steps = run_validation(cfg, self.root, self.root / 'logs', {})
        self.assertFalse(validation_ok(results, steps))
        self.assertNotIn('TS2322', results[0]['tail'])
        self.assertEqual(results[0]['progress']['stage'], 'typecheck')
        self.assertEqual(self.metric_count(results[0]['progress']), 1)

    def test_real_subprocess_separate_streams(self):
        # Exercise the actual process capture, not just a combined log string.
        def execute(command, cwd, log_dir, label, **kwargs):
            child = ('import sys; sys.stdout.buffer.write(' + repr(TS.encode('utf-8'))
                     + '); sys.stderr.buffer.write(' + repr((ROOT + TYPECHECK + TS).encode('utf-8'))
                     + '); sys.exit(1)')
            return run_process([sys.executable, '-c', child], cwd, log_dir, label, **kwargs)

        cfg = {'steps': [{'name': 'verify', 'command': ['pnpm', 'verify']}]}
        with patch('orchestrator.core.validation.run_process', side_effect=execute):
            results, steps = run_validation(cfg, self.root, self.root / 'logs', {})
        self.assertFalse(validation_ok(results, steps))
        result = results[0]
        self.assertEqual(result['progress']['stage'], 'typecheck')
        self.assertEqual(self.metric_count(result['progress']), 1)
        stdout_path = Path(result['log'])
        stderr_path = stdout_path.with_name(stdout_path.stem + '.stderr.log')
        self.assertEqual(stdout_path.read_text(encoding='utf-8'), TS)
        self.assertEqual(stderr_path.read_text(encoding='utf-8'), ROOT + TYPECHECK + TS)


if __name__ == '__main__':
    unittest.main()
