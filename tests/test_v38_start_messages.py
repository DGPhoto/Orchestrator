"""V38: a start that cannot go on is explained in plain English, whatever is wrong in the files.

V4RC15-X08: a number of 5,000 digits in plan.json gave a traceback, a byte FF the name of an exception.
V4RC15-X09: refusals of the engine and names of settings could be shown in Italian ("missing or wrong: il.").
"""
import ast
import io
import json
import re
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

from test_v03_support import ROOT, FakeProc, V03Case  # noqa: I001  (sets up the test environment first)
import test_v04_menu as menu_support
from orchestrator import cli
from orchestrator.core.config import SETTINGS_GROUPS, ConfigError, load_config
from orchestrator.ui import commands, project_files

NUMBER = '8' * 5000
INTERNAL = re.compile(r'Traceback|Error\b|Exceeds|codec|\b(il|deve|devono|obbligatori\w*|mancant\w*|valid[oi]|piano|'
                      r'incoerente|lista|oggetto|agente|non)\b')


class Case(V03Case):
    def setUp(self):
        super().setUp()
        self.example = json.loads((self.instance / 'project.json').read_text(encoding='utf-8'))
        self.coder = self.example['roles']['coder']

    def write(self, name, data):
        (self.instance / name).write_bytes(data if isinstance(data, bytes) else data.encode('utf-8'))

    def settings(self, change):
        data = json.loads(json.dumps(self.example))
        change(data)
        self.write('project.json', json.dumps(data))

    def assertPlain(self, text=None):
        self.assertIsNone(INTERNAL.search(self.text if text is None else text), self.text if text is None else text)


class PlanThatCannotBeRead(Case):
    CASES = (('huge number', '{"tasks": [], "n": %s}' % NUMBER, 'number'),
             ('huge number in a task', '{"tasks": [{"id": %s}]}' % NUMBER, 'number'),
             ('byte FF', b'\xff', 'UTF-8'),
             ('Latin-1 letter', b'{"tasks": [], "x": "citt\xe0"}', 'UTF-8'),
             ('deep nesting', '[' * 100000, 'one inside another'),
             ('open bracket', '{', 'near line 1, column 2'))

    def test_start_and_doctor(self):
        for label, data, hint in self.CASES:
            with self.subTest(label):
                self.write('plan.json', data)
                self.assertEqual(self.ork('start', '--no-log-window'), 1)
                self.assertIn('plan.json', self.text)
                self.assertIn(hint, self.text)
                self.assertPlain()
                self.assertEqual(self.popen_calls, [])
                self.assertEqual(self.ork('doctor'), 1)
                self.assertIn(hint, self.text)
                self.assertPlain()
                self.assertEqual(self.ork('status'), 0)
                self.assertPlain()

    def test_no_permission(self):
        with patch.object(commands.Path, 'read_bytes', side_effect=PermissionError(13, 'denied')):
            text = commands.plan_problem(self.instance)
        self.assertIn('permission', text)
        self.assertPlain(text)


class SettingsThatCannotBeRead(Case):
    CASES = (('huge number', '{"project": %s}' % NUMBER, 'number'), ('byte FF', b'\xff', 'UTF-8'),
             ('open bracket', '{', 'near line 1, column 2'), ('deep nesting', '[' * 100000, 'one inside another'))

    def test_always_a_settings_error(self):
        for label, data, _ in self.CASES:
            with self.subTest(label):
                self.write('project.json', data)
                with self.assertRaises(ConfigError):
                    load_config(self.instance)

    def test_a_file_in_use_is_not_a_wrong_file(self):
        """A reading error can be over in a moment: it stays an OSError, so the supervisor tries again."""
        with patch.object(commands.Path, 'read_bytes', side_effect=PermissionError(13, 'in use')):
            with self.assertRaises(PermissionError):
                load_config(self.instance)

    def test_simple_commands(self):
        for label, data, hint in self.CASES:
            for command, code in (('start', 2), ('pause', 2), ('doctor', 1)):
                with self.subTest(label, command=command):
                    self.write('project.json', data)
                    self.assertEqual(self.ork(command), code)
                    self.assertIn('project.json', self.text)
                    self.assertIn(hint, self.text)
                    self.assertPlain()

    def engine(self, *args):
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(out):
            return cli.main(['--instance', str(self.instance), *args]), out.getvalue()

    def test_engine_start_has_no_traceback(self):
        """The command behind ork start: also a direct start of version 3, with and without the approval."""
        for label, data, _ in self.CASES:
            for args in (('start',), ('start', '--approve-plan'), ('supervise', '--approve-plan')):
                with self.subTest(label, args=args):
                    self.write('project.json', data)
                    self.assertEqual(self.engine(*args)[0], 2)

    def test_engine_start_tries_again_after_a_reading_error(self):
        for args in (('start',), ('start', '--approve-plan')):
            with self.subTest(args), patch('orchestrator.core.service.load_config', side_effect=PermissionError(13, 'in use')), \
                    patch('orchestrator.cli.load_config', side_effect=PermissionError(13, 'in use')):
                code, text = self.engine(*args)
                self.assertEqual(code, 1, text)     # 1: the supervisor tries again; 2: it gives up


class NamesOfTheSettings(Case):
    """V4C8B-X03: the names come from the check itself, never from the words of its message."""

    def problems(self):
        coder, reviewer = self.coder, self.example['roles']['reviewer']
        repo = next(iter(self.example['repositories']))
        branch = next(iter(self.example['repositories'][repo]['integration_branches']))
        at = f'repositories.{repo}'
        branches = f'{at}.integration_branches'
        return [
            (lambda d: d['agents'][coder].update(capabilities=[]), f'agents.{coder}.capabilities'),
            (lambda d: d['agents'][reviewer].update(capabilities=[]), f'agents.{reviewer}.capabilities'),
            (lambda d: d['roles'].update(reviewer=coder), 'roles.reviewer'),
            (lambda d: d['roles'].pop('coder'), 'roles.author'),
            (lambda d: d.update(schema_version=2), 'schema_version'),
            (lambda d: d.update(project={}), 'project.id'),
            (lambda d: d['agents'].update({'my agent': d['agents'][coder]}), 'agents'),
            (lambda d: d['repositories'].update({'my repo': d['repositories'][repo]}), 'repositories'),
            (lambda d: d['agents'][coder].update(max_sessions=0), f'agents.{coder}.max_sessions'),
            (lambda d: d['repositories'][repo].pop('url'), f'{at}.url'),
            (lambda d: d['repositories'][repo].update(protected_branches=[branch]), f'{branches}.{branch}'),
            (lambda d: d['repositories'][repo]['integration_branches'].update({branch: 7}), f'{branches}.{branch}'),
            (lambda d: d['repositories'][repo]['integration_branches'][branch].update(start='x'),
             f'{branches}.{branch}.start'),
            (lambda d: d['repositories'][repo]['integration_branches'][branch].update(reports_branch=branch),
             f'{branches}.{branch}.reports_branch'),
            (lambda d: d['repositories'][repo]['integration_branches'].update({'a/b': {}, 'A/B': {}}),
             f'{branches}.A/B'),
            (lambda d: d.update(workers={'development': 0}), 'workers.development'),
            (lambda d: d.update(workers={'validation': 0}), 'workers.validation'),
            (lambda d: d['validation'].update(steps=[7]), 'validation.steps'),
            (lambda d: d['validation'].update(steps=[{'name': 'il test', 'type': 'x', 'command': ['x']}]),
             'validation.steps.il test'),
            (lambda d: d.update(storage={'mode': 'x'}), 'storage.mode'),
        ]

    def test_every_check_names_its_setting(self):
        for change, name in self.problems():
            with self.subTest(name):
                self.settings(change)
                self.assertEqual(self.ork('doctor'), 1)
                shown = re.search(r'are missing or wrong: (.*)\.$', self.text, re.M)
                self.assertIsNotNone(shown, self.text)
                self.assertIn(name, shown.group(1).split(', '))
                self.assertPlain(self.text.replace('il test', ''))
                self.assertEqual(self.ork('pause'), 2)
                self.assertIn(name, self.text)

    def test_empty_settings(self):
        self.write('project.json', '{}')
        self.assertEqual(self.ork('doctor'), 1)
        self.assertIn('project.id, repositories, agents', self.text)
        self.assertPlain()

    def test_message_without_the_name_of_a_setting(self):
        """A check added later without a name gives a general sentence, never a word of its message."""
        text = commands.settings_problem(ConfigError('x', ['il coder deve avere: codice', 'governance: x']))
        self.assertIn('missing or wrong: governance.', text)
        text = commands.settings_problem(ConfigError('Configurazione non valida:\n- il coder deve avere'))
        self.assertPlain(text)

    def test_groups_are_the_ones_of_the_schema(self):
        schema = json.loads((ROOT / 'schemas' / 'project.schema.json').read_text(encoding='utf-8'))
        self.assertLessEqual(set(schema['properties']) - {'$schema'}, set(SETTINGS_GROUPS))


class RefusalsOfTheEngine(Case):
    def refused(self, reason):
        self.proc = FakeProc(code=2)
        log = self.instance / 'logs' / 'engine-console.log'
        log.parent.mkdir(exist_ok=True)
        log.write_text(f'x ERROR    ORCHESTRATOR Avvio rifiutato: {reason}\n', encoding='utf-8')
        self.assertEqual(self.ork('start', '--no-log-window'), 1)
        self.assertIn('logs/orchestrator.log', self.text)

    def test_reasons_of_the_verifier(self):
        for reason in ('Hash o revisione del piano installato incoerente',
                       'Metadati del piano installato mancanti o invalidi'):
            with self.subTest(reason):
                self.refused(reason)
                self.assertIn('saved copy of the approved plan', self.text)
                self.assertPlain()

    def test_unknown_reasons_are_never_shown(self):
        """ASCII, without any word of a list of Italian words: not recognized as English, so not shown."""
        for reason in ('Riavvio impossibile', 'Stato corrotto', 'Configurazione o stato non leggibile: x',
                       'Archivio pieno: liberare spazio'):
            with self.subTest(reason):
                self.refused(reason)
                self.assertNotIn(reason, self.text)
                self.assertPlain()

    def test_every_english_reason_of_the_engine_is_known(self):
        tree = ast.parse((ROOT / 'orchestrator' / 'core' / 'service.py').read_text(encoding='utf-8'))
        reasons = [ast.unparse(n.args[0]).strip('f\'"') for n in ast.walk(tree)
                   if isinstance(n, ast.Call) and getattr(n.func, 'id', '') == 'StartupRefused']
        reasons = [r for r in reasons if not r.startswith('self.')]     # role_error: a refusal of its own
        self.assertGreater(len(reasons), 10)
        for reason in reasons:
            with self.subTest(reason):
                self.assertIsNotNone(commands.start_refusal([f'Avvio rifiutato: {reason}']))

    def test_refused_request(self):
        for error in ('Archivio pieno', 'Operazione sospesa', 'T1: limite superato'):
            with self.subTest(error):
                text = commands.refusal(error)
                self.assertNotIn(error, text)
                self.assertIn('technical log', text)
        for error in ('not allowed', 'The branch dev could not be accepted, so nothing was changed.',
                      'Answer with 1 (import my changes), 2 (discard my changes) or 3 (pause).'):
            self.assertEqual(commands.refusal(error), error)


class ErrorsOfTheDisk(menu_support.MenuCase):
    """V4RC11-X05, residues of the menu and of the guided procedure: no name of an exception."""

    ERRORS = ((OSError(28, 'No space left on device'), 'the disk is full'),
              (PermissionError(13, 'denied', 'state.json'), 'there is no permission'),
              (OSError(5, 'Input/output error'), 'the computer reported an error (number 5)'))

    def test_menu(self):
        self.write_questions({'id': 'Q-001', 'status': 'open', 'problem': 'Go?', 'recipient': 'human'})
        for error, words in self.ERRORS:
            with self.subTest(error=error), patch('orchestrator.cli.post', side_effect=error):
                self.assertEqual(self.session('4', '1', 'Yes', 'y', '0'), 0)
                self.assertIn(f'A file could not be read or written ({words}', self.text)
                self.assertEqual('File: state.json.' in self.text, error.filename is not None)
                self.assertNotRegex(self.text, r'Error\b|Errno|Traceback')
                self.assertEqual(self.menus_shown(), 2)

    def test_guided_procedure(self):
        for error, words in (*self.ERRORS, (ValueError('embedded null byte'), 'the computer reported an error')):
            with self.subTest(error=error):
                self.assertIn(words, project_files.plain_error(error))
                self.assertNotRegex(project_files.plain_error(error), r'Error\b|Errno')


class StartWithoutDisk(Case):
    def test_folder_that_cannot_be_written(self):
        """The launch itself fails before or after the engine is started: never a traceback."""
        with patch.object(commands, 'write_json', side_effect=OSError(28, 'No space left on device')):
            self.assertEqual(self.ork('start', '--no-log-window'), 0)
        self.assertEqual(len(self.popen_calls), 1)
        self.assertIn('already launched', self.text)
        self.assertPlain()
        with patch.object(commands, 'spawn_engine', side_effect=PermissionError(13, 'denied')):
            self.assertEqual(self.ork('start', '--no-log-window'), 1)
        self.assertIn('could not start', self.text)
        self.assertPlain()
        (self.instance / 'logs' / 'engine-console.log').unlink()
        (self.instance / 'logs' / 'engine-console.log').mkdir()
        self.assertEqual(self.ork('start', '--no-log-window'), 1)
        self.assertIn('could not start', self.text)
        self.assertPlain()
