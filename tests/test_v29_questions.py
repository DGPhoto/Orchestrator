"""V29 (V4UX-07, V4UX-08): every question is in plain English, with numbered choices that work."""
import ast
import json
import re
import unittest
from datetime import timezone
from pathlib import Path

from helpers import Env, git, write_json  # noqa: I001  (sets up the test environment first)
from test_v03_support import V03Case
from orchestrator.core import questions as q_mod
from orchestrator.core.eventlog import read_events
from orchestrator.core.pipeline import failure_kind
from orchestrator.core.questions import ONLY_CHOICES, PAUSE, TOPICS, Questions, assistant, compose, resolve
from orchestrator.core.util import FakeClock, read_json
from orchestrator.ui.activity import describe
from orchestrator.ui.commands import INTERNAL_WORDS

CORE = Path(q_mod.__file__).resolve().parent
JARGON = re.compile(r'(?i)\b(gate|sha|quarantine\w*|worktree|protocol|stagnation|journal|traceback|head)\b')
OPEN_STATE = {'BLOCKED_HUMAN', 'BLOCKED_TECHNICAL'}


def calls(path, *names):
    """Calls of the given functions or classes in a source file."""
    for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
        if isinstance(node, ast.Call):
            name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, 'id', None)
            if name in names:
                yield node


def strings(node):
    return {n.value for n in ast.walk(node) if isinstance(n, ast.Constant) and isinstance(n.value, str)}


class Catalogue(unittest.TestCase):
    def topic_of(self, call):
        """Topics named at the place that creates a question (``topic=``, or 'topic'/'kind' in the dictionary)."""
        found = set()
        for kw in call.keywords:
            if kw.arg == 'topic':
                found |= strings(kw.value)
        for d in [n for a in call.args for n in ast.walk(a) if isinstance(n, ast.Dict)]:
            for key, value in zip(d.keys, d.values):
                if isinstance(key, ast.Constant) and key.value in ('topic', 'kind'):
                    found |= strings(value)
        return found

    def test_every_place_that_creates_a_question_has_its_own_words(self):
        places = 0
        for path in (CORE / 'pipeline.py', CORE / 'service.py'):
            for call in calls(path, 'TaskBlocked', 'block', 'ask'):
                where = f'{path.name}:{call.lineno}'
                if ast.unparse(call).startswith('self.questions.ask(task=tid, recipient=recipient'):
                    continue  # Service.block: passes on the words of its callers
                if ast.unparse(call).startswith("self.block(t, ex.kind, ex.reason"):
                    continue  # the words come from the TaskBlocked checked here
                places += 1
                topics = self.topic_of(call)
                service = ast.unparse(call).find("topic=f'service_{ex.kind}'") >= 0
                if service:
                    topics = {'service_auth', 'service_credit', 'service_missing'}
                self.assertTrue(topics, f'{where}: a question without words for the person')
                self.assertLessEqual(topics, set(TOPICS), where)
        self.assertGreater(places, 45)

    def test_questions_are_created_only_in_known_files(self):
        root = CORE.parent
        found = {p.relative_to(root).as_posix() for p in root.rglob('*.py') for _ in calls(p, 'ask')
                 if 'questions.ask(' in p.read_text(encoding='utf-8')}
        self.assertEqual(found, {'core/service.py', 'core/storage.py', 'migrate_v2.py'})

    def test_every_text_is_plain_english_with_choices(self):
        for name in TOPICS:
            q = compose('technical_block', 'Il task è fermo', topic=name)
            texts = [q['summary'], q['recommendation'], *q['alternatives'],
                     q['problem'].split('It asks:')[0]]
            for text in texts:
                with self.subTest(topic=name, text=text):
                    self.assertTrue(text.isascii())
                    self.assertIsNone(INTERNAL_WORDS.search(text))
                    self.assertIsNone(JARGON.search(text))
                    self.assertNotRegex(text, r'[{}]')
            self.assertGreaterEqual(len(q['alternatives']), 2, name)
            self.assertEqual(len(q['alternatives']), len(q['actions']))
            self.assertTrue(q['recommendation'], name)
            self.assertGreaterEqual(len(q['problem'].splitlines()), 2, name)  # what happened and why
            self.assertEqual(q['technical']['problem'], 'Il task è fermo')
            if name != 'agent_stop':
                self.assertNotIn('Il task', q['problem'])
                self.assertIn('Details: Il task è fermo', q['context'])

    def test_no_traceback_in_the_details(self):
        text = 'Before\nTraceback (most recent call last):\n  File "x.py", line 3, in f\n    boom()\nValueError: bad\nAfter'
        q = compose('technical_block', 'Errore nel passo publish: ValueError: bad', text)
        self.assertNotIn('Traceback', q['context'])
        self.assertNotIn('File "', q['context'])
        self.assertNotIn('boom()', q['context'])
        self.assertIn('Before', q['context'])
        self.assertIn('After', q['context'])
        self.assertIn('Traceback', q['technical']['context'])

    def test_answers_by_number_text_or_words(self):
        q = compose('technical_block', 'x', topic='agent_errors')
        self.assertEqual(resolve(q, '2'), (q['alternatives'][1], PAUSE))
        self.assertEqual(resolve(q, ' 1. ')[1], 'retry')
        self.assertEqual(resolve(q, q['alternatives'][1])[1], PAUSE)
        self.assertEqual(resolve(q, 'use 2 columns'), ('use 2 columns', None))
        for bad in ('0', '3', '99'):
            with self.assertRaisesRegex(ValueError, 'from 1 to 2'):
                resolve(q, bad)
        self.assertEqual(resolve({'kind': 'storage_changes', 'alternatives': ['a']}, '3'), ('3', None))
        for kind in ONLY_CHOICES:
            with self.assertRaises(ValueError):
                resolve({**compose(kind, 'x'), 'kind': kind}, 'whatever')

    def test_numeric_options_of_the_ai_are_not_confused_with_the_numbers(self):
        q = compose('agent_stop', 'How many?', alternatives=['2', '1'], topic='agent_stop')
        self.assertEqual(q['alternatives'], ['Value: 2', 'Value: 1'])
        self.assertEqual(resolve(q, '1')[0], 'Value: 2')


class Earlier(unittest.TestCase):
    """Questions saved by the version before V29."""
    LEGACY = {'id': 'Q-001', 'status': 'open', 'created': '2026-12-21T08:05:00Z', 'recipient': 'human', 'task': 'T1',
              'kind': 'technical_block', 'context': '', 'alternatives': [], 'recommendation': '', 'fingerprint': 'f',
              'problem': "Sviluppo: 3 errori consecutivi dell'agente (error); ultimo log /x"}

    def test_recognised_and_translated(self):
        for problem, kind, words in (
                (self.LEGACY['problem'], 'technical_block', 'stopped with an error 3 times'),
                ('Nessuna modifica prodotta per 3 giri consecutivi', 'technical_block', '3 times in a row without'),
                ('Il servizio claude richiede un intervento umano: Sviluppo: auth (x)', 'service',
                 'Claude is not signed in on this computer. Run: claude'),
                ('Il servizio codex richiede un intervento umano: Review: credit (x)', 'service', 'subscription of Codex has ended'),
                ('Branch dev (app) in quarantena: cambiato', 'quarantine', 'branch dev'),
                ('Qualcosa di sconosciuto', 'technical_block', 'A technical problem')):
            with self.subTest(problem=problem):
                q = q_mod.upgrade({**self.LEGACY, 'problem': problem, 'kind': kind})
                self.assertIn(words, q['problem'])
                self.assertIn(problem, q['context'])
                self.assertEqual((q['id'], q['fingerprint']), ('Q-001', 'f'))
                self.assertIs(q_mod.upgrade(q), q)


class EarlierState(Env):
    def test_engine_saves_the_upgraded_questions_and_the_answer_works(self):
        write_json(self.instance / 'questions' / 'questions.json', {'next': 2, 'items': [Earlier.LEGACY]})
        svc = self.service()
        [saved] = read_json(self.instance / 'questions' / 'questions.json')['items']
        self.assertIn('stopped with an error 3 times', saved['problem'])
        self.assertTrue(self.control(svc, 'answer', question='Q-001', text='1')['ok'])
        self.assertEqual(svc.questions.get('Q-001')['answer'], 'Try again.')

    def test_a_saved_answer_of_the_earlier_version_is_still_applied(self):
        svc = self.service()
        t = {**__import__('orchestrator.core.state', fromlist=['x']).new_task_state('T1')}
        svc.block(t, 'technical', 'problema')
        [q] = svc.questions.items('open')
        svc.store.put('answer-journal.json', {'who': 'op', 'args': {'question': q['id'], 'text': 'riprova'}})
        svc.replay_answer()
        self.assertEqual(svc.questions.get(q['id'])['answer'], 'riprova')
        self.assertEqual(svc.store.task('T1')['status'], 'READY')


class Engine(Env):
    def activity(self, svc):
        svc.log.flush()
        return (self.instance / 'logs' / 'activity.log').read_text(encoding='utf-8')

    def blocked(self, **scenario):
        self.set_scenario({'code': [{'exit': 1, 'stderr': 'boom'}], **scenario})
        svc = self.service()
        self.run_ticks(svc, 6)
        [q] = svc.questions.items('open')
        return svc, q

    def test_consecutive_errors(self):
        svc, q = self.blocked()
        self.assertTrue(q['problem'].startswith('The AI assistant "alpha" stopped with an error 3 times in a row.'))
        self.assertIn('3 errors of the agent in a row', q['context'])
        line = next(x for x in self.activity(svc).splitlines() if '  QUESTION' in x)
        self.assertIn('stopped with an error 3 times in a row. Choices: 1) Try again; 2) Pause all work.', line)
        self.assertIn(f"Answer with: ork answer {q['id']}", line)
        note = [json.loads(x) for x in (self.instance / 'notifications.jsonl').read_text(encoding='utf-8').splitlines()][-1]
        self.assertIn('stopped with an error', note['message'])
        self.assertNotIn('errors of the agent', note['message'])

    def test_number_one_tries_again(self):
        svc, q = self.blocked(code=[{'exit': 1, 'stderr': 'boom'}] * 3 + [{'write': {'src/a.txt': 'A'}, 'status': 'DONE'}],
                              review=[{'verdict': 'APPROVED'}])
        self.assertTrue(self.control(svc, 'answer', question=q['id'], text='1')['ok'])
        self.run_ticks(svc, 8)
        self.assertEqual(self.tstate(svc, 'T1')['status'], 'DONE')
        self.assertIn('Try again.', self.prompts('code')[-1])
        self.assertIn('3 errors of the agent in a row', self.prompts('code')[-1])  # the AI keeps the technical text

    def test_pause_choice_pauses_and_work_goes_on_after_resume(self):
        svc, q = self.blocked(code=[{'exit': 1, 'stderr': 'boom'}] * 3 + [{'write': {'src/a.txt': 'A'}, 'status': 'DONE'}],
                              review=[{'verdict': 'APPROVED'}])
        self.assertTrue(self.control(svc, 'answer', question=q['id'], text='2')['ok'])
        self.run_ticks(svc, 3)
        self.assertEqual((svc.svc['status'], len(self.prompts('code'))), ('PAUSED', 3))
        self.assertTrue(self.control(svc, 'resume')['ok'])
        self.run_ticks(svc, 8)
        self.assertEqual(self.tstate(svc, 'T1')['status'], 'DONE')

    def test_only_an_operator_can_choose_the_pause(self):
        data = self.project()
        data['governance']['humans']['lead'] = {'roles': ['technical_lead']}
        write_json(self.instance / 'project.json', data)
        svc, q = self.blocked()
        self.assertFalse(self.control(svc, 'answer', who='lead', question=q['id'], text='2')['ok'])
        self.assertFalse(svc.svc.get('paused'))
        self.assertEqual(svc.questions.get(q['id'])['status'], 'open')
        self.assertTrue(self.control(svc, 'answer', who='lead', question=q['id'], text='1')['ok'])

    def test_wrong_number_leaves_the_question_open(self):
        svc, q = self.blocked()
        result = self.control(svc, 'answer', question=q['id'], text='7')
        self.assertFalse(result['ok'])
        self.assertIn('Type a number from 1 to 2', result['error'])
        self.assertEqual(svc.questions.get(q['id'])['status'], 'open')

    def test_question_of_the_ai_keeps_its_options(self):
        text = 'Report interno\nQUESTION: Quale colore?\nOPTIONS: Blu | Rosso\nRECOMMENDATION: Blu\nSTATUS: STOP'
        svc, q = self.blocked(code=[{'text': text}])
        self.assertTrue(q['problem'].startswith('The AI working on this task needs a decision from you.\n'))
        self.assertIn('It asks: Quale colore?', q['problem'])
        self.assertEqual((q['alternatives'], q['recommendation']), (['Blu', 'Rosso'], 'Blu'))
        self.assertTrue(self.control(svc, 'answer', question=q['id'], text='2')['ok'])
        self.assertEqual(self.tstate(svc, 'T1')['decisions'][-1]['answer'], 'Rosso')

    STOP = 'Report\nQUESTION: Which database?\nRECOMMENDATION: Use SQLite, one file\nSTATUS: STOP'
    THEN_DONE = [{'text': STOP}, {'write': {'src/a.txt': 'A'}, 'status': 'DONE'}]

    def test_suggestion_of_the_ai_reaches_the_ai(self):
        for answer in ('1', 'Yes, but in a folder of its own'):
            with self.subTest(answer=answer):
                self.setUp()
                svc, q = self.blocked(code=self.THEN_DONE, review=[{'verdict': 'APPROVED'}])
                self.assertEqual(q['alternatives'][0], 'Follow the suggestion of the AI.')
                self.assertEqual(q['recommendation'], 'Use SQLite, one file')
                self.assertNotIn('Use SQLite', self.prompts('code')[0])
                self.assertTrue(self.control(svc, 'answer', question=q['id'], text=answer)['ok'])
                self.run_ticks(svc, 8)
                prompt = self.prompts('code')[1]
                self.assertIn('Which database?', prompt)
                self.assertIn('Use SQLite, one file', prompt)
                self.assertIn('Follow the suggestion of the AI.' if answer == '1' else answer, prompt)
                self.assertEqual(self.tstate(svc, 'T1')['status'], 'DONE')

    def test_suggestion_in_a_question_of_the_earlier_version_reaches_the_ai(self):
        svc, q = self.blocked(code=self.THEN_DONE, review=[{'verdict': 'APPROVED'}])
        path = self.instance / 'questions' / 'questions.json'
        data = read_json(path)
        new_fields = ('topic', 'summary', 'actions', 'technical')
        data['items'] = [{**{k: v for k, v in q.items() if k not in new_fields}, 'problem': 'Which database?',
                          'context': 'Report', 'alternatives': [], 'recommendation': 'Use SQLite, one file'}]
        write_json(path, data)
        svc.questions = Questions(self.instance, self.clock, 'demo')
        self.assertTrue(svc.questions.upgraded)
        self.assertTrue(self.control(svc, 'answer', question=q['id'], text='1')['ok'])
        self.run_ticks(svc, 8)
        self.assertIn('Use SQLite, one file', self.prompts('code')[1])

    def test_a_number_as_the_answer_to_the_ai_is_explained(self):
        words = 'A number alone means one of the choices below.'
        _, q = self.blocked(code=[{'text': 'QUESTION: How many columns?\nSTATUS: STOP'}])
        self.assertIn(words, q['problem'])
        self.assertNotIn(words, compose('agent_stop', 'Which?', alternatives=['a', 'b'])['problem'])

    def test_send_back_is_kept_until_the_git_step_is_finished(self):
        svc = self.service()
        svc.tick()
        svc.reap()
        t = self.tstate(svc, 'T1')
        t.update(step='publish', publish_journal={'prev': t['expected_head'], 'paths': ['src/a.txt']})
        svc.block(t, 'technical', 'x', {'topic': 'checks_changed_files'})
        [q] = svc.questions.items('open')
        self.assertTrue(self.control(svc, 'answer', question=q['id'], text='2')['ok'])
        t = self.tstate(svc, 'T1')
        self.assertEqual((t['step'], t['redevelop_pending']['by']), ('publish', 'op'))
        self.run_ticks(svc, 10)
        t = self.tstate(svc, 'T1')
        self.assertEqual((len(self.prompts('code')), t['status']), (2, 'DONE'))
        self.assertNotIn('redevelop_pending', t)

    def test_send_back_to_the_ai(self):
        svc = self.service()
        svc.tick()
        svc.reap()
        t = self.tstate(svc, 'T1')
        t.update(step='integrate')
        svc.block(t, 'technical', 'Gate non valido', {'topic': 'gate_invalid'})
        [q] = svc.questions.items('open')
        self.assertTrue(self.control(svc, 'answer', question=q['id'], text='1')['ok'])
        t = self.tstate(svc, 'T1')
        self.assertEqual((t['step'], t['status'], t['verdict']), ('develop', 'READY', None))

    def test_unexpected_error_shows_no_traceback(self):
        svc = self.service()
        svc.pipeline.develop = lambda *a: {}['missing']
        self.run_ticks(svc, 2)
        [q] = svc.questions.items('open')
        self.assertIn('An unexpected error stopped this task while the AI was working on it.', q['problem'])
        for field in ('problem', 'context', 'recommendation'):
            self.assertNotIn('Traceback', q[field])
        self.assertNotIn('Traceback', (self.instance / 'QUESTIONS.md').read_text(encoding='utf-8'))

    def external_change(self):
        svc = self.service()
        svc.tick()
        other = self.root / 'other'
        git(self.root, 'clone', '-q', str(self.remote), str(other))
        git(other, 'switch', '-q', 'dev')
        (other / 'ext.txt').write_text('x')
        git(other, 'add', '.')
        git(other, 'commit', '-qm', 'external')
        git(other, 'push', '-q', 'origin', 'dev')
        self.run_ticks(svc, 6)
        [q] = svc.questions.items('open')
        return svc, q

    def test_changed_branch_accept(self):
        svc, q = self.external_change()
        self.assertIn('is not the one Orkestrator knows', q['problem'])
        self.assertEqual(svc.svc['status'], 'WAITING_HUMAN')
        self.assertFalse(self.control(svc, 'answer', question=q['id'], text='fatto')['ok'])  # would change nothing
        self.assertTrue(self.control(svc, 'answer', question=q['id'], text='1')['ok'])
        self.run_ticks(svc, 14)
        self.assertEqual(self.tstate(svc, 'T1')['status'], 'DONE')

    def test_changed_branch_check_again(self):
        svc, q = self.external_change()
        git(self.root, '--git-dir', str(self.remote), 'update-ref', 'refs/heads/dev', self.base)  # put back by the person
        self.assertTrue(self.control(svc, 'answer', question=q['id'], text='2')['ok'])
        self.assertFalse(svc.svc['quarantined'])
        self.run_ticks(svc, 14)
        self.assertEqual(self.tstate(svc, 'T1')['status'], 'DONE')

    def test_branch_that_cannot_be_accepted_stays_protected(self):
        svc, q = self.external_change()
        git(self.root, '--git-dir', str(self.remote), 'update-ref', '-d', 'refs/heads/dev')
        result = self.control(svc, 'answer', question=q['id'], text='1')
        self.assertFalse(result['ok'])
        self.assertIn('could not be accepted', result['error'])
        self.assertIn('Try again in a few minutes', result['error'])  # the cause may be temporary
        self.assertIsNone(INTERNAL_WORDS.search(result['error']))
        self.assertEqual(svc.questions.get(q['id'])['status'], 'open')
        self.assertIn('app:dev', svc.svc['quarantined'])

    def test_earlier_process(self):
        svc = self.service()
        marker = svc.process_registry / 'old.json'
        write_json(marker, {'owner': 'T1', 'pid': None, 'cwd': str(svc.pipeline.task_dir('T1'))})
        svc.refresh_process_holds()
        [q] = svc.questions.items('open')
        self.assertIn('It goes on by itself', q['problem'])
        result = self.control(svc, 'answer', question=q['id'], text='1')
        self.assertIn('still running', result['error'])
        self.assertTrue(self.control(svc, 'answer', question=q['id'], text='2')['ok'])
        self.assertTrue(svc.svc['paused'])
        self.assertEqual(svc.questions.get(q['id'])['status'], 'open')
        marker.unlink()
        self.assertTrue(self.control(svc, 'answer', question=q['id'], text='1')['ok'])


class Failures(Env):
    """V4UX-08: sign-in, missing program, limit and network are told apart."""

    def run_with(self, stderr=None, command=None, adapter=None):
        data = self.project()
        if command:
            data['agents']['alpha'].update(command=command, commands={})
        if adapter:
            data['agents']['alpha']['adapter'] = adapter
        write_json(self.instance / 'project.json', data)
        self.set_scenario({'code': [{'exit': 1, 'stderr': stderr}] if stderr else [],
                           'review': [{'verdict': 'APPROVED'}]})
        svc = self.service()
        self.run_ticks(svc, 3)
        svc.log.flush()
        activity = (self.instance / 'logs' / 'activity.log').read_text(encoding='utf-8')
        return svc, activity

    def test_not_signed_in(self):
        for adapter, words in (('claude-code', 'Claude is not signed in on this computer. Run: claude (then follow the sign-in).'),
                               ('codex', 'Codex is not signed in on this computer. Run: codex (then follow the sign-in).')):
            with self.subTest(adapter=adapter):
                self.setUp()
                svc, activity = self.run_with('Not logged in. Please run /login', adapter=adapter)
                [q] = svc.questions.items('open')
                self.assertTrue(q['problem'].startswith(words))
                self.assertIn(words, activity)
                self.assertNotIn('subscription limit', activity)
                self.assertEqual(svc.svc['status'], 'WAITING_HUMAN')

    def test_sign_in_answer_never_becomes_a_limit(self):
        svc, _ = self.run_with('Not logged in')
        [q] = svc.questions.items('open')
        svc.svc['paused'] = True  # nothing starts: the state after the answer stays visible
        self.assertTrue(self.control(svc, 'answer', question=q['id'], text='1')['ok'])
        self.assertEqual(svc.services.get('alpha')['status'], 'TEMPORARILY_UNAVAILABLE')
        self.assertTrue(svc.services.usable('alpha'))

    def test_program_not_installed(self):
        svc, activity = self.run_with(command=['v29-no-such-program', '-p'])
        [q] = svc.questions.items('open')
        self.assertIn('The program "v29-no-such-program" is missing', q['problem'])
        self.assertEqual(q['kind'], 'service')
        self.assertEqual(svc.services.get('alpha')['status'], 'REQUIRES_HUMAN')
        self.assertIn('is not installed on this computer', activity)
        self.assertNotIn('subscription limit', activity)

    def test_usage_limit_is_a_wait_without_questions(self):
        svc, activity = self.run_with('usage limit reached')
        self.assertEqual(svc.questions.items('open'), [])
        self.assertEqual(svc.svc['status'], 'WAITING_QUOTA')
        self.assertIn('subscription limit was reached', activity)

    def test_network_problem_is_not_a_limit(self):
        svc, activity = self.run_with('API Error: Unable to connect to API (ECONNREFUSED)')
        self.assertEqual(svc.questions.items('open'), [])
        self.assertEqual(svc.services.get('alpha')['status'], 'TEMPORARILY_UNAVAILABLE')
        self.assertEqual(svc.svc['status'], 'DEGRADED')
        self.assertIn('cannot be reached now. This is not a subscription limit.', activity)
        self.assertNotIn('limit to reset', activity)

    def test_failures_the_adapter_reports_only_as_errors(self):
        class Result:
            kind, exit_code = 'error', 1

            def __init__(self, detail, exit_code=1):
                self.detail, self.exit_code = detail, exit_code
        for detail, code, kind in (
                ('Your access token could not be refreshed because your refresh token was already used. '
                 'Please log out and sign in again.', 1, 'auth'),
                ('warning: x\nERROR: unexpected status 401 Unauthorized: Missing bearer, url: x', 1, 'auth'),
                ('API Error: 401 {"type":"error","error":{"type":"authentication_error"}}', 1, 'auth'),
                ('Invalid API key \u00b7 Please run /login', 1, 'auth'),
                ('API Error: Unable to connect to API (ECONNREFUSED)', 1, 'transient'),
                ('API Error: Connection error.\n', 1, 'transient'),
                ("sh: 1: node: not found", 127, 'missing'),
                ("'node' is not recognized as an internal or external command", 9009, 'missing'),
                ('not found', 1, 'error'), ('boom', 1, 'error'),
                ('connection error in the tests' + ' x' * 400, 1, 'error')):
            with self.subTest(detail=detail[:40]):
                self.assertEqual(failure_kind(Result(detail, code)), kind)

    WORK = ('Your session has expired. Please log in again.',
            'getaddrinfo ENOTFOUND db.example.invalid',
            'Error: connect ECONNREFUSED 127.0.0.1:5432',
            'The login page now says "session expired, log in again" and renews the refresh token.',
            'Test failed: expected 200, got 401 Unauthorized',
            'Error: OAuth token missing in the request',
            'Users who are not signed in see: please use the login button',
            'fetch failed\nconnection error in test_api',
            'Not logged in users now see the home page.',
            'I added the text "API Error: Unable to connect to API" to the page.',
            'API Error: Unable to connect to API (ECONNREFUSED)\nis the message I now handle in client.js')

    def test_work_about_sign_in_and_network_is_an_ordinary_error(self):
        class Result:
            kind, exit_code = 'error', 1
        for text in self.WORK:
            with self.subTest(text=text):
                res = Result()
                res.detail = text
                self.assertEqual(failure_kind(res), 'error')

    def test_work_about_sign_in_does_not_stop_the_service(self):
        svc, _ = self.run_with(self.WORK[0])
        self.run_ticks(svc, 3)
        svc.log.flush()
        activity = (self.instance / 'logs' / 'activity.log').read_text(encoding='utf-8')
        self.assertEqual(svc.questions.items('open')[0]['topic'], 'agent_errors')  # only this task, after its attempts
        self.assertEqual(svc.services.get('alpha')['status'], 'AVAILABLE')
        self.assertNotIn('not signed in', activity)

    def test_names_of_the_assistants(self):
        self.assertEqual(assistant('dev', {'command': ['C:\\Tools\\claude.cmd', '-p']})['who'], 'Claude')
        self.assertEqual(assistant('dev', {'command': ['/usr/local/bin/codex', 'exec']})['who'], 'Codex')
        self.assertEqual(assistant('dev', {'command': ['other']})['signin'], 'Sign in again in the program it uses (other).')

    def test_wait_lines_in_the_log_window(self):
        def told(agent, status):
            return describe({'event': 'service_wait', 'agent': agent, 'level': 'WARN', 'data': {'status': status}},
                            timezone.utc)[1]
        self.assertIn('online copy of the project cannot be reached', told('network:app', 'TEMPORARILY_UNAVAILABLE'))
        self.assertIn('too many requests', told('claude', 'WAITING_RATE_LIMIT'))
        self.assertIn('subscription limit was reached', told('claude', 'WAITING_QUOTA'))


class Commands(V03Case):
    def setUp(self):
        super().setUp()
        qs = Questions(self.instance, FakeClock(), 'demo')
        qs.ask(task='T1', recipient='human', kind='technical_block', topic='protocol_error', values={'n': 3},
               problem='Protocollo code: 3 risposte non valide')
        self.legacy = {**Earlier.LEGACY, 'id': 'Q-002'}
        qs.data['items'].append(self.legacy)
        write_json(qs.path, qs.data)

    def sent(self):
        return [read_json(p)['args'] for p in (self.instance / 'control' / 'inbox').glob('*.json')]

    def test_questions(self):
        self.assertEqual(self.ork('questions'), 0)
        self.assertIn('   1. Ask the AI for its reply again.\n   2. Send the task back to the AI', self.text)
        self.assertIn('Answer with: ork answer Q-001 1   (the number of your choice', self.text)
        self.assertIn('Details: Protocollo code', self.text)
        self.assertLess(self.text.index('Suggested answer'), self.text.index('Details:'))
        self.assertIn('stopped with an error 3 times in a row', self.text)  # saved by the earlier version

    def test_answer_with_the_number(self):
        self.assertEqual(self.ork('answer', 'Q-001', '2'), 0)
        self.assertIn('Your choice: Send the task back to the AI', self.text)
        self.assertEqual(self.sent()[0]['text'], 'Send the task back to the AI, then check and review it again.')

    def test_answer_with_a_wrong_number_sends_nothing(self):
        self.assertEqual(self.ork('answer', 'Q-001', '9'), 2)
        self.assertIn('Type a number from 1 to 3', self.text)
        self.assertEqual(self.sent(), [])

    def test_answer_in_words(self):
        self.assertEqual(self.ork('answer', 'Q-001', 'Use JSON'), 0)
        self.assertEqual(self.sent()[0]['text'], 'Use JSON')

    def test_status_names_the_cause(self):
        for reason, words in (('Sviluppo: auth (x)', 'AI claude: not signed in.'),
                              ('code: missing (x)', 'AI claude: its program was not found.'),
                              ('Review: credit (x)', 'AI claude: its credit or subscription has ended.')):
            self.write_state('services.json', {'claude': {'status': 'REQUIRES_HUMAN', 'reason': reason}})
            self.assertEqual(self.ork('status'), 0)
            self.assertIn(words, self.text)
        self.write_state('services.json', {'network:app': {'status': 'TEMPORARILY_UNAVAILABLE'}})
        self.ork('status')
        self.assertIn('Online copy of the project "app": cannot be reached.', self.text)


if __name__ == '__main__':
    unittest.main()
