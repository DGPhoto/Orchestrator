"""V40: every text that a person can read is in plain English: Details of the questions, technical log, PROGRESS.md,
dashboard.html, reports of the reviews, advanced commands. The Italian texts saved before V40 are still understood.

The instructions for the AI assistants are not shown to a person and stay as they are (docs/V4-V40.md).
"""
import ast
import contextlib
import io
import json
import re
import unittest
from pathlib import Path

from helpers import ROOT, Env, write_json  # noqa: I001  (sets up the test environment first)
from test_v03_support import V03Case
from orchestrator import cli
from orchestrator.adapters import protocol
from orchestrator.core.eventlog import read_events
from orchestrator.core.pipeline import Pipeline
from orchestrator.core.plan import validate_plan
from orchestrator.core.progress_report import _review_summary
from orchestrator.ui import commands
from orchestrator.ui.activity import describe

# Words that are Italian and not English.
ITALIAN = re.compile(
    r"(?i)\b(il|lo|gli|dei|degli|del|dello|della|delle|dal|dalla|dai|nel|nella|nei|sul|sulla|un|una|di|che|è|già|più|"
    r"perché|serve|sono|deve|nessun[oa]?|ogni|questo|questa|progetto|richiesta|domanda|domande|piano|lavoro|modifiche|"
    r"mandato|comando|assente|mancante|valid[oai]|stato|attesa|avvio|errore|fallit[oa]|riuscit[oa]|sviluppo|rifiutat[oa]|"
    r"giro|registro|interrott[oa]|cambiat[oa]|pronto|risposta|approvazione|integrazione|annullat[oa]|occupat[oa]|servizio|"
    r"avviat[oa]|usat[oa]|ambigu[oa]|contraddittori[oe]?|inatteso|atteso|presente|"
    r"numero|intero|perimetri|condivis[ei]|approvazioni|umano|necessario|duplicat[oi]|quarantena|migrazione|durante|sessione|settimana|copia|superata|avanzamento|completat[oi]|aggiornato|tempi|priorità|dettaglio|titolo|passo|motivo|ultimi)\b")
# (file, function, class or variable) with Italian on purpose.
ALLOWED = {
    # Instructions for the AI assistants, never shown to a person. The first three are part of the fingerprint of
    # each task: other words would make the work already checked in existing projects not valid any more.
    'orchestrator/core/pipeline.py': {'DEFAULT_CODER_TEMPLATE', 'DEFAULT_REVIEWER_TEMPLATE', 'STATUS_PROTOCOL',
                                      'conflict_prompt', 'recover_protocol', 'develop', 'no_change', 'review_prompt',
                                      'diagnosis_prompt', 'review'},
    'orchestrator/core/service.py': {'_complete_plan_journal', '_reset_development', 'cmd_plan_change'},
    'orchestrator/adapters/protocol.py': {'_LABEL', 'legacy_fields'},
    # Texts saved by an earlier version, recognised when they are read.
    'orchestrator/core/questions.py': {'EARLIER'},
    'orchestrator/migrate_v2.py': {'HUMAN_ERRORS'},
    'orchestrator/ui/activity.py': {'REFUSED', 'describe'},
    'orchestrator/ui/commands.py': {'REFUSALS', 'START_REFUSALS', 'REFUSED_START', 'INTERNAL_WORDS'},
    'orchestrator/adapters/provider_limits.py': {'SHOWN', 'read_limits'},
    'orchestrator/core/quota_policy.py': {'_WINDOW_NAMES'},
    # The name of a folder of Google Drive.
    'orchestrator/core/storage.py': {'DRIVE_NAMES'},
}
# Calls whose words always reach a person or the technical log: Italian is never allowed there.
SHOWN = {'TaskBlocked', 'BranchQuarantine', 'block', 'ask', 'info', 'warn', 'error', 'ok', 'question', 'note', 'notify',
         'OrchestratorError', 'ProtocolError', 'ConfigError'}


def texts(path):
    """(line, owner, inside a call of SHOWN, text) of each string that is not a comment for developers."""
    tree = ast.parse(path.read_text(encoding='utf-8'))
    skip = {id(n.body[0].value) for n in ast.walk(tree)
            if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef)) and n.body and isinstance(n.body[0], ast.Expr)}
    out = []

    def walk(node, owner, shown):
        for child in ast.iter_child_nodes(node):
            name, seen = owner, shown
            if isinstance(child, (ast.FunctionDef, ast.ClassDef)):
                name = child.name
            elif isinstance(child, ast.Assign) and not owner:
                name = getattr(child.targets[0], 'id', '')
            elif isinstance(child, ast.Call):
                func = child.func
                called = func.attr if isinstance(func, ast.Attribute) else getattr(func, 'id', '')
                seen = shown or called in SHOWN
            elif isinstance(child, ast.keyword) and child.arg == 'feedback':
                seen = False            # for the AI
            if isinstance(child, ast.Constant) and isinstance(child.value, str) and id(child) not in skip:
                out.append((child.lineno, name, seen, child.value))
            walk(child, name, seen)
    walk(tree, '', False)
    return out


class Sources(unittest.TestCase):
    def test_no_italian_text_in_the_program(self):
        used = set()
        for path in sorted([*ROOT.glob('orchestrator/**/*.py'), *ROOT.glob('supervisor_runtime/*.py'), ROOT / 'install.py']):
            rel = path.relative_to(ROOT).as_posix()
            found = []
            for line, owner, shown, text in texts(path):
                if ITALIAN.search(text):
                    if owner in ALLOWED.get(rel, ()) and not shown:
                        used.add((rel, owner))
                    else:
                        found.append(f'{line} ({owner}): {text[:80]!r}')
            self.assertEqual(found, [], rel)
        self.assertEqual({(f, o) for f, names in ALLOWED.items() for o in names} - used, set(), 'no longer needed')

    def test_the_check_really_reads_the_words(self):
        self.assertTrue(ITALIAN.search('Clone di integrazione non pulito'))
        self.assertIsNone(ITALIAN.search('The integration clone has uncommitted changes'))


class WhatAPersonReads(Env):
    def english(self, name, text):
        found = [line for line in str(text).splitlines() if ITALIAN.search(line.replace('Mandato T1', ''))]
        self.assertEqual(found, [], name)

    def look_at_everything(self, svc):
        svc.log.flush()
        svc.reports(force=True)
        for q in svc.questions.items():
            for field in ('problem', 'context', 'recommendation', 'consequences'):
                self.english(f"{q['id']} {field}", q[field])
            self.english('technical', q['technical'])
            self.assertNotRegex(q['context'], r'\{"|\[\{', 'never the raw record')
        seen = {}
        for pattern in ('*.md', '*.html', 'reports/**/*.md', 'logs/orchestrator.log', 'logs/activity.log'):
            for path in self.instance.glob(pattern):
                seen[path.name] = path.read_text(encoding='utf-8')
                self.english(path.name, seen[path.name])
        return seen

    def test_a_task_from_the_start_to_the_end(self):
        svc = self.service()
        self.run_ticks(svc, 10)
        self.assertEqual(self.tstate(svc, 'T1')['status'], 'DONE')
        seen = self.look_at_everything(svc)
        self.assertIn('# Progress – ', seen['PROGRESS.md'])
        self.assertIn('## Completed', seen['PROGRESS.md'])
        self.assertIn('<title>Orkestrator – ', seen['dashboard.html'])
        gates = [text for name, text in seen.items() if text.startswith('# Automatic review')]
        self.assertTrue(gates, 'the report of the review is one of the files checked')
        self.assertIn('This is not a human approval', gates[0])
        self.assertIn('step develop started', seen['orchestrator.log'])

    def test_summary_of_a_review_without_the_header_of_the_engine(self):
        words = 'The greeting is right and the test covers it.'
        self.set_scenario({'code': [{'write': {'src/a.txt': 'A'}, 'status': 'DONE'}],
                           'review': [{'verdict': 'APPROVED', 'report': words + '\n\nMore text.'}]})
        svc = self.service()
        self.run_ticks(svc, 10)
        report = self.tstate(svc, 'T1')['report']
        self.assertTrue(report.startswith('# Automatic review ('), 'the header really written by the engine')
        self.assertEqual(_review_summary(report, lambda text, one_line: text), words)
        earlier = ('# Gate automatico (claude)\n\n- Task: T1\n- Verdetto: **APPROVED**\n'
                   '- Non è approvazione umana né autorizzazione al merge.\n\n' + words + '\n')
        self.assertEqual(_review_summary(earlier, lambda text, one_line: text), words, 'reports already saved')

    def test_replies_that_cannot_be_understood(self):
        self.set_scenario({'code': [{'raw': 'STATUS: DONE\nSTATUS: STOP'}] * 6, 'review': []})
        svc = self.service()
        self.run_ticks(svc, 12)
        self.assertTrue(svc.questions.items('open'))
        self.look_at_everything(svc)

    def test_checks_that_keep_failing(self):
        data = self.project()
        data['validation']['steps'] = [{'name': 'check', 'command': data['validation']['steps'][0]['command'][:1]
                                        + ['-c', 'print("the greeting is wrong"); raise SystemExit(3)']}]
        write_json(self.instance / 'project.json', data)
        self.set_scenario({'code': [{'write': {'src/a.txt': str(n)}, 'status': 'DONE'} for n in range(20)],
                           'review': [{'verdict': 'STOP', 'report': 'The greeting has a mistake.'}] * 5})
        svc = self.service()
        self.run_ticks(svc, 30)
        [q] = svc.questions.items('open')
        self.assertEqual(q['topic'], 'validation_stagnation')
        self.assertIn('Failed check "check" (exit code 3):', q['context'])
        self.assertIn('the greeting is wrong', q['context'])
        self.look_at_everything(svc)

    def test_a_refused_request_has_its_reason_in_the_activity(self):
        svc = self.service()
        self.assertFalse(self.control(svc, 'answer', question='Q-099', text='x')['ok'])
        self.look_at_everything(svc)
        [event] = [e for e in read_events(self.instance / 'logs') if e.get('event') == 'operator_command']
        self.assertIn('Your request was refused. Reason: This question does not exist.', describe(event)[1]
                      if isinstance(describe(event), tuple) else str(describe(event)))


class FailedChecks(unittest.TestCase):
    def test_short_readable_lines(self):
        long = '\n'.join(f'line {n}' for n in range(40))
        text = Pipeline.failed_checks({'validation': [
            {'name': 'style', 'exit': 0, 'tail': 'fine'}, {'name': 'tests', 'exit': 1, 'tail': long, 'log': 'logs/x.log',
                                                          'progress': {'hash': 'abc'}}]})
        self.assertEqual(text.splitlines()[0], 'Failed check "tests" (exit code 1):')
        self.assertEqual(text.splitlines()[-2:], ['  line 39', 'Complete output: logs/x.log'])
        self.assertNotIn('line 5\n', text)
        self.assertNotIn('fine', text)
        self.assertNotIn('hash', text)
        self.assertEqual(Pipeline.failed_checks({}), '')


class EarlierTexts(V03Case):
    """Files written before V40: what they say is still recognised, and shown in English."""

    def test_reasons_of_refused_requests(self):
        for old, new in (('domanda inesistente', 'the question does not exist'),
                         ('hash del piano diverso da quello atteso: riletto il piano corrente?',
                          'the plan is not the expected one: read the present plan again'),
                         ('Attendere la fine dei passi in corso', 'Wait for the running steps to end'),
                         ('Processi da riconciliare prima della risposta', 'Earlier processes must end before the answer'),
                         ('modalità protetta: sono ammessi i comandi di arresto e riconciliazione',
                          'protected mode: only the commands to stop and to reconcile are accepted')):
            self.assertEqual(commands.refusal(old), commands.refusal(new))
            self.assertNotIn('could not apply it now', commands.refusal(new))

    def record(self, event, message, **data):
        return {'ts': '2026-01-01T00:00:00Z', 'event': event, 'level': 'WARNING', 'message': message, 'data': data}

    def test_lines_of_the_activity(self):
        for old, new in (
                (self.record('operator_command', 'Comando answer da op: rifiutato (domanda inesistente)'),
                 self.record('operator_command', 'Command answer from op: refused (the question does not exist)')),
                (self.record('operator_command', 'Comando pause da x: rifiutato (non autorizzato) (Unknown identity \'x\')'),
                 self.record('operator_command', 'Command pause from x: refused (not authorized) (Unknown identity \'x\')')),
                (self.record('agent_error', 'T1: Sviluppo non riuscito (timeout); nuovo tentativo'),
                 self.record('agent_error', 'T1: Development failed (timeout); trying again'))):
            self.assertEqual(describe(old), describe(new))
        self.assertIn('it took too long', str(describe(new)))

    def test_reasons_of_a_refused_start(self):
        for old, new in (('Piano non valido:', 'The plan is not valid:'),
                         ('Piano installato non valido', 'The installed plan is not valid'),
                         ('Configurazione o stato non leggibile: x', 'Settings or saved state not readable: x'),
                         ('Metadati del piano installato mancanti', 'The data of the installed plan is missing or not valid')):
            english = commands.start_refusal([f'Avvio rifiutato: {old}'])
            self.assertTrue(english)
            self.assertIsNone(ITALIAN.search(english))
            self.assertEqual(commands.start_refusal([f'Start refused: {new}']), english, new)

    def test_every_reason_of_the_engine_to_refuse_a_start_is_explained(self):
        for reason in ('The plan is not valid:\n- x', 'The installed plan is not valid: x',
                       'The installed plan does not match its recorded revision',
                       'The installed plan is missing: restore the state folder, do not install the plan again'):
            english = commands.start_refusal([f'Start refused: {" ".join(reason.split())}'])
            self.assertTrue(english, reason)
            self.assertIsNone(ITALIAN.search(english))

    def test_the_last_start_in_an_earlier_activity_log(self):
        self.write_activity('2026-12-23 00:20:00 +01:00  ERROR     Old problem.',
                            '2026-12-23 00:21:00 +01:00  INFO      Orchestrator started.')
        self.assertEqual(self.ork('status'), 0)
        self.assertNotIn('Old problem', self.text)


class ContradictoryReply(unittest.TestCase):
    """A repeated reply never hides a contradiction of the first one. The decision does not depend on the words of
    the error: before V40 it did, on words in Italian."""

    def check(self, text, structured=None):
        protocol.check_recovered_code({'text': text, 'structured': structured}, {'status': 'DONE', 'report': text})

    def test_only_a_person_can_clarify(self):
        for text in ('{"status": "DONE", "status": "STOP"}', '```json\n{"status": "DONE", "status": "STOP"}\n```',
                     '```json\n{"status": "DONE"}\n```\n```json\n{"status": "STOP"}\n```',
                     'STATUS: DONE\nSTATUS: STOP', 'STATUS: DONE or STOP', 'STATUS: DONE STATUS: STOP',
                     'STATUS: DONE\nQUESTION: one\nQUESTION: two'):
            with self.subTest(text=text), self.assertRaisesRegex(protocol.ProtocolError, 'a person must clarify it'):
                self.check(text)
        with self.assertRaisesRegex(protocol.ProtocolError, 'contradict each other'):
            self.check('STATUS: DONE', {'status': 'STOP'})

    def test_a_reply_that_was_only_malformed_can_be_repeated(self):
        for text in ('STATUS: maybe\nI changed the greeting of the page.', '{"status": \nI changed the greeting of the page.'):
            self.check(text)


class AdvancedCommands(unittest.TestCase):
    def test_help_of_the_advanced_commands(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as end:
            cli.main(['--help'])
        self.assertEqual(end.exception.code, 0)
        self.assertIsNone(ITALIAN.search(out.getvalue()))
        self.assertIn('ork help', out.getvalue())

    def test_problems_of_a_plan_and_of_a_reply(self):
        project = json.loads((ROOT / 'examples' / 'generic' / 'project.json').read_text(encoding='utf-8'))
        shown = [str(validate_plan({'schema_version': 2, 'tasks': tasks}, project))
                 for tasks in ([], [{'id': 'T1'}], [{'id': 'T1', 'depends_on': ['T1', 'T9'], 'allowed_paths': ['../x']}] * 2)]
        self.assertTrue(all(len(text) > 20 for text in shown), shown)
        for text in ('', 'STATUS: DONE\nSTATUS: STOP', 'STATUS: maybe', 'STATUS: STOP', '{"status": 1}', '{'):
            with self.assertRaises(protocol.ProtocolError) as ex:
                protocol.normalize_code(text)
            shown.append(str(ex.exception))
        for text in shown:
            self.assertIsNone(ITALIAN.search(text), text)


if __name__ == '__main__':
    unittest.main()
