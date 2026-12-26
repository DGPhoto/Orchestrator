"""C53: named tests, failed-first gate, process containment and isolated parallel copies."""
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

from helpers import Env, write_json
from orchestrator.core.config import ConfigError, ProjectConfig
from orchestrator.core.procs import process_scope
from orchestrator.core.validation import run_validation, validation_ok
from orchestrator.core.validation_progress import record_failure


def case(name, code='pass', *args, parallel=False, timeout=15):
    return {'name': name, 'command': [sys.executable, '-c', code, *map(str, args)],
            'parallel_safe': parallel, 'timeout_seconds': timeout}


def suite(*cases, parallelism=1):
    return {'name': 'suite', 'type': 'test_suite', 'parallelism': parallelism, 'tests': list(cases)}


class NamedTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.src = self.root / 'src'
        self.src.mkdir()
        self.logs = self.root / 'logs'
        self.events = self.root / 'events'
        self.input = self.src / 'input.json'
        self.input.write_text('{}')

    def recorded_case(self, name):
        return case(name, 'import json,sys,pathlib; name=sys.argv[1]; '
                    'p=pathlib.Path(sys.argv[2]); p.open("a").write(name+"\\n"); '
                    'raise SystemExit(int(json.loads(pathlib.Path("input.json").read_text()).get(name,0)))',
                    name, self.events)

    def attempt(self, cfg, values, retry=None):
        self.input.write_text(json.dumps(values))
        self.events.unlink(missing_ok=True)
        results, steps = run_validation(cfg, self.src, self.logs, {}, failed_first=retry)
        return results, steps, self.events.read_text().splitlines() if self.events.exists() else []

    def test_only_previous_failures_until_green_then_all_regressions(self):
        cfg = {'steps': [{'name': 'check', 'command': self.recorded_case('check')['command']},
                         suite(*(self.recorded_case(n) for n in ('A','B','C')))]}
        t = {'base':'base','counters':{'validation_failures':0}}
        results, steps, events = self.attempt(cfg, {'B':1,'C':1})
        self.assertEqual(events, ['check','A','B','C'])
        self.assertFalse(validation_ok(results, steps))
        self.assertEqual(results[-1]['failed_tests'], ['B','C'])
        self.assertEqual(record_failure(t, results, 'mandate')[0], 1)
        results, steps, events = self.attempt(cfg, {'B':1}, {'step':'suite','tests':['B','C']})
        self.assertEqual(events, ['B','C'])
        self.assertTrue(results[0]['focused'])
        self.assertEqual(results[0]['failed_tests'], ['B'])
        self.assertFalse(validation_ok(results, steps))
        self.assertEqual(record_failure(t, results, 'mandate')[0], 0)
        results, steps, events = self.attempt(cfg, {'A':1}, {'step':'suite','tests':['B']})
        self.assertEqual(events, ['B','check','A','B','C'])
        self.assertFalse(validation_ok(results, steps))
        self.assertEqual(results[-1]['failed_tests'], ['A'])
        self.assertEqual(record_failure(t, results, 'mandate')[0], 1)
        results, steps, events = self.attempt(cfg, {}, {'step':'suite','tests':['A']})
        self.assertEqual(events, ['A','check','A','B','C'])
        self.assertTrue(validation_ok(results, steps))
        self.assertTrue(Path(results[0]['failed_first_log']).is_file())

    def test_stale_selection_runs_full_and_subset_cannot_authorize(self):
        cfg = {'steps':[suite(self.recorded_case('A'),self.recorded_case('B'))]}
        results, steps, events = self.attempt(cfg, {}, {'step':'suite','tests':['does-not-exist']})
        self.assertEqual(events, ['A','B'])
        self.assertTrue(validation_ok(results, steps))
        self.assertFalse(validation_ok([dict(results[0], focused=True)], steps))
        self.assertFalse(validation_ok([dict(results[0], name='other')], steps))
        self.assertFalse(validation_ok([dict(results[0], test_results=results[0]['test_results'][:1])], steps))

    def test_real_concurrent_children_private_cwd_and_temp_and_registry(self):
        (self.src/'same.txt').write_text('original')
        (self.src/'.git').mkdir()
        (self.src/'.git'/'config').write_text('private metadata')
        shared = self.root/'signals'; shared.mkdir()
        registry = self.root/'registry'; registry.mkdir()
        release = shared/'release'
        prog = '''import os,pathlib,sys,tempfile,time
name,signals=sys.argv[1:]; signals=pathlib.Path(signals)
work=pathlib.Path.cwd(); temp=pathlib.Path(tempfile.gettempdir())
assert not (work/'.git').exists()
assert (work/'same.txt').read_text()=='original'
(work/'same.txt').write_text(name)
(temp/'same.txt').write_text(name)
(signals/(name+'.started')).write_text(str(work)+'\\n'+str(temp))
while not (signals/'release').exists(): time.sleep(.025)
assert (work/'same.txt').read_text()==name
assert (temp/'same.txt').read_text()==name
(signals/(name+'.done')).touch()
'''
        barrier = case('exclusive', 'import pathlib,sys; p=pathlib.Path(sys.argv[1]); '
                       'assert all((p/(n+".done")).exists() for n in ("A","B"))', shared)
        cfg = {'steps':[suite(case('A',prog,'A',shared,parallel=True),
                              case('B',prog,'B',shared,parallel=True), barrier, parallelism=2)]}
        box = {}
        cancel = threading.Event()
        def run():
            try:
                with process_scope(registry,'T1',cancel):
                    box['result'] = run_validation(cfg,self.src,self.logs,{},cancel=cancel)
            except BaseException as ex:
                box['error'] = ex
        worker = threading.Thread(target=run)
        worker.start()
        try:
            deadline = time.monotonic()+10
            while not all((shared/(n+'.started')).exists() for n in ('A','B')) and time.monotonic()<deadline:
                time.sleep(.05)
            self.assertTrue(all((shared/(n+'.started')).exists() for n in ('A','B')), box)
            paths = [(shared/(n+'.started')).read_text().splitlines() for n in ('A','B')]
            self.assertNotEqual(paths[0][0],paths[1][0]); self.assertNotEqual(paths[0][1],paths[1][1])
            markers = [json.loads(p.read_text()) for p in registry.glob('*.json')]
            self.assertEqual(len(markers),2,markers)
            self.assertEqual({m['owner'] for m in markers},{'T1'})
            self.assertEqual({m['cwd'] for m in markers},{p[0] for p in paths})
            self.assertEqual((self.src/'same.txt').read_text(),'original')
        finally:
            release.touch()
            worker.join(25)
        self.assertFalse(worker.is_alive()); self.assertNotIn('error',box)
        self.assertTrue(validation_ok(*box['result']))
        self.assertEqual(list(registry.glob('*.json')),[])
        self.assertEqual((self.src/'same.txt').read_text(),'original')
        self.assertTrue(all(not Path(p[0]).exists() for p in paths))

    def test_stop_cancels_active_parallel_children_and_never_promotes(self):
        registry = self.root/'registry'; registry.mkdir()
        signals = self.root/'signals'; signals.mkdir()
        code = ('import pathlib,sys,time; pathlib.Path(sys.argv[1]).touch(); time.sleep(60)')
        cfg = {'steps':[suite(case('A',code,signals/'A',parallel=True,timeout=90),
                              case('B',code,signals/'B',parallel=True,timeout=90),
                              case('C','raise SystemExit(99)',parallel=True),parallelism=2)]}
        cancel = threading.Event(); box = {}
        def run():
            try:
                with process_scope(registry,'T1',cancel):
                    box['result'] = run_validation(cfg,self.src,self.logs,{},cancel=cancel)
            except BaseException as ex:
                box['error'] = ex
        worker=threading.Thread(target=run); worker.start()
        try:
            deadline=time.monotonic()+10
            while not all((signals/n).exists() for n in ('A','B')) and time.monotonic()<deadline:
                time.sleep(.05)
            self.assertTrue(all((signals/n).exists() for n in ('A','B')),box)
        finally:
            cancel.set();worker.join(15)
        self.assertFalse(worker.is_alive());self.assertNotIn('error',box)
        results,steps=box['result'];self.assertFalse(validation_ok(results,steps))
        self.assertNotIn('progress',results[0]);self.assertEqual(list(registry.glob('*.json')),[])
        self.assertEqual(results[0]['test_results'][2]['log'],'')  # queued C never launched

    def test_failed_first_without_previous_full_prefix_cannot_earn_outer_credit(self):
        old = [{'name':'earlier','command':'earlier','exit':1}]
        state={'base':'base','counters':{'validation_failures':0}}
        record_failure(state,old,'mandate')
        focused={'name':'suite','command':'test_suite:suite','exit':1,'focused':True,'validation_prefix':3}
        self.assertEqual(record_failure(state,[focused],'mandate')[0],2)

    @unittest.skipIf(os.name=='nt','Windows symlink privileges may be unavailable')
    def test_external_or_lexically_escaping_links_refuse_snapshot(self):
        for target in ('../outside','../src/input.json'):
            with self.subTest(target=target):
                (self.root/'outside').touch()
                link = self.src/'link'
                link.symlink_to(target)
                results, steps = run_validation({'steps':[suite(case('A'))]},self.src,self.logs,{})
                self.assertFalse(validation_ok(results,steps))
                self.assertIn('Link that cannot be isolated',results[0]['tail'])
                self.assertNotIn('progress',results[0]); link.unlink()

    def test_timeout_not_progress_and_pending_subset_not_green(self):
        cfg = {'steps':[suite(case('A','import time; time.sleep(3)',timeout=.2))]}
        results, steps = run_validation(cfg,self.src,self.logs,{},failed_first={'step':'suite','tests':['A']})
        self.assertFalse(validation_ok(results,steps))
        self.assertEqual(results[0]['failed_tests'],['A'])
        self.assertNotIn('progress',results[0])
        self.assertTrue(results[0]['focused'])

    def test_cancel_before_dispatch_does_not_run_tests(self):
        cancel=threading.Event();cancel.set()
        results,steps=run_validation({'steps':[suite(self.recorded_case('A'))]},self.src,self.logs,{},cancel=cancel)
        self.assertFalse(validation_ok(results,steps));self.assertFalse(self.events.exists())


class SuitePipelineTests(Env):
    def test_configuration_rejects_empty_duplicate_and_unsafe_worker_values(self):
        for step in (suite(),suite(case('A'),case('a')),suite(case('A'),parallelism=0),
                     suite(dict(case('A'),parallel_safe='yes')),suite(dict(case('A'),timeout_seconds=-1)),
                     suite(dict(case('A'),command=[]))):
            cfg=self.project();cfg['validation']['steps']=[step]
            with self.subTest(step=step),self.assertRaises(ConfigError):
                ProjectConfig(cfg,self.instance)

    def test_restart_preserves_retry_and_final_gate_runs_full(self):
        events=self.root/'calls'
        def numbered(name, threshold):
            return case(name, 'import pathlib,sys; pathlib.Path(sys.argv[1]).open("a").write(sys.argv[2]+"\\n"); '
                        'raise SystemExit(int(pathlib.Path("src/a.txt").read_text())<int(sys.argv[3]))',
                        events,name,threshold)
        cfg=self.project();cfg['validation']['steps']=[suite(numbered('A',0),numbered('B',2),numbered('C',1))]
        write_json(self.instance/'project.json',cfg)
        self.set_scenario({'code':[{'write':{'src/a.txt':str(n)},'status':'DONE'} for n in range(3)],
                           'review':[{'verdict':'APPROVED'}]})
        svc=self.service();self.run_ticks(svc,2);svc.reap()
        t=self.tstate(svc,'T1');self.assertEqual(t['failed_test_retry']['tests'],['B','C'])
        self.assertFalse(t['validation_ok']);self.assertEqual(len(self.prompts('review')),0)
        svc.release();svc=self.service(approve=False);self.run_ticks(svc,16)
        t=self.tstate(svc,'T1');self.assertEqual(t['status'],'DONE',t)
        self.assertNotIn('failed_test_retry',t);self.assertEqual(t['counters']['validation_failure_total'],2)
        self.assertEqual(events.read_text().splitlines(),['A','B','C','B','C','B','A','B','C'])
        self.assertEqual(len(self.prompts('review')),1)


if __name__=='__main__':
    unittest.main()
