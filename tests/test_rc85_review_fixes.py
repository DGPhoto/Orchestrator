"""rc8.5: no speculative Git probes, unchanged snapshots and Windows cleanup."""
import datetime as dt
import os
import stat
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from helpers import Env
from orchestrator.adapters.quota_reset import parse_reset
from orchestrator.core.state import DONE, STEP_DEVELOP, Store
from orchestrator.core.testsuite import _retry_readonly_delete
from orchestrator.core.validation import run_validation, validation_ok
from test_failed_first_rc8 import case, suite


class NoRedundantIO(Env):
    def test_dependency_probe_deferred_but_required_before_dispatch(self):
        svc = self.service()
        dependency = self.task('T1', ['src/*'])
        candidate = self.task('T2', ['lib/*'], deps=['T1'])
        states = {'T1': {'id': 'T1', 'status': DONE, 'integrated_sha': 'sha'}}
        svc.task = lambda tid: dependency if tid == 'T1' else candidate
        workers = {'development': 1, 'validation': 1}
        with patch.object(svc.pipeline, 'contains', return_value=True) as probe:
            self.assertIsNotNone(svc.blocking_reason(candidate, None, STEP_DEVELOP,
                                                    states, {}, [STEP_DEVELOP], workers))
            probe.assert_not_called()
            self.assertIsNone(svc.blocking_reason(candidate, None, STEP_DEVELOP,
                                                 states, {}, [], workers))
            probe.assert_called_once_with('app', 'dev', 'sha')
            svc._branch_cache.clear()
            probe.return_value = False
            self.assertEqual(svc.blocking_reason(candidate, None, STEP_DEVELOP,
                                                 states, {}, [], workers)[0], 'dep')


class SnapshotWrites(unittest.TestCase):
    def test_unchanged_service_snapshot_does_not_replace_but_missing_or_changed_does(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(tmp)
            path = store.state_dir / 'service.json'
            state = {'status': 'RUNNING', 'counters': {'a': 1}}
            store.save_service(state)
            with patch('orchestrator.core.util.os.replace', wraps=os.replace) as replace:
                store.save_service(state)
                replace.assert_not_called()
                path.unlink()
                store.save_service(state)
                replace.assert_called_once()
                path.write_bytes(b'\xff')
                store.save_service(state)
                self.assertEqual(replace.call_count, 2)
                state['counters']['a'] = 2
                store.save_service(state)
                self.assertEqual(replace.call_count, 3)
                # Other records (incl. heartbeat and process markers) still write.
                store.put('heartbeat.json', {'epoch': 1})
                store.put('heartbeat.json', {'epoch': 1})
                self.assertEqual(replace.call_count, 5)
            self.assertEqual(store.service(), state)

    def test_direct_command_only_profiles_failure(self):
        result = SimpleNamespace(stdout='', stderr='', returncode=0, timed_out=False,
                                 cancelled=False, stdout_path=Path('log'))
        cfg = {'steps': [{'name': 'direct', 'command': ['tsc']}]}
        with tempfile.TemporaryDirectory() as tmp, \
                patch('orchestrator.core.validation.run_process', return_value=result), \
                patch('orchestrator.core.validation.script_profile', wraps=__import__(
                    'orchestrator.core.validation_progress', fromlist=['script_profile']).script_profile) as profile:
            res, steps = run_validation(cfg, tmp, tmp, {})
            self.assertTrue(validation_ok(res, steps))
            profile.assert_not_called()
            result.returncode = 1
            res, steps = run_validation(cfg, tmp, tmp, {})
            self.assertFalse(validation_ok(res, steps))
            profile.assert_called_once()


class ReadonlyCleanup(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.file = self.root / 'file'
        self.file.write_text('private')
        self.err = PermissionError('access denied')
        self.err.winerror = 5

    def fake_stat(self, path, *, attrs=stat.FILE_ATTRIBUTE_READONLY, links=1):
        return SimpleNamespace(st_mode=stat.S_IFDIR if path == self.root else stat.S_IFREG,
                               st_file_attributes=0 if path == self.root else attrs, st_nlink=links)

    def test_readonly_entry_retried_once(self):
        with patch.object(Path, 'lstat', autospec=True, side_effect=self.fake_stat), \
                patch('orchestrator.core.testsuite.os.chmod') as chmod, \
                patch('orchestrator.core.testsuite.os.unlink') as unlink:
            _retry_readonly_delete(self.root, unlink, self.file, self.err)
            chmod.assert_called_once_with(self.file, stat.S_IWRITE)
            unlink.assert_called_once_with(self.file)
            unlink.side_effect = PermissionError('still denied')
            with self.assertRaises(PermissionError):
                _retry_readonly_delete(self.root, unlink, self.file, self.err)
            self.assertEqual(unlink.call_count, 2)

    def test_other_errors_external_reparse_and_hardlinks_fail_closed(self):
        for attrs, links, path, err in (
                (0, 1, self.file, self.err),
                (stat.FILE_ATTRIBUTE_READONLY | stat.FILE_ATTRIBUTE_REPARSE_POINT, 1, self.file, self.err),
                (stat.FILE_ATTRIBUTE_READONLY, 2, self.file, self.err),
                (stat.FILE_ATTRIBUTE_READONLY, 1, self.root.parent / 'outside', self.err),
                (stat.FILE_ATTRIBUTE_READONLY, 1, self.file, OSError('sharing error'))):
            with self.subTest(attrs=attrs, links=links, path=path, err=err), \
                    patch.object(Path, 'lstat', autospec=True,
                                 side_effect=lambda p: self.fake_stat(p, attrs=attrs, links=links)), \
                    patch('orchestrator.core.testsuite.os.chmod') as chmod, \
                    patch('orchestrator.core.testsuite.os.unlink') as unlink:
                with self.assertRaises(OSError):
                    _retry_readonly_delete(self.root, unlink, path, err)
                chmod.assert_not_called()
                unlink.assert_not_called()

    @unittest.skipUnless(os.name == 'nt', 'native NTFS readonly cleanup')
    def test_native_readonly_input_and_generated_files(self):
        src = self.root / 'src'; src.mkdir()
        original = src / 'readonly.txt'
        original.write_text('input')
        os.chmod(original, stat.S_IREAD)
        self.addCleanup(os.chmod, original, stat.S_IWRITE)
        step = suite(case('readonly',
                          'import os,stat,pathlib; p=pathlib.Path("new.txt"); '
                          'p.write_text("test"); os.chmod(p,stat.S_IREAD); '
                          'assert pathlib.Path("readonly.txt").read_text()=="input"'))
        results, steps = run_validation({'steps': [step]}, src, self.root / 'logs', {})
        self.assertTrue(validation_ok(results, steps), results)
        directory = Path(results[0]['log']).parent
        self.assertFalse((directory / 'snapshot').exists())
        self.assertFalse((Path(results[0]['test_results'][0]['directory']) / 'work').exists())
        self.assertTrue(original.stat().st_file_attributes & stat.FILE_ATTRIBUTE_READONLY)


class QuotaIndependentReview(unittest.TestCase):
    def test_conflicting_exact_and_rounded_evidence_backoff(self):
        now = dt.datetime(2026, 12, 12, 14, 0, 20, tzinfo=dt.timezone.utc).timestamp()
        with patch('orchestrator.adapters.quota_reset.ZoneInfo', return_value=dt.timezone.utc):
            self.assertIsNone(parse_reset('resets 2pm (UTC); reset_at="2026-12-12T16:00:00Z"', now))
            self.assertIsNone(parse_reset('resets 2pm (UTC); reset_at="2026-12-12T14:00:00Z"', now))

    def test_dst_gap_overlap_do_not_guess(self):
        try:
            ZoneInfo('Europe/Copenhagen')
        except ZoneInfoNotFoundError:
            self.skipTest('IANA time zone data not installed')
        for now in (dt.datetime(2026, 3, 29, 0, 45, tzinfo=dt.timezone.utc),
                    dt.datetime(2026, 10, 25, 0, 45, tzinfo=dt.timezone.utc),
                    dt.datetime(2026, 10, 25, 1, 45, tzinfo=dt.timezone.utc)):
            with self.subTest(now=now):
                self.assertIsNone(parse_reset('resets 2:30am (Europe/Copenhagen)', now.timestamp()))
