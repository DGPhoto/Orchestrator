"""Independent rc3 review findings F1-F7. Real disposable processes and Git repos."""
import copy
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest import TestCase, skipUnless
from unittest.mock import patch

from helpers import Env, ROOT, write_json
from orchestrator.core.procs import (process_scope, run_process, scan_processes,
                                     linux_group_live, linux_identity, tracked_popen)
from orchestrator.core.util import pid_alive


class ProcessTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.registry = self.root / 'processes'

    def run_child(self, code, **kwargs):
        with process_scope(self.registry, 'T1'):
            return run_process([sys.executable, '-c', code], self.root, self.root/'logs', 'child', **kwargs)

    def test_f1_launcher_eof_before_permit_never_runs_payload(self):
        marker = self.root / 'executed'
        launcher = ROOT / 'orchestrator/core/process_launcher.py'
        cmd = [sys.executable, '-I', '-S', str(launcher), 'null', sys.executable, '-c',
               f'from pathlib import Path; Path({str(marker)!r}).touch()']
        r = subprocess.run(cmd, input=b'', capture_output=True, timeout=10)
        self.assertEqual(r.returncode, 125, r.stderr)
        self.assertFalse(marker.exists())

    def test_f1_registered_payload_stdin_is_unchanged(self):
        result = self.run_child('import sys; print(sys.stdin.read(),end="")', stdin_text='hello\nworld\n')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.replace('\r\n', '\n'), 'hello\nworld\n')
        self.assertEqual(scan_processes(self.registry), [])

    @skipUnless(sys.platform.startswith('linux'), 'Linux gated pending records')
    def test_f1_pending_gated_record_can_recover_without_operator(self):
        write_json(self.registry/'pending.json', {'owner':'T1', 'pid':None, 'containment':'linux-gated'})
        self.assertEqual(scan_processes(self.registry, recover=True), [])
        self.assertFalse((self.registry/'pending.json').exists())

    @skipUnless(os.name == 'nt' or sys.platform.startswith('linux'), 'process containment')
    def test_f2_f3_normal_exit_drains_children_without_false_failure(self):
        marker = self.root/'child.pid'
        child = 'import time; time.sleep(20)'
        result = self.run_child(f'import subprocess,sys,pathlib; p=subprocess.Popen([sys.executable,"-c",{child!r}]); pathlib.Path({str(marker)!r}).write_text(str(p.pid)); print("DONE")')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), 'DONE')
        self.assertEqual(scan_processes(self.registry), [])
        pid = int(marker.read_text())
        if os.name == 'nt':
            self.assertFalse(pid_alive(pid))
        else:
            # A reparented zombie may remain visible in /proc but owns no files.
            stat = Path(f'/proc/{pid}/stat')
            if stat.exists():
                self.assertEqual(stat.read_text().rsplit(')',1)[1].split()[0], 'Z')

    @skipUnless(sys.platform.startswith('linux'), 'Linux group cleanup')
    def test_f2_short_lived_child_preserves_success(self):
        result = self.run_child('import subprocess,sys; subprocess.Popen([sys.executable,"-c","import time;time.sleep(.05)"]); print("DONE")')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(scan_processes(self.registry), [])

    @skipUnless(os.name == 'nt' or sys.platform.startswith('linux'), 'process containment')
    def test_f2_timeout_is_not_replaced_by_registry_error(self):
        result = self.run_child('import time; time.sleep(10)', timeout=.3)
        self.assertTrue(result.timed_out)
        self.assertEqual(scan_processes(self.registry), [])

    def test_f6_scan_never_reads_live_marker(self):
        with process_scope(self.registry, 'T1'):
            with tracked_popen([sys.executable,'-c','import time;time.sleep(.2)'],
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               **({'creationflags':subprocess.CREATE_NEW_PROCESS_GROUP} if os.name=='nt' else {'start_new_session':True})) as proc:
                with patch('orchestrator.core.procs.read_json', side_effect=AssertionError('live marker read')):
                    self.assertEqual(scan_processes(self.registry), [])
                proc.wait(timeout=10)
        self.assertEqual(scan_processes(self.registry), [])

    def test_f6_sharing_violation_on_unlink_retried(self):
        original = Path.unlink
        faults = []
        def unlink(path, *args, **kwargs):
            if path.parent == self.registry and not faults:
                faults.append(path)
                raise PermissionError('simulated Windows sharing violation')
            return original(path,*args,**kwargs)
        with patch.object(Path,'unlink',unlink):
            result = self.run_child('print("DONE")')
        self.assertTrue(faults)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(scan_processes(self.registry),[])

    def test_f6_registration_failure_never_runs_payload(self):
        from orchestrator.core.procs import ProcessRegistryError, _marker_write
        marker = self.root/'executed'
        def write(path, rec):
            if rec['pid'] is not None:
                raise PermissionError('persistent registration failure')
            return _marker_write(path,rec)
        with patch('orchestrator.core.procs._marker_write',side_effect=write):
            with self.assertRaises(ProcessRegistryError):
                self.run_child(f'from pathlib import Path; Path({str(marker)!r}).touch()')
        self.assertFalse(marker.exists())
        self.assertEqual(scan_processes(self.registry),[])

    @skipUnless(os.name == 'nt', 'native Windows named Job recovery')
    def test_f1_windows_missing_named_job_recovers(self):
        write_json(self.registry/'dead.json', {'owner':'T1','pid':999999,'containment':'windows-job',
                    'job_name':'Global\\Orchestrator-0123456789abcdef0123456789abcdef'})
        self.assertEqual(scan_processes(self.registry,recover=True),[])


class RecoveryAndApprovalTests(Env):
    def test_f1_unknown_pending_only_blocks_affected_task(self):
        plan = self.plan()
        plan['tasks'].append(self.task('T2',['other/*']))
        write_json(self.instance/'plan.json',plan)
        svc = self.service()
        write_json(svc.process_registry/'old.json',{'owner':'T1','pid':None,'cwd':str(svc.pipeline.task_dir('T1'))})
        svc.refresh_process_holds()
        self.assertTrue(svc.process_conflict(svc.task('T1')))
        self.assertFalse(svc.process_conflict(svc.task('T2')))
        self.assertFalse(svc.svc.get('safe_mode'))
        self.assertFalse(self.control(svc,'processes-reconcile',who='po',marker='old.json',reason='not operator')['ok'])
        self.assertTrue(self.control(svc,'processes-reconcile',marker='old.json',reason='test operator confirmed')['ok'])
        self.assertFalse(svc.process_conflict(svc.task('T1')))
        self.assertFalse(svc.questions.open_for('T1'))

    @skipUnless(sys.platform.startswith('linux'), 'Linux process group recovery')
    def test_f2_process_safe_mode_clears_after_residual_ends(self):
        svc = self.service()
        proc = subprocess.Popen([sys.executable,'-c','import time;time.sleep(10)'],start_new_session=True)
        self.addCleanup(lambda: (proc.kill(),proc.wait()) if proc.poll() is None else None)
        write_json(svc.process_registry/'unknown.json',{'owner':'_coordinator','pid':proc.pid,'identity':linux_identity(proc.pid)})
        svc.refresh_process_holds()
        self.assertEqual(svc.svc['safe_mode']['cause'],'processes')
        proc.kill();proc.wait()
        svc.refresh_process_holds()
        self.assertIsNone(svc.svc['safe_mode'])
        self.assertFalse(svc.svc['process_holds'])

    def test_f4_missing_question_journal_does_not_restart_loop(self):
        svc=self.service();svc.release()
        journal=svc.store.state_dir/'answer-journal.json'
        write_json(journal,{'who':'op','args':{'question':'Q-missing','text':'answer'}})
        svc=self.service(approve=False)
        self.assertTrue(svc.svc['answer_journal_error'])
        self.assertTrue(journal.exists())
        svc.tick()
        self.assertTrue(svc.svc['safe_mode'])
        self.assertFalse(self.control(svc,'safe-mode-clear')['ok'])
        self.assertTrue(self.control(svc,'answer-journal-reconcile',action='archive',reason='restore mismatch verified')['ok'])
        self.assertFalse(journal.exists())
        self.assertTrue(list((svc.store.state_dir/'answer-journal-reconciled').glob('*.json')))
        self.assertFalse(svc.svc.get('safe_mode'))

    def test_f5_approval_bound_to_task_and_revision(self):
        plan=self.plan()
        ap={'id':'release','role':'technical_lead','stage':'start'}
        plan['tasks'][0]['approval_required']=[ap]
        plan['tasks'].append(self.task('T2',['other/*'],approval_required=[copy.deepcopy(ap)]))
        write_json(self.instance/'plan.json',plan)
        svc=self.service()
        self.assertFalse(self.control(svc,'approve',id='release')['ok'])
        self.assertTrue(self.control(svc,'approve',id='release',task='T1')['ok'])
        self.assertFalse(svc.missing_approvals(svc.task('T1'),'start'))
        self.assertEqual(svc.missing_approvals(svc.task('T2'),'start'),['release'])
        changed=copy.deepcopy(svc.plan);changed['tasks'][1]['description']='revised mandate'
        self.assertTrue(self.control(svc,'plan-apply',plan=changed,reason='test revision')['ok'])
        self.assertEqual(svc.missing_approvals(svc.task('T1'),'start'),['release'])
