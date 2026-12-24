"""V24 (V4RC1.3): la risposta vale solo per i percorsi mostrati, chiusura di V4RC12-X03.

Variante del verificatore: importazione, modifica di un file, risposta 1, cancellazione di un ALTRO file
mai mostrato, sincronizzazione. Una cancellazione mai mostrata ha impronta None come una voce assente dalla
fotografia: ora si confronta anche l'appartenenza. Stessa regola per lo scarto e per la domanda "rinomina
la cartella". Git reale in cartelle temporanee, agenti e orologio simulati. Modalità local e gdrive.
"""
import unittest

import test_v05_questions as v05q
import test_v05_storage as v05
from orchestrator.core import storage as storage_mod
from orchestrator.core.eventlog import read_events

SPACED = v05.SPACED


class UnseenDeletionLocal(v05.StorageEnv):
    def ask(self, svc, choice):
        self.write('base.txt', 'my edit\n')
        svc.tick()
        [q] = self.storage_questions(svc)
        self.assertNotIn(SPACED, q['problem'])
        self.assertTrue(self.answer(svc, q['id'], choice)['ok'])
        return q

    def test_import_does_not_save_a_deletion_made_after_the_answer(self):
        svc = self.service()
        before = self.origin_git('rev-parse', 'main').strip()
        q = self.ask(svc, '1')
        (self.pdir / SPACED).unlink()  # mai mostrato nella domanda
        svc.tick()
        self.assertEqual(self.origin_git('rev-parse', 'main').strip(), before)  # niente nella storia
        self.assertIn(SPACED, self.origin_files())
        [q2] = self.storage_questions(svc)
        self.assertNotEqual(q2['id'], q['id'])
        self.assertIn('changed again after your answer', q2['problem'])
        self.assertIn(SPACED, q2['problem'])
        self.assertTrue(self.events('storage_recheck'))
        self.assertTrue(self.answer(svc, q2['id'], '1')['ok'])  # mostrata ora: la risposta vale
        svc.tick()
        self.assertNotIn(SPACED, self.origin_files())
        self.assertEqual(self.origin_show('base.txt'), 'my edit\n')

    def test_discard_does_not_act_on_a_deletion_made_after_the_answer(self):
        svc = self.service()
        self.ask(svc, '2')
        (self.pdir / SPACED).unlink()
        svc.tick()
        self.assertEqual(self.read('base.txt'), 'my edit\n')  # nulla eseguito
        self.assertFalse((self.pdir / storage_mod.BACKUP_DIR / 'discarded').exists())
        [q2] = self.storage_questions(svc)
        self.assertIn(SPACED, q2['problem'])

    def test_answer_with_nothing_else_changed_is_still_carried_out(self):
        svc = self.service()
        self.ask(svc, '1')
        svc.tick()
        self.assertEqual(self.origin_show('base.txt'), 'my edit\n')
        self.assertIn(SPACED, self.origin_files())
        self.assertEqual(self.storage_questions(svc), [])


class UnseenDeletionDrive(UnseenDeletionLocal):
    mode = 'gdrive'
    project_folder = v05.GoogleDriveMode.project_folder
    storage_cfg = v05.GoogleDriveMode.storage_cfg
    service = v05.GoogleDriveMode.service


class UnseenDeletionAfterRename(v05q.LinksInHistory):
    """Domanda "rinomina la cartella": i contenuti rinominati valgono, una cancellazione mai mostrata no."""
    # I test ereditati restano in test_v05_questions: qui non si ripetono.
    test_file_with_the_name_of_a_link_replaces_only_the_link = None
    test_folder_with_the_name_of_a_link_is_refused_and_asked = None

    def test_rename_with_an_unseen_deletion_is_asked_again(self):
        before = self.remote_sha('dev')
        (self.pdir / 'linked').mkdir()
        (self.pdir / 'linked' / 'keep.txt').write_text('mine\n', encoding='utf-8')
        self.svc.tick()
        self.choose_import()  # rifiutata: chiede di rinominare la cartella
        q = self.question()
        self.assertIn('Rename that folder', q['problem'])
        (self.pdir / 'linked').rename(self.pdir / 'my linked')
        (self.pdir / 'src' / 'keep.txt').unlink()  # mai mostrato
        self.choose_import()
        self.assertEqual(self.remote_sha('dev'), before)
        self.assertEqual(self.show('src/keep.txt'), 'keep')
        q2 = self.question()
        self.assertNotEqual(q2['id'], q['id'])
        self.assertIn('src/keep.txt', q2['problem'])
        self.assertTrue([r for r in read_events(self.instance / 'logs') if r.get('event') == 'storage_recheck'])

    def test_rename_alone_is_still_accepted(self):
        (self.pdir / 'linked').mkdir()
        (self.pdir / 'linked' / 'keep.txt').write_text('mine\n', encoding='utf-8')
        self.svc.tick()
        self.choose_import()
        (self.pdir / 'linked').rename(self.pdir / 'my linked')
        self.choose_import()
        self.assertEqual(self.show('my linked/keep.txt'), 'mine')
        self.assertEqual(self.show('src/keep.txt'), 'keep')


if __name__ == '__main__':
    unittest.main()
