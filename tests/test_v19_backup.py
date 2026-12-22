"""V19 (V4RC1.2 X06): il backup della storia in Google Drive non resta indietro.

La testa salvata resta da fare finché un bundle verificato non la contiene: si riprova dopo un errore,
anche se la cartella non cambia, anche dopo un'importazione e il suo recupero. La rotazione cancella
solo i bundle creati dal motore e ancora identici. Git reale in cartelle temporanee, Drive simulato.
"""
import os
import unittest
from unittest.mock import patch

import test_v05_storage as v05
from helpers import git
from orchestrator.core import storage as storage_mod
from orchestrator.core.gitops import Git

Crash = v05.Crash


class Backup(v05.StorageEnv):
    # Stessa preparazione di GoogleDriveMode (V05) senza ripeterne i test.
    mode = 'gdrive'
    project_folder = v05.GoogleDriveMode.project_folder
    storage_cfg = v05.GoogleDriveMode.storage_cfg
    service = v05.GoogleDriveMode.service
    bundles = v05.GoogleDriveMode.bundles

    def bundle_dir(self):
        return self.pdir / storage_mod.BACKUP_DIR

    def head(self):
        return self.origin_git('rev-parse', 'main').strip()

    def backed_up(self, head=None):
        head = head or self.head()
        return [n for n in self.bundles()
                if head in git(self.root, '--git-dir', str(self.origin()), 'bundle', 'list-heads',
                               str(self.bundle_dir() / n))]

    def test_failed_backup_is_retried_without_new_changes(self):
        svc = self.service()
        self.until_done(svc)
        real = storage_mod._replace

        def disk_full(src, dst):
            if str(dst).endswith('.bundle'):
                raise OSError('disk full')
            return real(src, dst)
        with patch.object(storage_mod, '_replace', disk_full):
            svc.tick()
            svc.tick()
        self.assertEqual(self.read('src/a.txt'), 'A')
        self.assertEqual(self.backed_up(), [])
        self.assertEqual(len(self.events('storage_backup_failed')), 1)  # una segnalazione, non una per giro
        self.assertEqual([n for n in os.listdir(self.bundle_dir()) if '.partial-' in n], [n for n in os.listdir(
            self.bundle_dir()) if n == self.state()['backup']['partial']])  # solo il file registrato
        svc.tick()  # nessun cambiamento: il backup si recupera da sé
        self.assertEqual(len(self.backed_up()), 1)
        self.assertEqual(self.state()['backup']['head'], self.head())
        self.assertFalse([n for n in os.listdir(self.bundle_dir()) if '.partial-' in n])
        git(self.root, '--git-dir', str(self.origin()), 'bundle', 'verify', str(self.bundle_dir() / self.backed_up()[0]))

    def test_retry_happens_also_while_a_question_is_open(self):
        svc = self.service()
        self.until_done(svc)
        self.write('base.txt', 'my edit\n')
        with patch.object(storage_mod, '_replace', side_effect=OSError('disk full')):
            svc.tick()
        self.assertTrue(self.storage_questions(svc))
        self.assertEqual(self.backed_up(svc.store.integration('app', 'main')['head']), [])
        svc.tick()
        self.assertEqual(len(self.backed_up(svc.store.integration('app', 'main')['head'])), 1)

    def test_import_is_backed_up(self):
        svc = self.service()
        self.write('base.txt', 'my edit\n')
        svc.tick()
        [q] = self.storage_questions(svc)
        self.answer(svc, q['id'], '1')
        svc.tick()
        self.assertEqual(self.origin_show('base.txt'), 'my edit\n')
        self.assertEqual(len(self.backed_up()), 1)

    def test_recovered_import_is_backed_up(self):
        svc = self.service()
        self.write('base.txt', 'my edit\n')
        svc.tick()
        [q] = self.storage_questions(svc)
        self.answer(svc, q['id'], '1')
        with patch.object(Git, 'push', side_effect=Crash()), self.assertRaises(Crash):
            svc.tick()
        svc = self.restart(svc)
        self.assertEqual(self.origin_show('base.txt'), 'my edit\n')
        svc.tick()
        self.assertEqual(len(self.backed_up()), 1)

    def test_rotation_removes_only_bundles_made_by_the_engine(self):
        self.write('.orchestrator-backup/history-00000000T000000000000Z-mine.bundle', 'my file\n')
        svc = self.service()
        made = self.bundles()
        for _ in range(7):
            self.clock.advance(60)
            svc.storage._backup()
        kept = self.bundles()
        self.assertIn('history-00000000T000000000000Z-mine.bundle', kept)
        self.assertEqual(len(kept), 6)  # i 5 più recenti del motore e il file dell'utente
        self.assertNotIn([m for m in made if 'mine' not in m][0], kept)
        self.assertEqual(self.read('.orchestrator-backup/history-00000000T000000000000Z-mine.bundle'), 'my file\n')

    def test_changed_bundle_is_not_deleted_by_rotation(self):
        svc = self.service()
        [first] = self.bundles()
        (self.bundle_dir() / first).write_bytes(b'changed by someone else')
        for _ in range(6):
            self.clock.advance(60)
            svc.storage._backup()
        self.assertIn(first, self.bundles())

    def test_state_of_the_previous_version_is_backed_up_once(self):
        """Compatibilità: stato senza inventario dei bundle; quelli già presenti restano."""
        svc = self.service()
        [old] = self.bundles()
        st = self.state()
        st.pop('backup')
        svc.storage.save(st)
        svc = self.restart(svc)
        svc.tick()
        svc.tick()
        self.assertIn(old, self.bundles())
        self.assertEqual(len(self.bundles()), 2)
        self.assertEqual(self.state()['backup']['head'], self.head())


if __name__ == '__main__':
    unittest.main()
