"""V13A: progress report model and renderings (terminal, Markdown, HTML), on fake instances."""
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from helpers import ROOT  # noqa: F401  (puts the repository on sys.path, guards the home folder)

from orchestrator.core import progress_report as pr
from orchestrator.core.plan import AUTONOMY_IDS
from orchestrator.core.storage import GIT_EMAIL
from orchestrator.core.util import FakeClock

NOW = 1_800_000_000.0          # 2027-01-15 08:00:00 UTC
TZ = dt.timezone(dt.timedelta(hours=1))
TZ_NEG = dt.timezone(dt.timedelta(hours=-5))
INTEGRATE_ID = AUTONOMY_IDS['integrate']


def iso(epoch):
    return dt.datetime.fromtimestamp(epoch, dt.timezone.utc).isoformat().replace('+00:00', 'Z')


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding='utf-8')


def task(tid, title, **kw):
    base = {'id': tid, 'title': title, 'objective': f'Goal of {tid}', 'description': 'd', 'stream': 'core',
            'priority': 'P2', 'repository': 'app', 'integration_branch': 'develop', 'allowed_paths': ['src/*'],
            'acceptance_criteria': [f'{tid} works']}
    base.update(kw)
    return base


GATE = ('# Gate automatico (claude-reviewer)\n\n- Task: T02\n- SHA: `abcdef123456`\n- UTC: 2027-01-15T07:00:00Z\n'
        '- Mandato: `m`\n- Verdetto: **APPROVED**\n- Non è approvazione umana né autorizzazione al merge.\n\n'
        '## Summary\nThe login page works and the tests cover it.\n\n## Details\nMore text.\n')


def build(root, home=None):
    """A fake instance with tasks in every phase."""
    root = Path(root)
    write(root / 'project.json', {'project': {'id': 'demo', 'name': 'Demo library'}, 'autonomy': 'balanced'})
    tasks = [
        task('T01', 'Set up', priority='P1'),
        task('T02', 'Login page', approval_required=[]),
        task('T03', 'Tests run', approval_required=[]),
        task('T04', 'Review me', approval_required=[]),
        task('T05', 'Merging', approval_required=[]),
        task('T06', 'Needs answer', approval_required=[]),
        task('T07', 'Broken', approval_required=[]),
        task('T08', 'Ready to merge'),            # balanced: integrate approval pending
        task('T09', 'Later', priority='P3', approval_required=[]),
        task('T10', 'Next first', priority='P1', approval_required=[]),
        task('T11', 'After T09', depends_on=['T09'], approval_required=[]),
        task('T12', 'Draft task', status='proposed'),
    ]
    write(root / 'state' / 'plan' / 'current.json', {'tasks': tasks})
    write(root / 'state' / 'service.json', {'status': 'RUNNING', 'paused': False, 'plan': {'rev': 3, 'sha': 'x'}})
    write(root / 'state' / 'heartbeat.json', {'epoch': NOW - 10, 'utc': iso(NOW - 10)})
    st = root / 'state' / 'tasks'
    write(st / 'T01.json', {'id': 'T01', 'status': 'DONE', 'step': None, 'started': True, 'base': 'a' * 40,
                            'integrated_sha': 'b' * 40, 'done_at': iso(NOW - 3600), 'verdict': 'APPROVED',
                            'report': GATE, 'validation': [{'name': 'unit', 'exit': 0}], 'validation_ok': True,
                            'counters': {'fix_rounds': 2}, 'changed_files': ['src/app.py', 'tests/test_app.py']})
    write(st / 'T02.json', {'id': 'T02', 'status': 'DEVELOPING', 'step': 'develop', 'started': True,
                            'job': {'step': 'develop', 'started': NOW - 600}, 'counters': {'fix_rounds': 0}})
    write(st / 'T03.json', {'id': 'T03', 'status': 'READY', 'step': 'publish', 'started': True,
                            'validation': [{'name': 'unit', 'exit': 1}], 'counters': {'fix_rounds': 1}})
    write(st / 'T04.json', {'id': 'T04', 'status': 'REVIEWING', 'step': 'review', 'started': True})
    write(st / 'T05.json', {'id': 'T05', 'status': 'INTEGRATING', 'step': 'integrate', 'started': True})
    write(st / 'T06.json', {'id': 'T06', 'status': 'BLOCKED_HUMAN', 'step': 'develop', 'started': True,
                            'blocked': {'kind': 'human', 'reason': 'Which colour <b>?</b>', 'question': 'Q-002'}})
    write(st / 'T07.json', {'id': 'T07', 'status': 'BLOCKED_TECHNICAL', 'step': 'develop', 'started': True,
                            'blocked': {'kind': 'technical', 'reason': f'Log in {home or "/nowhere"}/x/log.txt'}})
    write(st / 'T08.json', {'id': 'T08', 'status': 'READY', 'step': 'integrate', 'started': True, 'autonomy': 'balanced',
                            'verdict': 'CHANGES_REQUIRED', 'report': 'Please fix the *button* | now.'})
    write(root / 'questions' / 'questions.json', {'next': 3, 'items': [
        {'id': 'Q-001', 'task': 'T01', 'status': 'answered', 'problem': 'Which database?', 'answer': 'SQLite',
         'answered_at': iso(NOW - 7200), 'created': iso(NOW - 9000)},
        {'id': 'Q-002', 'task': 'T06', 'status': 'open', 'problem': 'Which colour <script>alert(1)</script> & "red"?',
         'created': iso(NOW - 1800)},
    ]})
    write(root / 'state' / 'services.json', {
        'claude': {'status': 'AVAILABLE'},
        'codex': {'status': 'WAITING_QUOTA', 'next_attempt': NOW + 7200, 'until': NOW + 7100}})
    events = [
        {'ts': iso(NOW - 9000), 'task': 'T01', 'event': 'step_start'},
        {'ts': iso(NOW - 8100), 'task': 'T01', 'event': 'develop_done'},
        {'ts': iso(NOW - 8000), 'task': 'T01', 'event': 'step_start'},
        {'ts': iso(NOW - 7700), 'task': 'T01', 'event': 'validation_ok'},
        {'ts': iso(NOW - 600), 'task': 'T02', 'event': 'step_start'},
    ]
    write(root / 'logs' / 'events.jsonl', '\n'.join(json.dumps(e) for e in events) + '\nnot json\n')
    return root


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.home = self.tmp / 'home'
        self.inst = build(self.tmp / 'home' / 'instances' / 'demo', home=self.home)
        self.clock = FakeClock(NOW)

    def model(self, inst=None, tz=TZ, **kw):
        kw.setdefault('home', self.home)
        kw.setdefault('changed_files', None)
        return pr.collect(inst or self.inst, self.clock, tz, **kw)

    def tasks(self, model):
        return {t['id']: t for t in model['tasks']}


class ModelTest(Base):
    def test_phases_in_plain_words(self):
        t = self.tasks(self.model())
        self.assertEqual({k: v['phase'] for k, v in t.items()}, {
            'T01': 'done', 'T02': 'writing code', 'T03': 'running tests', 'T04': 'being reviewed',
            'T05': 'merging', 'T06': 'waiting for your answer', 'T07': 'blocked', 'T08': 'waiting for your answer',
            'T09': 'not started', 'T10': 'not started', 'T11': 'waiting for other tasks'})
        self.assertNotIn('T12', t)   # only approved tasks of the plan

    def test_done_task_details(self):
        m = self.model()
        t1 = self.tasks(m)['T01']
        self.assertEqual(t1['finished'], '2027-01-15 08:00 +01:00')
        self.assertEqual(t1['started'], '2027-01-15 06:30 +01:00')
        self.assertEqual(t1['time_worked'], '20 min')     # 15 min + 5 min of steps
        self.assertEqual(t1['fix_rounds'], 2)
        self.assertEqual(t1['checks']['result'], 'passed')
        self.assertEqual(t1['review'], {'verdict': 'approved', 'summary': 'The login page works and the tests cover it.'})
        self.assertEqual(t1['files'], ['src/app.py', 'tests/test_app.py'])
        self.assertEqual(t1['merged'], 'b' * 12)
        self.assertEqual(t1['criteria'], ['T01 works'])
        self.assertEqual(t1['objective'], 'Goal of T01')
        self.assertEqual(t1['questions'][0]['answer'], 'SQLite')

    def test_dates_follow_the_given_zone(self):
        t1 = self.tasks(self.model(tz=TZ_NEG))['T01']
        self.assertEqual(t1['finished'], '2027-01-15 02:00 -05:00')

    def test_running_step_counts_until_now_and_failed_tests(self):
        t = self.tasks(self.model())
        self.assertEqual(t['T02']['time_worked'], '10 min')
        self.assertEqual(t['T03']['checks']['result'], 'failed')
        self.assertEqual(t['T03']['fix_rounds'], 1)
        self.assertEqual(t['T08']['review']['verdict'], 'changes requested')

    def test_engine_progress_waiting_quotas_next(self):
        m = self.model()
        self.assertEqual(m['project'], 'Demo library')
        self.assertEqual(m['engine']['state'], 'running')
        self.assertEqual(m['progress']['done'], 1)
        self.assertEqual(m['progress']['total'], 11)
        self.assertEqual(m['progress']['percent'], 9)
        self.assertEqual(m['progress']['revision'], 3)
        self.assertEqual([q['id'] for q in m['waiting']['questions']], ['Q-002'])
        self.assertEqual(m['waiting']['approvals'], [{
            'id': INTEGRATE_ID, 'task': 'T08',
            'title': 'Ready to merge', 'asked_for': 'permission to put the finished work into the project'}])
        codex = [q for q in m['quotas'] if q['service'] == 'codex'][0]
        self.assertEqual(codex['state'], 'subscription limit reached')
        self.assertEqual(codex['renews'], '2027-01-15 11:00 +01:00')
        self.assertEqual([t['id'] for t in m['next_up']], ['T10', 'T09'])   # priority first

    def test_engine_states(self):
        self.clock.t = NOW + 3600                      # old heartbeat
        self.assertEqual(self.model()['engine']['state'], 'stopped')
        self.clock.t = NOW
        write(self.inst / 'state' / 'service.json', {'status': 'RUNNING', 'paused': True})
        self.assertEqual(self.model()['engine']['state'], 'paused')
        write(self.inst / 'state' / 'service.json', {'status': 'WAITING_QUOTA'})
        e = self.model()['engine']
        self.assertEqual((e['state'], e['reason']), ('running', 'waiting for the AI subscription limit to reset'))
        self.assertEqual(self.model(engine_state=lambda i: 'stopped')['engine']['state'], 'stopped')
        self.assertEqual(self.model(engine_state=lambda i: 'starting')['engine']['state'], 'starting')

    def test_read_only(self):
        before = sorted((str(p), p.stat().st_mtime_ns, p.stat().st_size) for p in self.inst.rglob('*'))
        self.model()
        pr.render_html(self.model())
        after = sorted((str(p), p.stat().st_mtime_ns, p.stat().st_size) for p in self.inst.rglob('*'))
        self.assertEqual(before, after)

    def test_model_is_json(self):
        m = self.model()
        self.assertEqual(json.loads(json.dumps(m)), m)


class TimeWorkedTest(Base):
    """Only the time in which the engine was really working on the task is counted."""

    JOB = {'status': 'DEVELOPING', 'job': {'step': 'develop', 'started': 0}}

    def worked(self, events, task_state=None, beat=None, status='RUNNING'):
        """T02 after ``events``: (minutes before now, pid, event, task or None)."""
        write(self.inst / 'logs' / 'events.jsonl', '\n'.join(json.dumps(
            {'ts': iso(NOW - before * 60), 'pid': pid, 'event': ev, 'task': tid})
            for before, pid, ev, tid in events) + '\n')
        write(self.inst / 'state' / 'tasks' / 'T02.json', {
            'id': 'T02', 'status': 'READY', 'step': 'develop', 'started': True, **(task_state or {})})
        beat = NOW - 10 if beat is None else NOW - beat * 60
        write(self.inst / 'state' / 'heartbeat.json', {'epoch': beat, 'utc': iso(beat)})
        write(self.inst / 'state' / 'service.json', {'status': status, 'plan': {'rev': 3}})
        t = self.tasks(self.model())['T02']
        return t['time_worked'], t['time_partial']

    def test_crash_with_the_engine_still_off(self):
        events = [(840, 1, 'step_start', 'T02')]
        # the last heartbeat (5 minutes after the start) is when the engine died
        self.assertEqual(self.worked(events, self.JOB, beat=835), ('5 min', False))
        self.clock.t = NOW + 7200                       # the time does not grow while the engine is off
        self.assertEqual(self.worked(events, self.JOB, beat=835), ('5 min', False))

    def test_crash_without_heartbeat_uses_the_last_event_of_that_process(self):
        events = [(840, 1, 'step_start', 'T02'), (833, 1, 'notify', None), (400, 9, 'start_refused', None)]
        self.assertEqual(self.worked(events, self.JOB, beat=5000), ('at least 7 min', True))

    def test_crash_recovered_and_new_step(self):
        events = [(846, 1, 'step_start', 'T02'), (841, 1, 'status', None),
                  (6, 2, 'stale_lock', None), (6, 2, 'start', None), (6, 2, 'recovered', 'T02'),
                  (5, 2, 'step_start', 'T02'), (0, 2, 'develop_done', 'T02')]
        self.assertEqual(self.worked(events), ('at least 10 min', True))
        same_pid = [(b, 1, ev, t) for b, _, ev, t in events]      # the system may give the same process number
        self.assertEqual(self.worked(same_pid), ('at least 10 min', True))
        no_start = [e for e in events if e[2] not in ('start', 'stale_lock')]
        self.assertEqual(self.worked(no_start), ('at least 10 min', True))
        only_steps = [e for e in no_start if e[2] != 'recovered']
        self.assertEqual(self.worked(only_steps), ('at least 10 min', True))

    def test_crash_at_the_first_event_gives_no_invented_time(self):
        events = [(846, 1, 'step_start', 'T02'), (6, 2, 'start', None), (6, 2, 'recovered', 'T02')]
        self.assertEqual(self.worked(events), (None, True))

    def test_job_kept_after_a_restart_is_not_running(self):
        # an old process is still being checked: the job stays in the state, nobody is working on it
        events = [(846, 1, 'step_start', 'T02'), (841, 1, 'status', None), (6, 2, 'start', None)]
        self.assertEqual(self.worked(events, self.JOB), ('at least 5 min', True))

    def test_refresh_and_registry_error_then_stopped_overnight(self):
        for end in ('refresh', 'process_registry_error'):
            with self.subTest(end=end):
                events = [(900, 1, 'step_start', 'T02'), (897, 1, end, 'T02'), (850, 1, 'stopped', None),
                          (10, 2, 'start', None), (8, 2, 'step_start', 'T02'), (4, 2, 'validation_ok', 'T02')]
                self.assertEqual(self.worked(events), ('7 min', False))

    def test_engine_stop_closes_open_steps(self):
        events = [(900, 1, 'step_start', 'T02'), (890, 1, 'stopped', None)]
        self.assertEqual(self.worked(events, beat=890, status='STOPPED'), ('10 min', False))
        events += [(10, 2, 'start', None), (8, 2, 'step_start', 'T02'), (4, 2, 'develop_done', 'T02')]
        self.assertEqual(self.worked(events), ('14 min', False))

    def test_service_needing_a_person_ends_the_step(self):
        events = [(900, 1, 'step_start', 'T02'), (895, 1, 'service_requires_human', None)]
        self.assertEqual(self.worked(events, {'status': 'WAITING_SERVICE'}), ('5 min', False))
        events += [(8, 1, 'step_start', 'T02'), (4, 1, 'develop_done', 'T02')]
        self.assertEqual(self.worked(events), ('9 min', False))
        # the service of another task failed: this step went on and has its own end
        events = [(60, 1, 'step_start', 'T02'), (50, 1, 'service_requires_human', None), (30, 1, 'develop_done', 'T02')]
        self.assertEqual(self.worked(events), ('30 min', False))

    def test_paused_engine_still_finishes_the_running_step(self):
        self.assertEqual(self.worked([(10, 1, 'step_start', 'T02')], self.JOB, status='PAUSED'), ('10 min', False))

    def test_partial_time_is_said_in_every_rendering(self):
        self.worked([(840, 1, 'step_start', 'T02'), (833, 1, 'notify', None)], self.JOB, beat=5000)
        m = self.model()
        for text in (pr.render_terminal(m, color=False), pr.render_markdown(m), pr.render_html(m)):
            self.assertIn('at least 7 min', text)


class NextUpTest(Base):
    def next_up(self, priorities, *tasks):
        write(self.inst / 'state' / 'plan' / 'current.json', {'priorities': priorities, 'tasks': [
            task(tid, tid, priority=p, approval_required=[]) for tid, p in tasks]})
        for tid, _ in tasks:
            self.assertFalse((self.inst / 'state' / 'tasks' / f'{tid}.json').exists())
        return [t['id'] for t in self.model()['next_up']]

    def test_declared_priorities_decide(self):
        self.assertEqual(self.next_up(['high', 'low'], ('A1', 'low'), ('A2', 'high')), ['A2', 'A1'])
        self.assertEqual(self.next_up(['P3', 'P1'], ('A1', 'P1'), ('A2', 'P3')), ['A2', 'A1'])   # not by number
        self.assertEqual(self.next_up(['high'], ('A1', 'other'), ('A2', 'high')), ['A2', 'A1'])

    def test_same_priority_by_id_like_the_engine(self):
        self.assertEqual(self.next_up(['high'], ('B2', 'high'), ('B1', 'high')), ['B1', 'B2'])

    def test_missing_or_damaged_list_uses_the_number(self):
        for value in (None, [], 'P2', 5, True, {'a': 1}, [5], [[1]]):
            with self.subTest(value=value):
                self.assertEqual(self.next_up(value, ('A1', 'P2'), ('A2', 'P1')), ['A2', 'A1'])
        self.assertEqual(self.next_up(['P1', 5, [1]], ('A1', ['x']), ('A2', 'P1')), ['A2', 'A1'])


class PrivacyTest(Base):
    def test_home_and_secrets_hidden_in_every_rendering(self):
        secret = 'sk-ant-' + 'A' * 30
        write(self.inst / 'state' / 'tasks' / 'T07.json', {
            'id': 'T07', 'status': 'BLOCKED_TECHNICAL', 'started': True,
            'blocked': {'reason': f'Token {secret} in {self.home}{os.sep}x and {str(self.home).replace(os.sep, "/")}/y'}})
        m = self.model()
        for text in (json.dumps(m), pr.render_terminal(m, color=False), pr.render_markdown(m), pr.render_html(m)):
            self.assertNotIn(secret, text)
            self.assertNotIn(str(self.home), text)
            self.assertNotIn(str(self.home).replace(os.sep, '/'), text)
        self.assertTrue(m['folder'].startswith('~'))
        self.assertIn('~', self.tasks(m)['T07']['blocked_reason'])

    def test_home_hidden_before_any_punctuation(self):
        clean = pr._Cleaner(self.home)
        for after in ('', '.', ']', '>', '|', '/x', ' x', '"', '}', '!'):
            self.assertEqual(clean(f'in {self.home}{after}'), f'in ~{after}')
        self.assertEqual(clean(f'{self.home}2/x'), f'{self.home}2/x')   # another folder

    def test_environment_secret_value_hidden(self):
        with mock.patch.dict(os.environ, {'MY_API_TOKEN': 'very-secret-value-123'}):
            write(self.inst / 'state' / 'tasks' / 'T07.json', {
                'id': 'T07', 'status': 'BLOCKED_TECHNICAL', 'started': True,
                'blocked': {'reason': 'failed with very-secret-value-123'}})
            self.assertNotIn('very-secret-value-123', json.dumps(self.model()))


class TolerantTest(Base):
    def test_missing_instance(self):
        m = self.model(self.tmp / 'missing')
        self.assertEqual(m['tasks'], [])
        self.assertTrue(any('could not be found' in p for p in m['problems']))
        for render in (pr.render_markdown, pr.render_html):
            self.assertIn('could not be found', render(m))

    def test_corrupt_files(self):
        write(self.inst / 'state' / 'service.json', '{not json')
        write(self.inst / 'state' / 'tasks' / 'T03.json', '{"id": "T0')
        write(self.inst / 'questions' / 'questions.json', '[1, 2]')
        write(self.inst / 'state' / 'services.json', '\x00\x01')
        m = self.model()
        t = self.tasks(m)
        self.assertEqual(t['T03']['phase'], 'unknown')
        self.assertEqual(t['T01']['phase'], 'done')
        text = ' '.join(m['problems'])
        for part in ('state/service.json', 'T03', 'questions', 'state/services.json', 'activity history'):
            self.assertIn(part, text)
        # T03 (unreadable), T07 and T06 (its question cannot be read, so it is simply blocked)
        self.assertEqual(m['progress']['blocked'], 3)
        self.assertEqual(t['T06']['phase'], 'blocked')
        pr.render_terminal(m, color=False), pr.render_markdown(m), pr.render_html(m)

    def test_partial_and_odd_values(self):
        write(self.inst / 'state' / 'tasks' / 'T01.json', {'id': 'T01', 'status': 'DONE', 'done_at': 'yesterday',
                                                          'counters': 'x', 'validation': ['bad', {'exit': True}],
                                                          'verdict': 'NEW_KIND', 'gate_file': '/etc/passwd'})
        write(self.inst / 'state' / 'plan' / 'current.json', {'tasks': [task('T01', 'A'), 'junk', {'title': 'no id'}]})
        m = self.model()
        t1 = m['tasks'][0]
        self.assertEqual((t1['finished'], t1['fix_rounds'], t1['review']['summary']), (None, 0, None))
        self.assertEqual(t1['review']['verdict'], 'new kind')
        self.assertTrue(any('Some tasks of the plan' in p for p in m['problems']))

    def test_values_of_the_wrong_type_never_stop_the_report(self):
        def broken(rel, *keys):
            path = self.inst / rel
            original = path.read_text(encoding='utf-8')
            for value in (5, True, 1.5, 'x', None, [1], [[1]], {'a': 1}):
                data = json.loads(original)
                target = data
                for k in keys[:-1]:
                    target = target[k]
                target[keys[-1]] = value
                write(path, data)
                with self.subTest(file=rel, keys=keys, value=value):
                    m = self.model()
                    pr.render_terminal(m, color=False), pr.render_markdown(m), pr.render_html(m)
                    self.assertEqual(len(m['tasks']), 11)
            write(path, original)
        for key in ('status', 'validation', 'verdict', 'counters', 'done_at', 'changed_files'):
            broken('state/tasks/T01.json', key)
        for key in ('status', 'step', 'job', 'history'):
            broken('state/tasks/T03.json', key)
        for key in ('acceptance_criteria', 'depends_on', 'approval_required', 'priority', 'title', 'objective'):
            broken('state/plan/current.json', 'tasks', 1, key)
        for key in ('status', 'next_attempt'):
            broken('state/services.json', 'codex', key)
        for key in ('ts', 'task', 'event'):
            for value in (5, [1], {'a': 1}):
                write(self.inst / 'logs' / 'events.jsonl', json.dumps(
                    {'ts': iso(NOW), 'task': 'T01', 'event': 'step_start', key: value}))
                self.assertEqual(len(self.model()['tasks']), 11)

    def test_damaged_status_is_reported(self):
        write(self.inst / 'state' / 'tasks' / 'T03.json', {'id': 'T03', 'status': ['READY'], 'started': True})
        write(self.inst / 'state' / 'services.json', {'codex': {'status': ['x']}})
        m = self.model()
        self.assertEqual(self.tasks(m)['T03']['phase'], 'unknown')
        self.assertTrue(any('T03' in p for p in m['problems']))
        self.assertEqual(m['quotas'][0]['state'], 'not available')

    def test_plan_not_installed_uses_draft(self):
        shutil.rmtree(self.inst / 'state')
        write(self.inst / 'plan.json', {'tasks': [task('A1', 'First')]})
        m = self.model()
        self.assertEqual([t['phase'] for t in m['tasks']], ['not started'])
        self.assertEqual(m['engine']['state'], 'stopped')
        self.assertTrue(any('not been installed' in p for p in m['problems']))

    def test_no_plan(self):
        (self.inst / 'state' / 'plan' / 'current.json').unlink()
        m = self.model()
        self.assertTrue(any('no plan yet' in p for p in m['problems']))
        self.assertIn('No tasks yet.', pr.render_markdown(m))

    def test_collect_all_one_section_per_project(self):
        other = build(self.tmp / 'home' / 'instances' / 'other', home=self.home)
        write(other / 'project.json', {'project': {'id': 'other', 'name': 'Second'}})
        with mock.patch.object(pr, 'collect', side_effect=[self.model(), RuntimeError('x')]):
            multi = pr.collect_all([self.inst, other], self.clock, TZ, home=self.home)
        self.assertEqual([p['project'] for p in multi['projects']], ['Demo library', 'other'])
        self.assertTrue(multi['projects'][1]['problems'])
        multi = pr.collect_all([self.inst, other], self.clock, TZ, home=self.home, changed_files=None)
        md, page = pr.render_markdown(multi), pr.render_html(multi)
        self.assertEqual(md.count('## Progress: '), 2)
        self.assertEqual(page.count('<section>'), 2)
        self.assertIn('Second', pr.render_terminal(multi, color=False))


class ChangedFilesTest(Base):
    def test_injected_provider_gets_task_folder(self):
        seen = []

        def files(repo, base, head):
            seen.append((repo, base, head))
            return ['src/a.py']
        write(self.inst / 'state' / 'tasks' / 'T04.json', {'id': 'T04', 'status': 'REVIEWING', 'started': True,
                                                          'base': 'a' * 40, 'candidate': 'c' * 40})
        t = self.tasks(self.model(changed_files=files))
        self.assertEqual(t['T04']['files'], ['src/a.py'])
        self.assertEqual(seen, [(self.inst / 'worktrees' / 'T04' / 'repo', 'a' * 40, 'c' * 40)])
        self.assertIsNone(t['T02']['files'])

    @unittest.skipUnless(shutil.which('git'), 'git is not installed')
    def test_default_provider_reads_git(self):
        repo = self.tmp / 'repo'
        repo.mkdir()
        env = {**os.environ, 'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': GIT_EMAIL,
               'GIT_COMMITTER_NAME': 't', 'GIT_COMMITTER_EMAIL': GIT_EMAIL, 'GIT_CONFIG_NOSYSTEM': '1'}

        def git(*a):
            return subprocess.run(['git', '-C', str(repo), *a], env=env, check=True, capture_output=True, text=True).stdout.strip()
        git('init', '-q')
        (repo / 'a.txt').write_text('1')
        git('add', '.')
        git('commit', '-qm', 'one')
        base = git('rev-parse', 'HEAD')
        (repo / 'b c.txt').write_text('2')
        git('add', '.')
        git('commit', '-qm', 'two')
        head = git('rev-parse', 'HEAD')
        self.assertEqual(pr.default_changed_files(repo, base, head), ['b c.txt'])
        self.assertIsNone(pr.default_changed_files(repo, '--output=x', head))
        self.assertIsNone(pr.default_changed_files(self.tmp / 'nope', base, head))


class TerminalTest(Base):
    def test_colors_only_when_wanted(self):
        m = self.model()
        plain = pr.render_terminal(m, color=False)
        self.assertNotIn('\033[', plain)
        colored = pr.render_terminal(m, color=True)
        self.assertIn('\033[34m', colored)    # waiting for you
        self.assertIn('\033[31m', colored)    # blocked
        self.assertEqual(re.sub(r'\033\[[0-9;]*m', '', colored), plain)

    def test_auto_color(self):
        class Tty:
            def isatty(self):
                return True
        m = self.model()
        with mock.patch.object(pr.sys, 'platform', 'linux'):
            self.assertIn('\033[', pr.render_terminal(m, stream=Tty(), env={}))
            self.assertNotIn('\033[', pr.render_terminal(m, stream=Tty(), env={'NO_COLOR': ''}))
        with tempfile.TemporaryFile('w') as f:
            self.assertNotIn('\033[', pr.render_terminal(m, stream=f, env={}))

    def test_content(self):
        text = pr.render_terminal(self.model(), color=False)
        for part in ('Project: Demo library', 'Orkestrator: running, working', 'Plan: 1 of 11 tasks done (9%)',
                     '[waiting for your answer] T06 Needs answer', 'Answer with: ork answer Q-002 "your answer"',
                     'codex: subscription limit reached, available again at 2027-01-15 11:00 +01:00',
                     'Next up: T10 Next first, T09 Later', 'Review: approved — The login page works'):
            self.assertIn(part, text)


EXPECTED_MD_SMALL = '''# Progress: Small &lt;b&gt;\\*x\\*&lt;/b&gt;

- Report of: 2027-01-15 09:00 +01:00
- Orkestrator: **Stopped** — not running (start it with: ork start)
- Plan: **0 of 1** tasks done (0%) · 0 in progress · 1 waiting for you · 0 blocked · 0 not started

## Waiting for you

- **Q-001** (task T1, asked 2027-01-15 08:30 +01:00): Pick &lt;one&gt; \\| \\[a\\](http://x) \\`b\\` \\# c &amp; d
  - Answer with: `ork answer Q-001 "your answer"`

## Tasks

| Task | State | Tests | Review |
| --- | --- | --- | --- |
| T1 Title \\| with pipe | waiting for your answer | not run yet | - |

### T1 — Title \\| with pipe

- State: **waiting for your answer**
- Goal: Do \\_this\\_ &lt;now&gt;
- Priority: P1
- Started: - · finished: - · time worked: - · correction rounds: 0
- Tests: not run yet
- Acceptance criteria:
  - it \\~\\~works\\~\\~
- Questions:
  - Q-001 (open): Pick &lt;one&gt; \\| \\[a\\](http://x) \\`b\\` \\# c &amp; d

## Next up

Nothing else is planned.
'''

EXPECTED_HTML_SMALL_BODY = '''<section><h1>Progress: Small &lt;b&gt;*x*&lt;/b&gt;</h1>
<p class="muted">Report of 2027-01-15 09:00 +01:00</p>
<p class="WARN">Orkestrator: <b>Stopped</b> — not running (start it with: ork start)</p>
<p>Plan: <b>0 of 1</b> tasks done (0%) · 0 in progress · 1 waiting for you · 0 blocked · 0 not started</p><div class="bar" role="img" aria-label="0% done"><span style="width:0%"></span></div>
<h2>Waiting for you</h2>
<ul>
<li class="QUESTION"><b>Q-001</b> (task T1, asked 2027-01-15 08:30 +01:00): Pick &lt;one&gt; | [a](http://x) `b` # c &amp; d<br><span class="muted">Answer with: <code>ork answer Q-001 &quot;your answer&quot;</code></span></li>
</ul>
<h2>Tasks</h2>
<table><tr><th>Task</th><th>State</th><th>Tests</th><th>Review</th></tr>
<tr><td>T1 Title | with pipe</td><td class="QUESTION">waiting for your answer</td><td>not run yet</td><td>-</td></tr>
</table>
<div class="task"><h4>T1 — Title | with pipe</h4><ul>
<li>State: <b class="QUESTION">waiting for your answer</b></li>
<li>Goal: Do _this_ &lt;now&gt;</li>
<li>Priority: P1</li>
<li>Started: - · finished: - · time worked: - · correction rounds: 0</li>
<li>Tests: not run yet</li>
<li>Acceptance criteria:<ul><li>it ~~works~~</li></ul></li>
<li>Questions:<ul><li>Q-001 (open): Pick &lt;one&gt; | [a](http://x) `b` # c &amp; d</li></ul></li>
</ul></div>
<h2>Next up</h2>
<p>Nothing else is planned.</p>
</section>
</body></html>
'''


class RenderExactTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        root = self.tmp / 'small'
        write(root / 'project.json', {'project': {'id': 'small', 'name': 'Small <b>*x*</b>'}})
        write(root / 'state' / 'plan' / 'current.json', {'tasks': [task(
            'T1', 'Title | with pipe', objective='Do _this_ <now>', priority='P1', acceptance_criteria=['it ~~works~~'],
            approval_required=[])]})
        write(root / 'questions' / 'questions.json', {'items': [
            {'id': 'Q-001', 'task': 'T1', 'status': 'open', 'problem': 'Pick <one> | [a](http://x) `b` # c & d',
             'created': iso(NOW - 1800)}]})
        self.model = pr.collect(root, FakeClock(NOW), TZ, home=self.tmp / 'home', changed_files=None)

    def test_markdown_exact(self):
        self.assertEqual(self.model['problems'], [])
        self.assertEqual(pr.render_markdown(self.model), EXPECTED_MD_SMALL)

    def test_html_exact_and_self_contained(self):
        page = pr.render_html(self.model)
        self.assertTrue(page.startswith('<!doctype html>\n<html lang="en"><head><meta charset="utf-8">'))
        self.assertIn('<title>Progress: Small &lt;b&gt;*x*&lt;/b&gt;</title>', page)
        self.assertTrue(page.endswith(EXPECTED_HTML_SMALL_BODY), page[-2500:])
        low = page.lower()
        for bad in ('<script', 'src=', 'href=', '@import', 'url(', 'http-equiv'):
            self.assertNotIn(bad, low)
        self.assertIn('@media print', page)


class HtmlEscapeTest(Base):
    def test_every_text_escaped(self):
        page = pr.render_html(self.model())
        self.assertNotIn('<script>alert(1)</script>', page)
        self.assertIn('&lt;script&gt;alert(1)&lt;/script&gt; &amp; &quot;red&quot;', page)
        self.assertNotIn('<b>?</b>', page)
        md = pr.render_markdown(self.model())
        self.assertNotIn('<script>', md)
        self.assertIn('Please fix the \\*button\\* \\| now.', md)


if __name__ == '__main__':
    unittest.main()
