"""V19 (V4RC1.2 X03, X04): una risposta vale solo per ciò che la domanda ha mostrato; una scorciatoia
di Google Drive non entra mai nella storia e non è mai una cancellazione.

Git reale in cartelle temporanee, agenti e orologio simulati, nessuna rete.
"""
import json
import unittest
from unittest.mock import patch

from test_v05_storage import Crash, StorageEnv
from orchestrator.core import storage as storage_mod

SHORTCUT = json.dumps({'url': 'https://docs.google.com/open?id=x', 'doc_id': 'x'})


class AnswerCoversWhatWasShown(StorageEnv):
    """X03: file aggiunti o cambiati dopo la risposta non vengono né spostati né salvati."""

    def ask(self, svc, choice):
        self.write('base.txt', 'my edit\n')
        svc.tick()
        [q] = self.storage_questions(svc)
        self.assertNotIn('later.txt', q['problem'])
        self.assertTrue(self.answer(svc, q['id'], choice)['ok'])
        return q

    def test_discard_leaves_a_file_added_after_the_answer(self):
        svc = self.service()
        q = self.ask(svc, '2')
        self.write('later.txt', 'unsolicited\n')
        svc.tick()
        self.assertEqual(self.read('later.txt'), 'unsolicited\n')  # mai spostato
        self.assertEqual(self.read('base.txt'), 'my edit\n')  # nulla eseguito: la cartella è cambiata
        self.assertFalse((self.pdir / storage_mod.BACKUP_DIR / 'discarded').exists())
        [q2] = self.storage_questions(svc)
        self.assertNotEqual(q2['id'], q['id'])
        self.assertIn('changed again after your answer', q2['problem'])
        self.assertIn('later.txt', q2['problem'])
        self.assertIn('base.txt', q2['problem'])
        self.assertTrue(self.events('storage_recheck'))
        self.assertTrue(self.answer(svc, q2['id'], '2')['ok'])  # la nuova risposta vale per entrambi
        svc.tick()
        self.assertEqual(self.read('base.txt'), 'base\n')
        self.assertFalse((self.pdir / 'later.txt').exists())
        [aside] = list((self.pdir / storage_mod.BACKUP_DIR / 'discarded').iterdir())
        self.assertEqual((aside / 'later.txt').read_text(encoding='utf-8'), 'unsolicited\n')

    def test_discard_leaves_a_file_changed_again_after_the_answer(self):
        svc = self.service()
        self.ask(svc, 'discard')
        self.write('base.txt', 'second edit\n')
        svc.tick()
        self.assertEqual(self.read('base.txt'), 'second edit\n')
        [q2] = self.storage_questions(svc)
        self.assertIn('changed again', q2['problem'])

    def test_import_never_saves_data_that_was_not_shown(self):
        svc = self.service()
        before = self.origin_git('rev-parse', 'main').strip()
        self.ask(svc, '1')
        self.write('later.txt', 'private notes\n')
        self.write('base.txt', 'second edit\n')
        svc.tick()
        self.assertEqual(self.origin_git('rev-parse', 'main').strip(), before)  # niente nella storia
        [q2] = self.storage_questions(svc)
        self.assertIn('later.txt', q2['problem'])
        self.assertTrue(self.answer(svc, q2['id'], '1')['ok'])
        svc.tick()
        self.assertEqual(self.origin_show('later.txt'), 'private notes\n')
        self.assertEqual(self.origin_show('base.txt'), 'second edit\n')

    def test_import_rereads_the_bytes_before_saving(self):
        svc = self.service()
        self.ask(svc, '1')
        before = self.origin_git('rev-parse', 'main').strip()
        real = storage_mod.Storage._confirmed

        def change_after_check(storage, st, changes):
            ok = real(storage, st, changes)
            self.write('base.txt', 'typed during the import\n')
            return ok
        with patch.object(storage_mod.Storage, '_confirmed', change_after_check):
            svc.tick()
        self.assertEqual(self.origin_git('rev-parse', 'main').strip(), before)
        self.assertEqual(self.read('base.txt'), 'typed during the import\n')
        [q2] = self.storage_questions(svc)
        self.assertIn('changed again', q2['problem'])

    def test_unchanged_folder_carries_out_the_answer(self):
        svc = self.service()
        self.ask(svc, '2')
        svc.tick()
        self.assertEqual(self.read('base.txt'), 'base\n')
        self.assertEqual(self.storage_questions(svc), [])
        self.assertFalse(self.events('storage_recheck'))

    def test_answer_saved_by_the_previous_version_is_still_carried_out(self):
        """Compatibilità: una scelta persistita senza fotografia vale se i file elencati sono gli stessi."""
        svc = self.service()
        self.ask(svc, '2')
        st = self.state()
        st['decision'].pop('files')
        st['decision'].pop('rename', None)
        st['changes'].pop('files')
        svc.storage.save(st)
        svc = self.restart(svc)
        svc.tick()
        self.assertEqual(self.read('base.txt'), 'base\n')
        self.assertEqual(self.storage_questions(svc), [])

    def test_crash_while_setting_changes_aside_is_completed_without_asking_again(self):
        svc = self.service()
        self.write('src/keep.txt', 'my keep\n')
        self.ask(svc, '2')
        real = storage_mod._move_aside
        moved = []

        def power_cut(src, dst):
            if 'discarded' in str(dst):
                moved.append(dst)
                if len(moved) == 2:
                    raise Crash()
            return real(src, dst)
        with patch.object(storage_mod, '_move_aside', power_cut), self.assertRaises(Crash):
            svc.tick()
        svc = self.restart(svc)
        svc.tick()
        self.assertEqual(self.read('base.txt'), 'base\n')
        self.assertEqual(self.read('src/keep.txt'), 'keep\n')
        self.assertEqual(self.storage_questions(svc), [])
        [aside] = list((self.pdir / storage_mod.BACKUP_DIR / 'discarded').iterdir())
        self.assertEqual((aside / 'base.txt').read_text(encoding='utf-8'), 'my edit\n')
        self.assertEqual((aside / 'src' / 'keep.txt').read_text(encoding='utf-8'), 'my keep\n')


class DriveShortcutTransition(StorageEnv):
    """X04: un file normale già nella storia che diventa una scorciatoia non è un cambiamento."""

    def save_plain(self, svc):
        self.write('Piano.gdoc', 'my own text\n')
        svc.tick()
        [q] = self.storage_questions(svc)
        self.assertTrue(self.answer(svc, q['id'], '1')['ok'])
        svc.tick()
        self.assertEqual(self.origin_show('Piano.gdoc'), 'my own text\n')

    def test_becoming_a_shortcut_raises_no_question_and_is_never_saved(self):
        svc = self.service()
        self.save_plain(svc)
        self.write('Piano.gdoc', SHORTCUT)
        for _ in range(2):
            svc.tick()
        self.assertEqual(self.storage_questions(svc), [])
        # Un'altra modifica dell'utente: l'importazione non porta la scorciatoia nella storia.
        self.write('notes.txt', 'notes\n')
        svc.tick()
        [q] = self.storage_questions(svc)
        self.assertNotIn('Piano.gdoc', q['problem'])
        self.assertTrue(self.answer(svc, q['id'], '1')['ok'])
        svc.tick()
        self.assertEqual(self.origin_show('notes.txt'), 'notes\n')
        self.assertEqual(self.origin_show('Piano.gdoc'), 'my own text\n')
        self.assertEqual(self.read('Piano.gdoc'), SHORTCUT)

    def test_shortcut_is_never_moved_by_discard_or_by_an_update(self):
        self.set_scenario({'code': [{'write': {'src/a.txt': 'A'}, 'delete': ['Piano.gdoc'], 'status': 'DONE'}],
                           'review': [{'verdict': 'APPROVED'}]})
        self.write('Piano.gdoc', 'my own text\n')
        svc = self.service()  # già nella prima versione come file normale
        self.write('Piano.gdoc', SHORTCUT)
        self.write('base.txt', 'my edit\n')
        svc.tick()
        [q] = self.storage_questions(svc)
        self.assertNotIn('Piano.gdoc', q['problem'])
        self.answer(svc, q['id'], '2')
        svc.tick()
        self.assertEqual(self.read('Piano.gdoc'), SHORTCUT)
        self.until_done(svc)
        svc.tick()
        svc.tick()
        self.assertEqual(self.read('src/a.txt'), 'A')
        self.assertEqual(self.read('Piano.gdoc'), SHORTCUT)  # la nuova versione lo toglie: mai cancellato
        self.assertEqual(self.storage_questions(svc), [])

    def test_file_that_becomes_a_shortcut_after_the_answer_is_not_saved(self):
        svc = self.service()
        before = self.origin_git('rev-parse', 'main').strip()
        self.write('Piano.gdoc', 'my own text\n')
        svc.tick()
        [q] = self.storage_questions(svc)
        self.assertTrue(self.answer(svc, q['id'], '1')['ok'])
        self.write('Piano.gdoc', SHORTCUT)
        svc.tick()
        self.assertNotIn('Piano.gdoc', self.origin_files())
        self.assertEqual(self.origin_git('rev-parse', 'main').strip(), before)
        self.assertEqual(self.storage_questions(svc), [])
        self.assertEqual(self.read('Piano.gdoc'), SHORTCUT)


if __name__ == '__main__':
    unittest.main()
