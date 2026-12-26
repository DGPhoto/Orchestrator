"""Mandato §28.5 (logging) e §28.6 (genericità e adapter)."""
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import patch

from helpers import ROOT, Env, Service, read_json, unittest, write_json
from orchestrator.adapters import make_adapter
from orchestrator.adapters.base import parse_reset
from orchestrator.core import eventlog
from orchestrator.core.config import ConfigError, ProjectConfig
from orchestrator.core.eventlog import EventLog, match, read_events, redact
from orchestrator.core.service import InstanceBusy
from orchestrator.core.util import FakeClock


class Logging(Env):
    def test_40_41_42_43_44_immediate_readable_filterable_correlated(self):
        self.set_scenario({'code': [{'exit': 1, 'stderr': 'usage limit, try again in 5 minutes'}, {'write': {'src/a.txt': 'A'}, 'status': 'DONE'}],
                           'review': [{'verdict': 'APPROVED'}]})
        svc = self.service()
        svc.tick()
        text = (self.instance / 'logs' / 'orchestrator.log').read_text()
        self.assertRegex(text, r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z INFO +T1 +T1: step develop started')
        self.clock.advance(400)
        self.run_ticks(svc, 10)
        rows = list(read_events(self.instance / 'logs'))
        t1 = [r for r in rows if match(r, task='T1')]
        self.assertTrue(t1 and all(r['task'] == 'T1' for r in t1))
        self.assertTrue([r for r in rows if match(r, agent='alpha')])
        warns = [r for r in rows if match(r, level='warning')]
        self.assertTrue(warns and all(r['level'] in ('WARN', 'ERROR', 'CRITICAL') for r in warns))
        seqs = [r['seq'] for r in rows if r['pid'] == os.getpid()]
        self.assertEqual(seqs, sorted(seqs))
        events = [r['event'] for r in rows]
        for ev in ('start', 'plan_installed', 'selected', 'step_start', 'service_wait', 'service_available', 'validation_ok', 'gate', 'integrated'):
            self.assertIn(ev, events)
        self.assertNotIn('ERROR', [r['level'] for r in rows if r['event'] == 'service_wait'])
        out = subprocess.run([sys.executable, '-m', 'orchestrator', '--instance', str(self.instance), 'logs', '--task', 'T1', '--lines', '5'],
                             cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(out.returncode, 0)
        self.assertIn('T1', out.stdout)
        out = subprocess.run([sys.executable, '-m', 'orchestrator', '--instance', str(self.instance), 'status'], cwd=ROOT, capture_output=True, text=True)
        self.assertIn('WAITING_TASKS', out.stdout)

    def test_45_rotation(self):
        log = EventLog(self.root / 'rot', 'p', FakeClock(), max_bytes=500, echo=False)
        for i in range(40):
            log.info('X', f'evento numero {i} ' + 'x' * 40)
            log.clock.advance(1)
        archives = list((self.root / 'rot' / 'archive').glob('orchestrator-*.log'))
        self.assertGreater(len(archives), 1)
        self.assertEqual(len(list(read_events(self.root / 'rot', include_archive=True))), 40)

    def test_46_no_secrets(self):
        os.environ['DEMO_API_TOKEN'] = 'supersegretissimo123'
        self.addCleanup(os.environ.pop, 'DEMO_API_TOKEN', None)
        log = EventLog(self.root / 'sec', 'p', echo=False)
        log.info('X', 'chiave sk-ant-api03-abcdefghijklmn token=abcdefghij valore supersegretissimo123 Bearer abcdefghijklmnop')
        text = (self.root / 'sec' / 'orchestrator.log').read_text() + (self.root / 'sec' / 'events.jsonl').read_text()
        for s in ('sk-ant-api03', 'supersegretissimo123', 'abcdefghij', 'abcdefghijklmnop'):
            self.assertNotIn(s, text)
        self.assertEqual(redact('nessun segreto qui'), 'nessun segreto qui')

    def test_47_dashboard_error_not_fatal(self):
        svc = self.service()
        (self.instance / 'dashboard.html').mkdir()
        self.run_ticks(svc, 8)
        self.assertEqual(self.tstate(svc, 'T1')['status'], 'DONE')
        self.assertIn('dashboard.html not updated', (self.instance / 'logs' / 'orchestrator.log').read_text())

    def test_48_temporary_write_error_retried(self):
        log = EventLog(self.root / 'w', 'p', echo=False)
        calls = {'n': 0}
        real = eventlog._locked

        def flaky(lock, fn):
            calls['n'] += 1
            if calls['n'] <= 2:
                raise OSError('disco occupato')
            return real(lock, fn)
        with patch.object(eventlog, '_locked', flaky):
            log.info('X', 'scritto dopo retry')
        self.assertIn('scritto dopo retry', (self.root / 'w' / 'orchestrator.log').read_text())
        self.assertTrue(log.audit_ok)


class Generic(Env):
    def test_49_51_52_generic_config_branch_names_and_failing_validation(self):
        p = self.project()
        p['validation'] = {'steps': [{'name': 'needs-ok', 'command': [sys.executable, '-c', 'import pathlib,sys; sys.exit(0 if pathlib.Path("src/ok.txt").exists() else 1)']}]}
        write_json(self.instance / 'project.json', p)
        self.set_scenario({'code': [{'write': {'src/a.txt': 'A'}, 'status': 'DONE'}, {'write': {'src/ok.txt': 'ok'}, 'status': 'DONE'}],
                           'review': [{'verdict': 'APPROVED'}]})
        svc = self.service()
        self.run_ticks(svc, 2)
        svc.reap()
        self.assertEqual(svc.display()[1]['T1'][0], 'FIXING')
        self.run_ticks(svc, 10)
        self.assertEqual(self.tstate(svc, 'T1')['status'], 'DONE')
        self.assertIn('needs-ok', self.prompts('code')[1])

    def test_50_roles_inverted(self):
        p = self.project()
        p['roles'] = {'coder': 'beta', 'reviewer': 'alpha'}
        write_json(self.instance / 'project.json', p)
        svc = self.service()
        self.run_ticks(svc, 8)
        t = self.tstate(svc, 'T1')
        self.assertEqual(t['status'], 'DONE')
        self.assertIn('(alpha)', t['report'])
        from helpers import git
        self.assertEqual(git(svc.pipeline.repo_dir('T1'), 'log', '-1', '--format=%an'), 'Beta')

    def test_53_instances_isolated_and_single_owner(self):
        svc = self.service()
        with self.assertRaises(InstanceBusy):
            Service(self.instance, clock=self.clock, inline=True, echo=False).start()
        other = self.root / 'instance2'
        other.mkdir()
        p = self.project()
        p['project']['id'] = 'altro'
        write_json(other / 'project.json', p)
        plan = self.plan()
        plan['tasks'][0]['development_branch'] = 'work/altro-t1'
        write_json(other / 'plan.json', plan)
        svc2 = Service(other, clock=self.clock, inline=True, echo=False)
        svc2.start('op')
        self.addCleanup(svc2.release)
        svc.tick()
        svc2.tick()  # entrambe hanno registrato la stessa testa del branch di integrazione
        self.run_ticks(svc, 8)
        self.run_ticks(svc2, 8)
        self.assertEqual(self.tstate(svc, 'T1')['status'], 'DONE')
        self.assertNotEqual(svc2.store.task('T1')['status'], 'DONE')  # la seconda istanza vede il branch avanzato: quarantena, non scrive
        self.assertIn('app:dev', svc2.svc.get('quarantined', {}))
        self.assertNotEqual(svc.store.root, svc2.store.root)

    def test_54_invalid_configs_rejected(self):
        base = self.project()
        for mutate, needle in (
            (lambda d: d['roles'].update(reviewer='alpha'), 'must be two different agents'),
            (lambda d: d['repositories']['app']['integration_branches'].update(main={}), 'is protected'),
            (lambda d: d.update(env={'set': {'TOKEN': 'abc'}}), 'never the value itself'),
            (lambda d: d['roles'].update(coder='ghost'), 'is not configured'),
            (lambda d: d['agents']['alpha'].update(capabilities=['review']), 'code'),
        ):
            d = read_json(self.instance / 'project.json')
            mutate(d)
            with self.assertRaises(ConfigError) as cm:
                ProjectConfig(d, self.instance)
            self.assertIn(needle, str(cm.exception))
        ProjectConfig(base, self.instance)

    def test_55_engine_has_no_project_or_product_references(self):
        # Names of real projects or people are never written here: whoever wants to check them too lists them,
        # separated by commas, in the environment variable ORCH_BANNED_NAMES (V40).
        private = [re.escape(n.strip()) for n in os.environ.get('ORCH_BANNED_NAMES', '').split(',') if n.strip()]
        banned = re.compile(r'(?i)\b(' + '|'.join(['claude', 'codex', 'anthropic', 'openai', 'feature/poc2', *private]) + r')\b')
        for f in (ROOT / 'orchestrator' / 'core').glob('*.py'):
            hits = banned.findall(f.read_text(encoding='utf-8'))
            self.assertEqual(hits, [], f'{f.name}: {hits}')


class Adapters(unittest.TestCase):
    def test_56_adapter_differences(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            stub = d / 'stub.py'
            stub.write_text('import sys,json\nmode=sys.argv[1]\nsys.stdin.read()\n'
                            'if mode=="ok": print(json.dumps({"type":"result","result":"fatto\\nSTATUS: DONE","is_error":False,"total_cost_usd":0.12,"session_id":"s1"}))\n'
                            'elif mode=="limit": print(json.dumps({"type":"result","result":"You\'ve hit your session limit · resets 5:20am","is_error":True})); sys.exit(1)\n'
                            'elif mode=="credit": sys.stderr.write("Credit balance is too low"); sys.exit(1)\n'
                            'elif mode=="review": print(json.dumps({"type":"result","result":"Ecco ```json\\n{\\"sha\\":\\"abc\\",\\"verdict\\":\\"APPROVED\\",\\"report\\":\\"ok\\"}\\n```","is_error":False}))\n', encoding='utf-8')
            env = {'remove_prefixes': []}
            for mode, kind in (('ok', 'ok'), ('limit', 'quota'), ('credit', 'credit')):
                a = make_adapter('c', {'adapter': 'claude-code', 'command': [sys.executable, str(stub), mode],
                                       'quota': {'usage_command': []}, 'input': 'stdin'}, env,
                                 FakeClock(time.mktime((2026, 1, 15, 2, 0, 0, 0, 0, -1))))
                r = a.run('code', 'p', d, d / f'job-{mode}')
                self.assertEqual(r.kind, kind, f"exit={r.exit_code}; detail={r.detail!r}; stderr={Path(r.stderr_path).read_text(encoding='utf-8', errors='replace') if r.stderr_path else ''}")
                if mode == 'ok':
                    self.assertEqual(r.cost_usd, 0.12)
                    self.assertEqual(r.session_id, 's1')
                if mode == 'limit':
                    self.assertIsNotNone(r.reset_at)
                    a.clock.advance(10 * 3600)
                    far = a.run('code', 'p', d, d / 'job-far')
                    self.assertEqual(far.kind, 'quota')
                    self.assertIsNone(far.reset_at)
            a = make_adapter('c', {'adapter': 'claude-code', 'command': [sys.executable, str(stub), 'review'], 'input': 'stdin'}, env)
            r = a.run('review', 'p', d, d / 'job-rev')
            self.assertEqual(r.structured['verdict'], 'APPROVED')
            # Codex: output nel file {output_file}, nessun costo dichiarato
            cx = d / 'cx.py'
            cx.write_text('import sys,json\nsys.stdin.read()\nout=sys.argv[sys.argv.index("--output-last-message")+1]\n'
                          'open(out,"w").write(json.dumps({"sha":"abc","verdict":"CHANGES REQUIRED","report":"r"}))\n', encoding='utf-8')
            a = make_adapter('x', {'adapter': 'codex', 'command': [sys.executable, str(cx), '--output-schema', '{schema_file}', '--output-last-message', '{output_file}', '-']}, env)
            r = a.run('review', 'p', d, d / 'job-cx')
            self.assertEqual(r.kind, 'ok')
            self.assertEqual(r.structured['verdict'], 'CHANGES REQUIRED')
            self.assertIsNone(r.cost_usd)
            self.assertEqual(a.classify_failure(1, '', "You've hit your usage limit. Try again at 5:20 AM"), 'quota')
            self.assertEqual(a.classify_failure(1, '', 'Not logged in'), 'auth')

    def test_parse_reset(self):
        now = time.time()
        self.assertAlmostEqual(parse_reset('try again in 30 minutes', now), now + 1800, delta=1)
        self.assertAlmostEqual(parse_reset('Retry in 2 hours', now), now + 7200, delta=1)
        r = parse_reset('limit reached, resets 5:20am', now)
        self.assertTrue(now < r <= now + 86400 + 60)
        self.assertIsNone(parse_reset('errore generico', now))
        self.assertAlmostEqual(parse_reset('{"resets_at": %d}' % (now + 500), now), int(now + 500), delta=1)


if __name__ == '__main__':
    unittest.main()
