"""V17: doctor probe (X03), last error in long logs (X04), plain English messages (X05),
question hints in the activity log (X06), answer file encoding (X07), status length (X10)."""
import json
import os
import random
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_v03_support import ROOT, V03Case  # noqa: I001  (sets up the test environment first)
from helpers import Env, write_json
from orchestrator.core.eventlog import read_events
from orchestrator.ui import commands
from orchestrator.ui.activity import describe

ITALIAN = ('Configurazione', 'mancante', 'obbligatorio', 'almeno', 'non è', 'valido', 'Richiesta', 'protetta',
           'domanda', 'riconciliare')


class DoctorProbe(unittest.TestCase):
    """X03: the write check never truncates or removes a file it did not create."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)

    def names(self):
        return [f'.ork-doctor-{os.getpid()}.tmp']

    def test_existing_file_with_the_old_probe_name_is_kept(self):
        for name in self.names():
            (self.folder / name).write_bytes(b'keep')
        self.assertTrue(commands._writable(self.folder))
        for name in self.names():
            self.assertEqual((self.folder / name).read_bytes(), b'keep')
        self.assertEqual(sorted(p.name for p in self.folder.iterdir()), sorted(self.names()))

    def test_link_with_the_old_probe_name_is_not_followed(self):
        target = self.folder / 'elsewhere.txt'
        target.write_bytes(b'precious')
        try:
            for name in self.names():
                os.symlink(target, self.folder / name)
        except (OSError, NotImplementedError) as ex:  # Windows without the link privilege
            self.skipTest(f'symbolic links not available: {ex}')
        self.assertTrue(commands._writable(self.folder))
        self.assertEqual(target.read_bytes(), b'precious')
        for name in self.names():
            self.assertTrue((self.folder / name).is_symlink())

    def test_nothing_is_left_behind_and_missing_folders_use_parent(self):
        self.assertTrue(commands._writable(self.folder / 'not' / 'yet'))
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_unwritable_folder(self):
        with patch('orchestrator.ui.commands.tempfile.mkstemp', side_effect=PermissionError('denied')):
            self.assertFalse(commands._writable(self.folder))


class LongLog(V03Case):
    """X04: the last error is found in the whole log, read from the end in blocks."""
    ERROR = '2026-03-01 10:00:00 +00:00  ERROR     This step failed.'
    INFO = '2026-03-01 10:01:00 +00:00  INFO      Work started.'

    def test_error_older_than_256_kib_is_found(self):
        self.write_activity(self.ERROR, *[self.INFO] * 6000)
        self.assertGreater((self.instance / 'logs' / 'activity.log').stat().st_size, 262144)
        self.assertEqual(self.ork('status'), 0)
        self.assertIn('Last error: ' + self.ERROR, self.text)

    def test_no_error_in_whole_log(self):
        self.write_activity(*[self.INFO] * 6000)
        self.assertEqual(self.ork('status'), 0)
        self.assertIn('Last error: none', self.text)

    def test_log_lines_come_from_the_end_without_reading_whole_file(self):
        lines = [f'2026-03-01 10:01:00 +00:00  INFO      Line {i}.' for i in range(6000)]
        self.write_activity(*lines)
        size = (self.instance / 'logs' / 'activity.log').stat().st_size
        real_open = open
        read = []

        class Counting:
            def __init__(self, f):
                self.f = f

            def __getattr__(self, name):
                return getattr(self.f, name)

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return self.f.__exit__(*exc)

            def read(self, n=-1):
                data = self.f.read(n)
                read.append(len(data))
                return data

        def counting_open(path, mode='r', *args, **kw):
            f = real_open(path, mode, *args, **kw)
            return Counting(f) if str(path).endswith('activity.log') and 'b' in mode else f

        with patch('builtins.open', counting_open):
            self.assertEqual(self.ork('log', '--no-follow', '--lines', '3'), 0)
        self.assertEqual(self.out.getvalue().splitlines(), lines[-3:])
        self.assertLess(sum(read), size // 2)

    def test_backwards_reader_matches_forward_split(self):
        rng = random.Random(17)
        pieces = ['a', 'é', '€', '😀', ' ', '\r\n', '\n', 'ERROR']
        for _ in range(200):
            text = ''.join(rng.choice(pieces) for _ in range(rng.randint(0, 60)))
            data = text.encode('utf-8')
            expected = [x.rstrip('\r') for x in text.split('\n')]
            if text.endswith('\n') or not text:
                expected.pop()
            for block in (1, 2, 3, 7, 64):
                with tempfile.TemporaryFile() as f:
                    f.write(data)
                    got = list(commands.lines_backwards(f, len(data), block))
                self.assertEqual(got[::-1], expected, (text, block))


class PlainEnglish(V03Case):
    """X05: no internal diagnosis in Italian and no --as advice in the simple commands."""

    def settings(self, **governance):
        data = json.loads((ROOT / 'examples' / 'generic' / 'project.json').read_text(encoding='utf-8'))
        data['governance'] = governance
        (self.instance / 'project.json').write_text(json.dumps(data), encoding='utf-8')

    def assertPlain(self, text):
        for word in ITALIAN + ('--as',):
            self.assertNotIn(word, text)

    def test_doctor_names_wrong_settings_in_english(self):
        (self.instance / 'project.json').write_text('{}', encoding='utf-8')
        self.assertEqual(self.ork('doctor'), 1)
        self.assertPlain(self.text)
        for key in ('project.id', 'repositories', 'agents', 'roles.author'):
            self.assertIn(key, self.text)

    def test_broken_json_points_to_the_place(self):
        (self.instance / 'project.json').write_text('{\n  "project": ,\n}', encoding='utf-8')
        self.assertEqual(self.ork('pause'), 2)
        self.assertPlain(self.text)
        self.assertIn('near line 2', self.text)

    def test_unknown_default_identity_suggests_a_settings_change(self):
        self.settings(default_human='absent')
        self.assertEqual(self.ork('pause'), 2)
        self.assertPlain(self.text)
        self.assertIn('"absent"', self.text)
        self.assertIn('default_human', self.text)

    def test_identity_without_role(self):
        self.settings(humans={'human': {'roles': ['viewer']}})
        self.assertEqual(self.ork('pause'), 2)
        self.assertPlain(self.text)
        self.assertIn('operator', self.text)

    def test_engine_refusals_are_translated(self):
        for error, expected in [
                ("'guest' is not authorized. Use --as with an identity in governance.humans that has one of "
                 "these roles: operator.", 'give "guest" one of these roles: operator'),
                ("Unknown identity 'x'. Use --as with an ID from governance.humans.", '"x" is not in the list'),
                ('modalità protetta: sono ammessi i comandi di arresto e riconciliazione', 'paused for safety'),
                ('Processi da riconciliare prima della risposta', 'closes by itself'),
                ("'op' cannot answer this question. Use --as with the recipient (product_owner), an identity "
                 "with that role, or an operator.", 'the role "product_owner"'),
                ('KeyError: \'x\'', 'technical log'),
                ('domanda già closed', 'already answered')]:
            text = commands.refusal(error)
            self.assertIn(expected, text)
            self.assertPlain(text)
        self.assertEqual(commands.refusal('not allowed'), 'not allowed')

    def test_menu_project_settings_message(self):
        from orchestrator.ui import menu
        (self.instance / 'project.json').write_text('{}', encoding='utf-8')
        m = menu.Menu(type('A', (), {'instance': str(self.instance)})(), self.system())
        with self.assertRaises(commands.Stop) as caught:
            m.do_project()
        self.assertPlain(str(caught.exception))


class AnswerFile(V03Case):
    """X07: a file that is not UTF-8 is explained, nothing is sent."""

    def test_not_utf8(self):
        bad = self.root / 'answer.txt'
        bad.write_bytes(bytes([255]))
        self.assertEqual(self.ork('answer', 'Q-1', '--file', str(bad)), 2)
        self.assertIn('UTF-8', self.text)
        self.assertNotIn('Traceback', self.text)
        self.assertFalse((self.instance / 'control' / 'inbox').exists())


class StatusLength(V03Case):
    """X10: status never has more than eight lines; extra AI services are grouped."""

    def services(self, n, status='WAITING_QUOTA'):
        self.write_state('services.json', {f'ai{i}': {'status': status} for i in range(n)})

    def lines(self):
        self.assertEqual(self.ork('status'), 0)
        return self.out.getvalue().splitlines()

    def test_four_services(self):
        self.services(4)
        lines = self.lines()
        self.assertLessEqual(len(lines), commands.STATUS_LINES)
        self.assertIn('AI ai0: subscription limit reached.', lines)
        self.assertIn('AI: 2 more services are limited or unavailable.', lines)

    def test_three_services_fit(self):
        self.services(3)
        lines = self.lines()
        self.assertEqual(len(lines), 8)
        self.assertEqual(sum(line.startswith('AI ai') for line in lines), 3)

    def test_safe_mode_and_many_services_needing_attention(self):
        self.write_state('service.json', {'safe_mode': {'reason': 'x'}})
        self.services(9, 'REQUIRES_HUMAN')
        lines = self.lines()
        self.assertLessEqual(len(lines), commands.STATUS_LINES)
        self.assertIn('AI: 8 more services are limited or unavailable. Some need your attention. '
                      'See: ork questions', lines)


class QuestionHints(unittest.TestCase):
    """X06: the log names the question and the right action; a process check is not an answer."""

    def test_process_hold_names_question_without_answer_advice(self):
        level, phrase = describe({'event': 'process_hold', 'task': 'T1', 'data': {'question': 'Q-003'}})
        self.assertEqual(level, 'QUESTION')
        self.assertIn('Q-003', phrase)
        self.assertIn('ork questions', phrase)
        self.assertIn('resumes by itself', phrase)
        self.assertNotIn('Answer with', phrase)

    def test_waiting_human_and_question_without_id_suggest_questions_command(self):
        for record in ({'event': 'status', 'data': {'status': 'WAITING_HUMAN'}}, {'event': 'blocked'}):
            self.assertIn('ork questions', describe(record)[1])


class EngineProcessHold(Env):
    def test_engine_passes_question_id(self):
        svc = self.service()
        write_json(svc.process_registry / 'old.json', {'owner': 'T1', 'pid': None,
                                                       'cwd': str(svc.pipeline.task_dir('T1'))})
        svc.refresh_process_holds()
        [q] = [q for q in svc.questions.open_for('T1') if q.get('kind') == 'process_recovery']
        [record] = [r for r in read_events(self.instance / 'logs') if r.get('event') == 'process_hold']
        self.assertEqual(record['data']['question'], q['id'])
        svc.log.flush()
        activity = (self.instance / 'logs' / 'activity.log').read_text(encoding='utf-8')
        self.assertIn(f'ork questions ({q["id"]})', activity)


if __name__ == '__main__':
    unittest.main()
