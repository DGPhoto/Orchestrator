"""V05 (dopo il gate su 225e9bc): la domanda con tre scelte come la legge l'utente in `orch questions`,
e importazione che non scrive mai attraverso i collegamenti simbolici della storia.

Repository Git reali in cartelle temporanee, agenti, orologio e computer simulati, nessuna rete.
"""
import io
import json
import subprocess
import unittest
from datetime import timezone

from helpers import Env, git
from test_v05_storage import StorageEnv
from orchestrator.core import storage as storage_mod
from orchestrator.core.eventlog import read_events
from orchestrator.core.util import write_json
from orchestrator.ui import commands
from orchestrator.ui.activity import describe

CHOICES = ('1 import: keep my changes', '2 discard: restore the approved version', '3 pause: leave everything')
LONG = [f'documents of the project/a rather long folder name {i:02d}/annual report with a long name {i:02d}.txt'
        for i in range(45)]


def orch(instance, home, *args):
    """Il vero comando `orch`, con un computer simulato."""
    out = io.StringIO()
    system = commands.System(platform='linux', env={'NO_COLOR': '1'}, home_dir=home, which=lambda name: None,
                             popen=None, run=None, sleep=lambda s: None, now=lambda: 0.0, stdout=out, stderr=out,
                             open_window=lambda *a, **k: (True, ''), pid_alive=lambda pid: False, tz=timezone.utc)
    code = commands.main(['--instance', str(instance), *args], system)
    return code, out.getvalue()


class QuestionAsShown(StorageEnv):
    def project_folder(self):
        return self.root / ('a project folder with quite a long name ' * 2).strip() / 'My Project'

    def seed_folder(self):
        self.write('base.txt', 'base\n')
        self.write('src/keep.txt', 'keep\n')
        for rel in LONG:
            self.write(rel, 'text\n')

    def shown(self):
        code, text = orch(self.instance, self.root, 'questions')
        self.assertEqual(code, 0)
        return text

    def assert_choices(self, text):
        for choice in CHOICES:
            self.assertIn(choice, text)

    def notices(self):
        lines = (self.instance / 'notifications.jsonl').read_text(encoding='utf-8').splitlines()
        return [json.loads(x)['message'] for x in lines]

    def test_many_long_names_do_not_hide_the_choices(self):
        svc = self.service()
        for rel in LONG:
            self.write(rel, 'my edit\n')
        svc.tick()
        [q] = self.storage_questions(svc)
        text = self.shown()
        self.assert_choices(text)
        self.assertIn('Nothing was overwritten', text)
        self.assertIn('without a review', text)
        self.assertIn('report with a long name 00.txt', text)
        self.assertRegex(text, r'and \d+ more')
        self.assertIn('My Project', text)
        self.assertLessEqual(len(q['problem']), 800)
        for choice in CHOICES:
            self.assertEqual(text.count(choice), 1)  # le scelte non sono ripetute da `orch questions`
        self.assertEqual(len(q['alternatives']), 3)
        self.assertIn(LONG[25], q['context'])  # elenco più lungo in QUESTIONS.md, mai tagliato a metà nome
        self.assertRegex(q['context'], r'\.txt and \d+ more$')
        [notice] = self.notices()
        self.assert_choices(notice)
        [event] = self.events('storage_changes')
        self.assertIn('orch questions', describe(event)[1])

    def test_many_missing_files_show_the_warning_and_the_choices(self):
        svc = self.service()
        for rel in LONG:
            (self.pdir / rel).unlink()
        svc.tick()
        text = self.shown()
        self.assert_choices(text)
        self.assertIn('do not choose 1', text)
        self.assertIn('45 of the 47 project files are missing', text)
        self.assertIn('delete them from the project as well', text)
        self.assertIn('Suggested answer: Choose 3', text)
        [notice] = self.notices()
        self.assertIn('do not choose 1', notice)

    def test_every_form_of_the_question_fits(self):
        svc = self.service()
        for rel in LONG:
            (self.pdir / rel).unlink()
        for reason, words in (('changed', 'changed by hand'), ('conflict', 'could not be combined'),
                              ('link', 'Rename that folder')):
            with self.subTest(reason):
                q = svc.storage._ask(svc.storage.load(), LONG, reason)
                self.assertLessEqual(len(q['problem']), 800)
                self.assert_choices(q['problem'])
                self.assertIn('do not choose 1', q['problem'])
                self.assertIn(words, q['problem'])
                self.assertIn('annual report', q['problem'])

    def test_conflict_shows_the_choices_and_a_way_out(self):
        svc = self.service()
        self.write('src/a.txt', 'mine\n')
        self.until_done(svc)
        svc.tick()
        [q] = self.storage_questions(svc)
        self.answer(svc, q['id'], '1')
        svc.tick()
        text = self.shown()
        self.assertIn('could not be combined', text)
        self.assert_choices(text)
        self.assertIn('Suggested answer: Choose 2', text)  # ripetere 1 darebbe lo stesso conflitto


class PathList(unittest.TestCase):
    def test_list_is_limited_by_length_and_by_number(self):
        self.assertEqual(storage_mod.list_paths(['a.txt', 'b.txt'], 100), 'a.txt, b.txt')
        self.assertEqual(storage_mod.list_paths(['a.txt', 'b.txt', 'c.txt'], 20), 'a.txt and 2 more')
        self.assertTrue(storage_mod.list_paths([f'{i}' for i in range(25)], 800).endswith('19 and 5 more'))
        one = storage_mod.list_paths(['x' * 300 + '/end.txt'], 10)
        self.assertTrue(one.startswith('...') and one.endswith('/end.txt'))
        self.assertLessEqual(len(one), 80)


class LinksInHistory(Env):
    """I collegamenti si creano nell'indice di Git: il test vale anche dove il sistema non li permette."""

    def setUp(self):
        super().setUp()
        self.outside = self.root / 'outside.txt'
        self.outside.write_text('private\n', encoding='utf-8')
        for name, target in (('alias.txt', 'base.txt'), ('away.txt', self.outside.as_posix()), ('linked', 'src')):
            sha = subprocess.run(['git', 'hash-object', '-w', '--stdin'], cwd=self.seed, input=target.encode('utf-8'),
                                 stdout=subprocess.PIPE, check=True).stdout.decode().strip()
            git(self.seed, 'update-index', '--add', '--cacheinfo', f'120000,{sha},{name}')
        git(self.seed, 'commit', '-qm', 'links')
        git(self.seed, 'push', '-q', 'origin', 'main')
        self.base = git(self.seed, 'rev-parse', 'HEAD')
        self.pdir = self.root / 'project folder'
        write_json(self.instance / 'project.json', self.project(
            storage={'mode': 'github', 'project_dir': str(self.pdir), 'scan_seconds': 0}))
        self.svc = self.service()
        self.run_ticks(self.svc, 16)
        self.assertEqual((self.pdir / 'src' / 'a.txt').read_text(encoding='utf-8'), 'A')
        self.assertFalse((self.pdir / 'alias.txt').exists())  # i collegamenti non arrivano nella cartella

    def question(self):
        [q] = [q for q in self.svc.questions.items('open') if q.get('storage')]
        return q

    def tree(self):
        rows = git(self.root, '--git-dir', str(self.remote), 'ls-tree', '-r', 'dev').splitlines()
        return {row.split('\t')[1]: row.split()[0] for row in rows}

    def show(self, rel):
        return git(self.root, '--git-dir', str(self.remote), 'show', f'dev:{rel}').strip()

    def choose_import(self):
        self.assertTrue(self.control(self.svc, 'answer', question=self.question()['id'], text='1')['ok'])
        self.svc.tick()

    def test_file_with_the_name_of_a_link_replaces_only_the_link(self):
        (self.pdir / 'alias.txt').write_text('my alias\n', encoding='utf-8')
        (self.pdir / 'away.txt').write_text('my away\n', encoding='utf-8')
        self.svc.tick()
        self.choose_import()
        self.assertEqual(self.outside.read_text(encoding='utf-8'), 'private\n')  # mai scritto fuori dal clone
        self.assertEqual(self.show('base.txt'), 'base')  # il file puntato non cambia
        self.assertEqual(self.show('alias.txt'), 'my alias')
        self.assertEqual(self.show('away.txt'), 'my away')
        tree = self.tree()
        self.assertEqual((tree['alias.txt'], tree['away.txt'], tree['linked']), ('100644', '100644', '120000'))
        self.svc.tick()
        self.assertEqual((self.pdir / 'alias.txt').read_text(encoding='utf-8'), 'my alias\n')
        self.assertEqual([q for q in self.svc.questions.items('open') if q.get('storage')], [])

    def test_folder_with_the_name_of_a_link_is_refused_and_asked(self):
        before = self.remote_sha('dev')
        (self.pdir / 'linked').mkdir()
        (self.pdir / 'linked' / 'keep.txt').write_text('mine\n', encoding='utf-8')
        (self.pdir / 'base.txt').write_text('my edit\n', encoding='utf-8')
        self.svc.tick()
        first = self.question()['id']
        self.choose_import()
        self.assertEqual(self.remote_sha('dev'), before)  # nessuna importazione, nemmeno parziale
        q = self.question()
        self.assertNotEqual(q['id'], first)
        self.assertIn('Rename that folder', q['problem'])
        self.assertIn('linked/keep.txt', q['problem'])
        self.assertNotIn('base.txt', q['problem'])
        self.assertEqual((self.pdir / 'linked' / 'keep.txt').read_text(encoding='utf-8'), 'mine\n')
        errors = [r for r in read_events(self.instance / 'logs') if r.get('event') == 'storage_error']
        self.assertEqual(errors, [])
        events = [r for r in read_events(self.instance / 'logs') if r.get('event') in ('storage_link', 'storage_conflict')]
        self.assertEqual([r['event'] for r in events], ['storage_link'])  # non un falso "conflitto"
        self.assertEqual(describe(events[0])[0], 'WARN')
        self.assertIn('same name as a link', describe(events[0])[1])
        # Rinominata la cartella, la scelta 1 riesce.
        (self.pdir / 'linked').rename(self.pdir / 'my linked')
        self.choose_import()
        self.assertEqual(self.show('my linked/keep.txt'), 'mine')
        self.assertEqual(self.show('src/keep.txt'), 'keep')
        self.assertEqual(self.show('base.txt'), 'my edit')
        self.assertEqual(self.tree()['linked'], '120000')


if __name__ == '__main__':
    unittest.main()
