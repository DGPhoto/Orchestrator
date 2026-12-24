"""V37: i due residui documentati dalla quinta verifica (V4RC1.5) sotto gli ID originari.

V4RC13-X05: dopo l'interruzione un programma apre in scrittura la copia preparata `new/<file>`; dopo la
ripresa scrive (flush e fsync) proprio mentre il motore pubblica. La ripresa non deve mai pubblicare un
file preparato prima dell'interruzione: pubblica una copia nuova scritta dal commit; i byte scritti dal
programma restano conservati, mai pubblicati.

V4RC12-X03: una risposta 1 salvata da una versione precedente alla V19 (senza le impronte mostrate) non
deve importare byte mai mostrati: con gli stessi percorsi ma contenuto nuovo, nulla entra nella storia e si
chiede di nuovo. Lo scarto con la stessa scelta resta valido (test_v19_answers).

Git reale in cartelle temporanee, agenti e orologio simulati. Modalità local e gdrive.
"""
import os
import unittest
from unittest.mock import patch

import test_v05_storage as v05
import test_v24_folder as v24
from orchestrator.core import storage as storage_mod

same = v24.same
DIFFERENT = b'different\n'


@unittest.skipIf(os.name == 'nt', 'Windows does not rename a folder holding a file another program keeps open')
class OpenPreparedCopyLocal(v24.FolderEnv):
    interrupt_before_apply = v24.RecoveryPublishesApprovedBytesLocal.interrupt_before_apply

    def test_write_through_a_descriptor_opened_before_the_restart_is_never_published(self):
        self.change_keep()
        svc = self.service()
        self.until_done(svc)
        staged = self.interrupt_before_apply(svc)
        dest = self.pdir / 'src' / 'keep.txt'
        with open(staged, 'r+b') as handle:
            svc = self.restart(svc)
            real = storage_mod._replace
            fired = []

            def write_then_publish(src, dst, *a, **kw):
                if same(dst, dest) and not fired:
                    fired.append(src)
                    handle.seek(0)
                    handle.write(DIFFERENT)
                    handle.truncate()
                    handle.flush()
                    os.fsync(handle.fileno())
                return real(src, dst, *a, **kw)
            with patch.object(storage_mod, '_replace', write_then_publish):
                svc.tick()
            self.assertTrue(fired)
        self.assertEqual(self.origin_show('src/keep.txt'), 'new keep\n')
        self.assertEqual(self.read('src/keep.txt'), 'new keep\n')  # i byte del commit approvato
        svc.tick()
        self.assertEqual(self.read('src/keep.txt'), 'new keep\n')
        self.assertEqual(self.storage_questions(svc), [])
        self.assertEqual(len(self.files_with(DIFFERENT)), 1)  # conservati a parte, mai pubblicati
        self.assertIn(DIFFERENT, self.kept(storage_mod.RECOVERED_DIR).values())
        self.assertEqual(self.staging_dirs(), [])

    def test_unchanged_prepared_copy_is_not_reused_after_the_restart(self):
        """Il file pubblicato dopo la ripresa è nuovo: non è lo stesso file preparato prima dell'interruzione."""
        self.change_keep()
        svc = self.service()
        self.until_done(svc)
        staged = self.interrupt_before_apply(svc)
        inode = os.stat(staged).st_ino
        svc = self.restart(svc)
        svc.tick()
        self.assertEqual(self.read('src/keep.txt'), 'new keep\n')
        self.assertNotEqual(os.stat(self.pdir / 'src' / 'keep.txt').st_ino, inode)
        self.assertEqual(self.kept(storage_mod.RECOVERED_DIR), {})  # la copia identica si toglie
        self.assertEqual(self.staging_dirs(), [])


class OpenPreparedCopyDrive(v24.DriveEnv, OpenPreparedCopyLocal):
    pass


class AnswerWithoutFingerprintsLocal(v05.StorageEnv):
    def legacy_import_answer(self, svc):
        self.write('base.txt', 'seen\n')
        svc.tick()
        [q] = self.storage_questions(svc)
        self.assertTrue(self.answer(svc, q['id'], '1')['ok'])
        st = self.state()  # come l'avrebbe salvata una versione precedente alla V19
        st['decision'].pop('files')
        st['decision'].pop('rename', None)
        st['changes'].pop('files')
        svc.storage.save(st)
        return q

    def test_same_paths_with_new_bytes_are_not_imported(self):
        svc = self.service()
        before = self.origin_git('rev-parse', 'main').strip()
        q = self.legacy_import_answer(svc)
        svc = self.restart(svc)
        self.write('base.txt', 'newer\n')  # stessi percorsi, byte mai mostrati
        svc.tick()
        self.assertEqual(self.origin_git('rev-parse', 'main').strip(), before)
        self.assertEqual(self.origin_show('base.txt'), 'base\n')
        self.assertEqual(self.read('base.txt'), 'newer\n')  # niente sovrascritto
        [q2] = self.storage_questions(svc)
        self.assertNotEqual(q2['id'], q['id'])
        self.assertIn('base.txt', q2['problem'])
        self.assertIn('choose again', q2['problem'])
        self.assertTrue(self.events('storage_recheck'))
        self.assertTrue(self.answer(svc, q2['id'], '1')['ok'])  # ora la risposta ha le impronte
        svc.tick()
        self.assertEqual(self.origin_show('base.txt'), 'newer\n')

    def test_unchanged_bytes_are_also_confirmed_again(self):
        """Senza impronte non si può sapere se i byte sono quelli visti: si chiede comunque."""
        svc = self.service()
        before = self.origin_git('rev-parse', 'main').strip()
        self.legacy_import_answer(svc)
        svc = self.restart(svc)
        svc.tick()
        self.assertEqual(self.origin_git('rev-parse', 'main').strip(), before)
        [q2] = self.storage_questions(svc)
        self.assertIn('base.txt', q2['problem'])


class AnswerWithoutFingerprintsDrive(AnswerWithoutFingerprintsLocal):
    mode = 'gdrive'
    project_folder = v05.GoogleDriveMode.project_folder
    storage_cfg = v05.GoogleDriveMode.storage_cfg
    service = v05.GoogleDriveMode.service


if __name__ == '__main__':
    unittest.main()
