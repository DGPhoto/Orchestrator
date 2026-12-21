"""V05 (dopo il gate): esclusioni di file di sistema, temporanei e di lock; errori di scrittura del motore;
cartella non disponibile; messaggi di configurazione in inglese; prefiltro dei file invariati.

Un unico insieme di esclusioni vale per il rilevamento delle modifiche a mano, per l'importazione e per
l'aggiornamento della cartella. Repository Git reali in cartelle temporanee, agenti e orologio simulati.
"""
import errno
import json
import os
import shutil
import unittest
from unittest.mock import patch

from helpers import Env
from test_v05_storage import Crash, StorageEnv
from orchestrator.core import storage as storage_mod
from orchestrator.core.config import ConfigError, load_config
from orchestrator.core.eventlog import read_events
from orchestrator.core.util import read_json, write_json
from orchestrator.ui.activity import describe

SHORTCUT = json.dumps({'url': 'https://docs.google.com/open?id=x', 'doc_id': 'x', 'email': 'someone@example.invalid'})

# Una voce per categoria di file creati "dal sistema" (percorso -> contenuto).
SYSTEM_FILES = {
    # macOS
    '.DS_Store': 'finder',
    'src/.DS_Store': 'finder',
    '._base.txt': 'appledouble',
    '.Spotlight-V100/Store-V2/db': 'index',
    '.Trashes/501/old.txt': 'trash',
    # Windows
    'Thumbs.db': 'thumbs',
    'src/desktop.ini': '[.ShellClassInfo]',
    '$RECYCLE.BIN/S-1-5/$R1.txt': 'recycled',
    # Office / LibreOffice
    '~$Relazione.docx': 'owner',
    'docs/.~lock.Bilancio.ods#': 'lock',
    # editor
    'base.txt.swp': 'swap',
    '.base.txt.swo': 'swap',
    'base.txt~': 'backup',
    '.#base.txt': 'emacs',
    # Google Drive e sincronizzazione
    '.tmp.drivedownload/123.part': 'partial',
    '.tmp.driveupload/456.part': 'partial',
    'Piano condiviso.gdoc': SHORTCUT,
    'Conti.gsheet': SHORTCUT,
    # cache
    '__pycache__/mod.cpython-312.pyc': 'bytecode',
    'src/old.pyc': 'bytecode',
}


class Patterns(unittest.TestCase):
    def test_every_default_category_is_excluded(self):
        for rel in SYSTEM_FILES:
            if rel.endswith(('.gdoc', '.gsheet')):
                continue  # escluse in base al contenuto, vedi sotto
            self.assertTrue(storage_mod.is_excluded(rel), rel)
        for rel in ('THUMBS.DB', 'Desktop.ini', 'a/b/.ds_store'):
            self.assertTrue(storage_mod.is_excluded(rel), rel)  # maiuscole indifferenti per i predefiniti
        for rel in ('base.txt', 'src/thumbs.py', 'docs/lock.ods', 'Relazione.docx', 'src/a.swp.txt',
                    'notes/~draft.txt', 'cache/data.txt', 'a b/c.txt', 'docs/àè.txt', 'Piano.gdoc'):
            self.assertFalse(storage_mod.is_excluded(rel), rel)

    def test_drive_shortcuts_only_by_content(self):
        self.assertTrue(storage_mod.is_drive_shortcut('Piano.gdoc', SHORTCUT.encode()))
        self.assertTrue(storage_mod.is_drive_shortcut('a/Conti.GSHEET', b'\xef\xbb\xbf' + SHORTCUT.encode()))
        self.assertFalse(storage_mod.is_drive_shortcut('Piano.gdoc', b'my own notes'))
        self.assertFalse(storage_mod.is_drive_shortcut('Piano.gdoc', b'["not", "a", "shortcut"]'))
        self.assertFalse(storage_mod.is_drive_shortcut('Piano.txt', SHORTCUT.encode()))
        self.assertFalse(storage_mod.is_drive_shortcut('Big.gdoc', b' ' * (storage_mod.SHORTCUT_MAX_BYTES + 1)))

    def test_gitignore_semantics(self):
        ex = storage_mod.Exclusions(['# comment', '', 'build/', '/top.txt', '*.log', '!keep.log',
                                     'docs/**/draft*', 'out/**', 'a?c.txt', 'x[0-9].bin', r'\#hash'])
        yes = ['build/x.o', 'src/build/y.o', 'top.txt', 'app.log', 'src/deep/app.log', 'docs/draft1',
               'docs/a/b/draft.md', 'out/x', 'out/a/b', 'abc.txt', 'x7.bin', '#hash']
        no = ['src/top.txt', 'keep.log', 'build.txt', 'docs2/draft', 'xa.bin', 'out', 'ac.txt']
        for rel in yes:
            self.assertTrue(ex.excluded(rel), rel)
        for rel in no:
            self.assertFalse(ex.excluded(rel), rel)
        self.assertFalse(ex.excluded('build'))  # `build/` vale solo per le cartelle
        self.assertTrue(ex.excluded('build', is_dir=True))
        # Un file dentro una cartella esclusa resta escluso anche con `!` (come in Git).
        self.assertTrue(storage_mod.Exclusions(['build/', '!build/keep.txt']).excluded('build/keep.txt'))
        # I predefiniti si possono riammettere; segreti e cartelle del motore no.
        self.assertFalse(storage_mod.Exclusions(['!*.pyc']).excluded('tool.pyc'))
        for rel in ('.env', 'k.pem', '.git/config', '.orchestrator-backup/x'):
            self.assertTrue(storage_mod.Exclusions(['!' + rel, '!*']).excluded(rel), rel)


class SystemFiles(StorageEnv):
    def plan(self):
        return {'schema_version': 1, 'priorities': ['P0', 'P1', 'P2', 'P3'],
                'tasks': [self.task('T1', ['src/*', '*gitignore', '*.log'])]}

    def drop_system_files(self):
        for rel, text in SYSTEM_FILES.items():
            self.write(rel, text)

    def assert_system_files_untouched(self):
        for rel, text in SYSTEM_FILES.items():
            self.assertEqual(self.read(rel), text, rel)

    def no_changes_reported(self, svc):
        self.assertEqual(self.storage_questions(svc), [])
        self.assertFalse(self.events('storage_changes'))
        for rec in read_events(self.instance / 'logs'):
            text = json.dumps(rec, ensure_ascii=False)
            for rel in SYSTEM_FILES:
                self.assertNotIn(rel, text, rel)

    def test_files_created_by_the_system_raise_no_question_and_are_never_imported(self):
        svc = self.service()
        self.drop_system_files()
        for _ in range(3):
            svc.tick()  # controlli della cartella senza nuove versioni
        self.no_changes_reported(svc)
        self.until_done(svc)
        svc.tick()  # aggiornamento della cartella con i file di sistema presenti
        self.assertEqual(self.read('src/a.txt'), 'A')
        svc.tick()
        self.no_changes_reported(svc)
        self.assert_system_files_untouched()
        # Un file normale dell'utente continua a generare la domanda; l'importazione non porta i file di sistema.
        self.write('my notes.txt', 'notes\n')
        svc.tick()
        [q] = self.storage_questions(svc)
        self.assertIn('my notes.txt', q['problem'])
        for rel in SYSTEM_FILES:
            self.assertNotIn(rel, q['problem'])
        self.assertTrue(self.answer(svc, q['id'], '1')['ok'])
        svc.tick()
        files = self.origin_files()
        self.assertIn('my notes.txt', files)
        for rel in SYSTEM_FILES:
            self.assertNotIn(rel, files)
        self.assert_system_files_untouched()

    def test_system_files_are_left_out_of_the_first_import(self):
        self.drop_system_files()
        svc = self.service()
        files = self.origin_files()
        self.assertIn('base.txt', files)
        for rel in SYSTEM_FILES:
            self.assertNotIn(rel, files)
        svc.tick()
        self.no_changes_reported(svc)

    def test_discard_never_moves_system_files(self):
        svc = self.service()
        self.drop_system_files()
        self.write('base.txt', 'my edit\n')
        svc.tick()
        [q] = self.storage_questions(svc)
        self.assertEqual(q['problem'].count('base.txt'), 1)
        self.answer(svc, q['id'], '2')
        svc.tick()
        self.assertEqual(self.read('base.txt'), 'base\n')
        self.assert_system_files_untouched()

    def test_google_doc_that_is_not_a_shortcut_is_a_user_file(self):
        svc = self.service()
        self.write('Piano.gdoc', 'my own text, not a shortcut\n')
        svc.tick()
        [q] = self.storage_questions(svc)
        self.assertIn('Piano.gdoc', q['problem'])

    def test_storage_ignore_pattern(self):
        cfg = self.project()
        cfg['storage']['ignore'] = ['build/', '*.log']
        write_json(self.instance / 'project.json', cfg)
        self.write('build/out.bin', 'binary')  # presente prima della prima importazione
        self.set_scenario({'code': [{'write': {'src/a.txt': 'A', 'notes.log': 'engine log\n'}, 'status': 'DONE'}],
                           'review': [{'verdict': 'APPROVED'}]})
        svc = self.service()
        self.assertNotIn('build/out.bin', self.origin_files())
        self.write('build/more.bin', 'more')
        self.write('notes.log', 'my log\n')  # mai sovrascritto, anche se la nuova versione lo contiene
        self.until_done(svc)
        svc.tick()
        svc.tick()
        self.assertEqual(self.read('src/a.txt'), 'A')
        self.assertEqual(self.read('notes.log'), 'my log\n')
        self.assertEqual(self.read('build/out.bin'), 'binary')
        self.assertEqual(self.storage_questions(svc), [])
        self.assertFalse(self.events('storage_changes'))

    def test_folder_gitignore_pattern(self):
        self.write('.gitignore', 'output/\n*.tmp\n')
        svc = self.service()
        self.write('output/report.pdf', 'pdf')
        self.write('src/scratch.tmp', 'tmp')
        svc.tick()
        self.assertEqual(self.storage_questions(svc), [])
        self.write('src/real.txt', 'real\n')
        svc.tick()
        [q] = self.storage_questions(svc)
        self.assertIn('src/real.txt', q['problem'])
        self.assertNotIn('output', q['problem'])
        self.assertNotIn('scratch', q['problem'])
        self.answer(svc, q['id'], 'import')
        svc.tick()
        files = self.origin_files()
        self.assertIn('src/real.txt', files)
        self.assertNotIn('output/report.pdf', files)
        self.assertNotIn('src/scratch.tmp', files)

    def test_repository_gitignore_pattern(self):
        self.set_scenario({'code': [{'write': {'src/a.txt': 'A', '.gitignore': 'generated/\n'}, 'status': 'DONE'}],
                           'review': [{'verdict': 'APPROVED'}]})
        svc = self.service()
        self.until_done(svc)
        head = svc.store.integration('app', 'main')['head']
        self.assertFalse((self.pdir / '.gitignore').exists())
        # Prima che la cartella sia aggiornata: il modello viene dalla storia del repository.
        self.assertTrue(svc.storage.exclusions(head).excluded('generated/x.bin'))
        self.assertFalse(svc.storage.exclusions(None).excluded('generated/x.bin'))
        self.write('generated/x.bin', 'x')
        svc.tick()
        self.assertEqual(self.read('src/a.txt'), 'A')
        self.assertEqual(self.read('generated/x.bin'), 'x')
        svc.tick()
        self.assertEqual(self.storage_questions(svc), [])

    def test_file_that_becomes_excluded_is_never_deleted(self):
        self.write('old.log', 'kept\n')
        svc = self.service()
        self.assertIn('old.log', self.origin_files())
        cfg = self.project()
        cfg['storage']['ignore'] = ['*.log']
        write_json(self.instance / 'project.json', cfg)
        svc = self.restart(svc, 'op')
        self.set_scenario({'code': [{'write': {'src/a.txt': 'A'}, 'delete': ['old.log'], 'status': 'DONE'}],
                           'review': [{'verdict': 'APPROVED'}]})
        self.until_done(svc)
        self.assertNotIn('old.log', self.origin_files())
        svc.tick()
        svc.tick()
        self.assertEqual(self.read('src/a.txt'), 'A')
        self.assertEqual(self.read('old.log'), 'kept\n')
        self.assertEqual(self.storage_questions(svc), [])


class EngineWriteErrors(StorageEnv):
    """P2: un errore di scrittura del motore non è una modifica a mano e si riprova."""

    def test_write_error_is_retried_and_never_becomes_a_manual_change(self):
        self.set_scenario({'code': [{'write': {'src/a.txt': 'A', 'src/keep.txt': 'new keep\n'}, 'status': 'DONE'}],
                           'review': [{'verdict': 'APPROVED'}]})
        svc = self.service()
        self.until_done(svc)
        real = storage_mod._replace

        def name_too_long(src, dst):
            if dst.endswith('keep.txt'):
                raise OSError(errno.ENAMETOOLONG, 'File name too long')
            return real(src, dst)
        with patch.object(storage_mod, '_replace', name_too_long):
            svc.tick()
            svc.tick()
        self.assertEqual(self.read('src/a.txt'), 'A')
        self.assertEqual(self.read('src/keep.txt'), 'keep\n')
        st = self.state()
        self.assertTrue(st['exported']['incomplete'])
        self.assertEqual(st['exported']['files']['src/keep.txt'], storage_mod.file_hash(self.pdir / 'src' / 'keep.txt'))
        self.assertEqual(self.storage_questions(svc), [])
        [err] = self.events('storage_error')  # una sola segnalazione, non una per giro
        self.assertIn('src/keep.txt', err['message'] if 'message' in err else json.dumps(err, ensure_ascii=False))
        self.assertEqual(describe(err)[0], 'ERROR')
        svc.tick()  # nuovo tentativo riuscito
        self.assertEqual(self.read('src/keep.txt'), 'new keep\n')
        st = self.state()
        self.assertNotIn('incomplete', st['exported'])
        svc.tick()
        self.assertEqual(self.storage_questions(svc), [])


class FolderNotAvailable(StorageEnv):
    """P3: cartella sparita a runtime (Drive non avviato, disco staccato)."""

    def test_missing_folder_is_reported_not_recreated_and_not_asked(self):
        svc = self.service()
        self.until_done(svc)
        away = self.root / 'disconnected'
        shutil.move(str(self.pdir), str(away))
        for _ in range(3):
            svc.tick()
        self.assertFalse(self.pdir.exists())
        self.assertEqual(self.storage_questions(svc), [])
        [ev] = self.events('storage_unavailable')
        self.assertEqual(describe(ev)[0], 'WARN')
        svc = self.restart(svc, 'op')  # anche al riavvio la cartella non viene ricreata vuota
        svc.tick()
        self.assertFalse(self.pdir.exists())
        self.assertEqual(self.storage_questions(svc), [])
        shutil.move(str(away), str(self.pdir))
        svc.tick()
        self.assertEqual(self.read('src/a.txt'), 'A')
        self.assertEqual(self.storage_questions(svc), [])

    def test_mass_deletion_warns_and_does_not_recommend_import(self):
        svc = self.service()
        for rel in ('base.txt', 'src/keep.txt', 'cartella con spazi/nota del medico.txt',
                    'docs/Relazione finale àèìòù.txt'):
            (self.pdir / rel).unlink()
        svc.tick()
        [q] = self.storage_questions(svc)
        self.assertIn('Warning', q['problem'])
        self.assertIn('do not choose 1', q['problem'])
        self.assertTrue(q['recommendation'].startswith('Choose 3'))

    def test_single_deletion_has_no_warning(self):
        svc = self.service()
        (self.pdir / 'base.txt').unlink()
        svc.tick()
        [q] = self.storage_questions(svc)
        self.assertNotIn('Warning', q['problem'])
        self.assertTrue(q['recommendation'].startswith('Choose 1'))


class PauseIsPersistedFirst(StorageEnv):
    def test_pause_survives_a_crash_while_closing_the_question(self):
        svc = self.service()
        self.write('base.txt', 'my edit\n')
        svc.tick()
        [q] = self.storage_questions(svc)
        real = svc.storage.save

        def crash_on_close(st):
            if st.get('changes') is None:
                raise Crash()
            return real(st)
        with patch.object(svc.storage, 'save', crash_on_close), self.assertRaises(Crash):
            self.answer(svc, q['id'], '3')
        self.assertTrue(read_json(self.instance / 'state' / 'service.json')['paused'])


class Prefilter(unittest.TestCase):
    """P6: i file invariati (dimensione, date, inode) non vengono riletti a ogni controllo."""

    def setUp(self):
        import tempfile
        from pathlib import Path
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / 'a.txt').write_text('a', encoding='utf-8')
        (self.root / 'b.txt').write_text('b', encoding='utf-8')

    def test_unchanged_files_are_not_read_again(self):
        cache = {}
        with patch.object(storage_mod, 'RACY_NS', -10 ** 18):  # file "vecchi": entrano nella cache
            first = storage_mod.scan(self.root, cache=cache)
            with patch.object(storage_mod, 'file_hash', side_effect=AssertionError('read again')):
                self.assertEqual(storage_mod.scan(self.root, cache=cache), first)
            (self.root / 'b.txt').write_text('bb', encoding='utf-8')
            calls = []
            real = storage_mod.file_hash
            with patch.object(storage_mod, 'file_hash', side_effect=lambda p: calls.append(p) or real(p)):
                second = storage_mod.scan(self.root, cache=cache)
        self.assertEqual(len(calls), 1)
        self.assertNotEqual(second['b.txt'], first['b.txt'])
        self.assertEqual(second['a.txt'], first['a.txt'])
        (self.root / 'a.txt').unlink()
        storage_mod.scan(self.root, cache=cache)
        self.assertFalse([k for k in cache if k.endswith('a.txt')])

    def test_recently_changed_files_are_always_read(self):
        cache = {}
        storage_mod.scan(self.root, cache=cache)
        self.assertEqual(cache, {})  # appena scritti: mai fidarsi di dimensione e data


class EnglishConfigMessages(Env):
    """P4: errori di configurazione in inglese, con l'azione da fare."""

    def errors(self, storage, repos=None):
        cfg = self.project(storage=storage)
        if repos is not None:
            cfg['repositories'] = repos
        write_json(self.instance / 'project.json', cfg)
        with self.assertRaises(ConfigError):
            load_config(self.instance)
        errors = storage_mod.apply_defaults(json.loads(json.dumps(cfg)), self.instance)
        self.assertTrue(errors, storage)
        return '\n'.join(errors)

    def test_messages_are_english_and_say_what_to_do(self):
        cases = [
            ({'mode': 'ftp', 'project_dir': 'x'}, None, 'use "github", "gdrive" or "local"'),
            ({'mode': 'local'}, None, 'add the path of the folder'),
            ({'mode': 'local', 'project_dir': 'x'}, None, 'remove this field'),
            ({'mode': 'local', 'project_dir': 'x', 'backup_keep': 0}, None, 'whole number'),
            ({'mode': 'local', 'project_dir': 'x', 'ignore': 'build/'}, None, 'list of patterns'),
            ({'mode': 'local', 'project_dir': 'x', 'branch': 'nope'}, {'app': {'integration_branches': {'main': {}}}},
             'use one of the integration branches of the repository (main)'),
            ({'mode': 'local', 'project_dir': 'x', 'repository': 'other'}, {'app': {}}, 'write the id'),
        ]
        for storage, repos, expected in cases:
            text = self.errors(storage, repos)
            self.assertIn(expected, text, storage)
            for italian in ('obbligatorio', 'togliere', 'deve ', 'indicare', 'intero', 'numero', 'oggetto richiesto'):
                self.assertNotIn(italian, text, storage)

    def test_ignore_is_accepted_and_documented_in_schema(self):
        write_json(self.instance / 'project.json',
                   self.project(storage={'mode': 'github', 'project_dir': 'x', 'ignore': ['build/', '*.log']}))
        self.assertEqual(load_config(self.instance).data['storage']['ignore'], ['build/', '*.log'])
        from helpers import ROOT
        schema = json.loads((ROOT / 'schemas' / 'project.schema.json').read_text(encoding='utf-8'))
        self.assertEqual(schema['properties']['storage']['properties']['ignore']['items'], {'type': 'string'})

    def test_documentation_lists_default_exclusions(self):
        from helpers import ROOT
        doc = (ROOT / 'docs' / 'V4-V05.md').read_text(encoding='utf-8')
        for line in storage_mod.DEFAULT_IGNORE.splitlines():
            if line and not line.startswith('#'):
                self.assertIn(line, doc, line)
        self.assertIn('storage.ignore', doc)


if __name__ == '__main__':
    unittest.main()
