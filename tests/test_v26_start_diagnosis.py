"""V26 / V4RC11-X05 (verification V4RC1.3): a start that fails is explained in plain English.

The verifier's script K wrote a plan containing only '{' and ran ork start: the command returned 1
and copied the engine console to the user, "Avvio non riuscito: JSONDecodeError ..." and the
supervisor note "... riavvio tra 10 s". Now:
  * a plan that cannot be read is reported before anything is started;
  * when the engine exits anyway, the console output is never copied: the user gets an operational
    diagnosis (settings, plan, or the engine's own refusal in English) and the place of the logs.
"""
import json

from test_v03_support import FakeProc, V03Case  # noqa: I001  (sets up the test environment first)

CONSOLE = ('2026-12-22T10:00:00+00:00 ERROR    ORCHESTRATOR Avvio non riuscito: JSONDecodeError: '
           'Expecting property name enclosed in double quotes: line 1 column 2 (char 1)\n'
           'Traceback (most recent call last):\n'
           '  File "service.py", line 526, in start\n'
           '2026-12-22T10:00:01+00:00 servizio terminato in modo anomalo (exit 1); riavvio tra 10 s\n')
INTERNAL = ('Avvio', 'JSONDecodeError', 'riavvio', 'Traceback', 'servizio', 'anomalo', 'Expecting')


class Base(V03Case):
    def console(self, text=CONSOLE):
        log = self.instance / 'logs' / 'engine-console.log'
        log.parent.mkdir(exist_ok=True)
        log.write_text(text, encoding='utf-8')

    def assertPlain(self):
        for word in INTERNAL:
            self.assertNotIn(word, self.text)


class BrokenPlan(Base):
    def test_verifier_plan_with_only_a_brace(self):
        (self.instance / 'plan.json').write_text('{', encoding='utf-8')
        self.assertEqual(self.ork('start', '--no-log-window'), 1)
        self.assertEqual(self.popen_calls, [])  # nothing started, nothing retried
        self.assertIn('plan.json', self.text)
        self.assertIn('near line 1, column 2', self.text)
        self.assertPlain()

    def test_variants_of_an_unusable_plan(self):
        for text in ('', '[]', 'null', '{"tasks": null}', '{"tasks": {}}', '"plan"', b'\xff\xfe{'):
            with self.subTest(text=text):
                path = self.instance / 'plan.json'
                path.write_bytes(text if isinstance(text, bytes) else text.encode('utf-8'))
                self.assertEqual(self.ork('start', '--no-log-window'), 1)
                self.assertEqual(self.popen_calls, [])
                self.assertIn('plan.json', self.text)
                self.assertPlain()

    def test_broken_plan_on_disk_does_not_block_an_installed_plan(self):
        # Guard: after the first approval the engine ignores plan.json on disk.
        (self.instance / 'plan.json').write_text('{', encoding='utf-8')
        self.write_state('service.json', {'plan': {'rev': 1, 'sha': 'x'}})
        self.ork('start', '--no-log-window')
        self.assertEqual(len(self.popen_calls), 1)


class EngineExits(Base):
    def setUp(self):
        super().setUp()
        self.proc = FakeProc(code=1)

    def test_console_is_not_copied(self):
        self.console()
        self.assertEqual(self.ork('start', '--no-log-window'), 1)
        self.assertIn('could not start', self.text)
        self.assertIn('logs/orchestrator.log', self.text)
        self.assertIn('engine-console.log', self.text)
        self.assertIn('ork doctor', self.text)
        self.assertPlain()

    def test_plan_broken_after_the_check_is_diagnosed(self):
        # The plan becomes unreadable while the engine starts (the check before launch passed).
        def popen(argv, **kw):
            (self.instance / 'plan.json').write_text('{', encoding='utf-8')
            self.console()
            return self.proc
        self.assertEqual(self.ork('start', '--no-log-window', popen=popen), 1)
        self.assertIn('plan.json) is not a valid plan file (near line 1, column 2)', self.text)
        self.assertPlain()

    def test_settings_broken_while_starting_are_diagnosed(self):
        example = json.loads((self.instance / 'project.json').read_text(encoding='utf-8'))

        def popen(argv, **kw):
            (self.instance / 'project.json').write_text(json.dumps(dict(example, governance=None)),
                                                        encoding='utf-8')
            self.console()
            return self.proc
        self.assertEqual(self.ork('start', '--no-log-window', popen=popen), 1)
        self.assertIn('missing or wrong: governance.', self.text)
        self.assertPlain()

    def test_engine_refusal_in_english_is_shown(self):
        self.console('x ERROR    ORCHESTRATOR Avvio rifiutato: No plan installed. Run start with --approve-plan.\n'
                     'y servizio terminato; riavvio tra 10 s\n')
        self.assertEqual(self.ork('start', '--no-log-window'), 1)
        self.assertIn('No plan installed.', self.text)
        self.assertPlain()

    def test_engine_refusal_in_italian_is_translated(self):
        self.console('x ERROR    ORCHESTRATOR Avvio rifiutato: Piano non valido:\n- T1: dipendenza assente\n')
        self.assertEqual(self.ork('start', '--no-log-window'), 1)
        self.assertIn('The project plan (plan.json) has problems.', self.text)
        self.assertNotIn('dipendenza', self.text)
        self.assertPlain()
