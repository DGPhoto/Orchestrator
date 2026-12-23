"""V24 (V4RC1.3): aggiornamento della cartella di progetto, chiusura di V4RC12-X01 e V4RC13-X05.

X01 (variante del verificatore): un programma tiene aperto il file dell'utente prima che il motore lo
sposti e ci scrive DOPO lo spostamento (anche subito prima della rimozione). Lo stesso file (inode) non
viene mai cancellato: resta in `.orchestrator-backup/previous/` e, se è cambiato, passa in `recovered/`
con un avviso.

X05: dopo un'interruzione, la copia preparata rimasta nella cartella può essere stata modificata. Si
pubblicano solo i byte del commit approvato; i byte diversi si conservano, mai pubblicati.

Git reale in cartelle temporanee, agenti e orologio simulati, guasti iniettati in `os.unlink`,
`_move_aside` e `Storage._apply`. Modalità local e gdrive (Drive simulato).
"""
import os
import unittest
from unittest.mock import patch

import test_v05_storage as v05
from orchestrator.core import storage as storage_mod

Crash = v05.Crash
LATEST = b'latest-version'


def same(a, b):
    return os.path.abspath(str(a)) == os.path.abspath(str(b))


class FolderEnv(v05.StorageEnv):
    def change_keep(self):
        self.set_scenario({'code': [{'write': {'src/a.txt': 'A', 'src/keep.txt': 'new keep\n'}, 'status': 'DONE'}],
                           'review': [{'verdict': 'APPROVED'}]})

    def files_with(self, data):
        return sorted(p.relative_to(self.pdir).as_posix() for p in self.pdir.rglob('*')
                      if p.is_file() and p.read_bytes() == data)

    def kept(self, folder):
        d = self.pdir / storage_mod.BACKUP_DIR / folder
        return {p.relative_to(d).as_posix().split('/', 1)[1]: p.read_bytes()
                for p in d.rglob('*') if p.is_file()} if d.exists() else {}

    def staging_dirs(self):
        return sorted(p.name for p in self.pdir.iterdir() if p.name.startswith(storage_mod.UPDATE_DIR))


class DriveEnv(FolderEnv):
    mode = 'gdrive'
    project_folder = v05.GoogleDriveMode.project_folder
    storage_cfg = v05.GoogleDriveMode.storage_cfg
    service = v05.GoogleDriveMode.service


# ---------------------------------------------------------------- X01: scrittura tramite descrittore aperto
@unittest.skipIf(os.name == 'nt', 'Windows does not rename a file another program keeps open')
class OpenDescriptorLocal(FolderEnv):
    def write_through(self, handle):
        handle.seek(0)
        handle.write(LATEST)
        handle.flush()
        os.fsync(handle.fileno())

    def test_write_right_before_the_removal_is_kept(self):
        """Prova del verificatore: il programma scrive dove il motore cancellava il file spostato. Se il
        motore non lo cancella più, la scrittura avviene comunque alla fine del giro."""
        self.change_keep()
        svc = self.service()
        self.until_done(svc)
        real = os.unlink
        with open(self.pdir / 'src' / 'keep.txt', 'r+b') as handle:
            fired = []

            def save(path, *a, **kw):
                if str(path).replace('\\', '/').endswith('/old/src/keep.txt') and not fired:
                    fired.append(path)
                    self.write_through(handle)
                return real(path, *a, **kw)
            with patch.object(storage_mod.os, 'unlink', save):
                svc.tick()
            if not fired:
                self.write_through(handle)
        self.assertEqual(self.read('src/keep.txt'), 'new keep\n')
        self.assertEqual(self.read('src/a.txt'), 'A')
        self.assertEqual(len(self.files_with(LATEST)), 1)
        svc.tick()
        self.assertEqual(len(self.files_with(LATEST)), 1)  # nessuna copia persa al giro dopo
        self.assertEqual(list(self.kept(storage_mod.RECOVERED_DIR).values()), [LATEST])
        self.assertTrue(self.events('storage_kept'))
        self.assertEqual(self.staging_dirs(), [])

    def test_write_after_the_update_is_kept_and_reported(self):
        """Il programma scrive a giro concluso (molto dopo: test_v24_previous): i byte restano raggiungibili."""
        self.change_keep()
        svc = self.service()
        self.until_done(svc)
        with open(self.pdir / 'src' / 'keep.txt', 'r+b') as handle:
            svc.tick()
            self.assertEqual(self.read('src/keep.txt'), 'new keep\n')
            self.write_through(handle)
        self.assertEqual(len(self.files_with(LATEST)), 1)
        self.assertEqual(self.kept(storage_mod.PREVIOUS_DIR), {'src/keep.txt': LATEST})
        svc.tick()
        self.assertEqual(self.kept(storage_mod.RECOVERED_DIR), {'src/keep.txt': LATEST})
        [event] = self.events('storage_kept')
        self.assertIn('src/keep.txt', str(event))
        self.assertEqual(self.read('src/keep.txt'), 'new keep\n')
        self.assertEqual(self.state().get('previous'), [])

    def test_previous_version_is_kept_and_never_deleted(self):
        """Senza scrittori: la versione precedente resta in previous/, nessun avviso, nessuna domanda."""
        self.change_keep()
        svc = self.service()
        self.until_done(svc)
        inode = os.stat(self.pdir / 'src' / 'keep.txt').st_ino
        svc.tick()
        svc.tick()
        # Lo stesso file (non una copia) resta raggiungibile: chi lo teneva aperto scrive lì.
        self.assertEqual([p.name for p in self.pdir.rglob('*') if p.is_file() and p.stat().st_ino == inode],
                         ['keep.txt'])
        self.assertNotEqual(os.stat(self.pdir / 'src' / 'keep.txt').st_ino, inode)
        self.assertEqual(self.read('src/keep.txt'), 'new keep\n')
        self.assertEqual(self.kept(storage_mod.PREVIOUS_DIR), {'src/keep.txt': b'keep\n'})
        self.assertEqual(self.kept(storage_mod.RECOVERED_DIR), {})
        self.assertEqual(self.events('storage_kept'), [])
        self.assertEqual(self.storage_questions(svc), [])
        self.assertEqual(self.staging_dirs(), [])


class OpenDescriptorDrive(DriveEnv, OpenDescriptorLocal):
    pass


# ---------------------------------------------------------------- X05: la ripresa pubblica solo byte approvati
class RecoveryPublishesApprovedBytesLocal(FolderEnv):
    def interrupt_before_apply(self, svc):
        real = storage_mod.Storage._apply

        def crash(storage, st, *a, **kw):
            if not kw.get('recovered'):
                raise Crash()
            return real(storage, st, *a, **kw)
        with patch.object(storage_mod.Storage, '_apply', crash), self.assertRaises(Crash):
            svc.tick()
        st = self.state()
        self.assertEqual(st['journal']['op'], 'export')
        return self.pdir / st['journal']['staging'] / 'new' / 'src' / 'keep.txt'

    def test_changed_prepared_copy_is_never_published(self):
        """Prova R del verificatore."""
        self.change_keep()
        svc = self.service()
        self.until_done(svc)
        staged = self.interrupt_before_apply(svc)
        staged.write_text('different\n', encoding='utf-8')
        svc = self.restart(svc)
        svc.tick()
        self.assertEqual(self.origin_show('src/keep.txt'), 'new keep\n')
        self.assertEqual(self.read('src/keep.txt'), 'new keep\n')  # i byte del commit approvato
        self.assertEqual(self.read('src/a.txt'), 'A')
        self.assertEqual(self.storage_questions(svc), [])
        self.assertIn(b'different\n', self.kept(storage_mod.RECOVERED_DIR).values())  # conservati, mai pubblicati
        self.assertTrue(self.events('storage_recovered'))
        svc.tick()
        self.assertEqual(self.storage_questions(svc), [])
        self.assertEqual(self.staging_dirs(), [])

    def test_missing_prepared_copy_is_prepared_again(self):
        self.change_keep()
        svc = self.service()
        self.until_done(svc)
        staged = self.interrupt_before_apply(svc)
        staged.unlink()
        svc = self.restart(svc)
        svc.tick()
        self.assertEqual(self.read('src/keep.txt'), 'new keep\n')
        self.assertEqual(self.events('storage_error'), [])
        self.assertEqual(self.storage_questions(svc), [])

    def test_write_between_check_and_publication_is_not_published(self):
        """La copia preparata cambia mentre il motore sposta il file dell'utente, dopo il primo controllo."""
        self.change_keep()
        svc = self.service()
        self.until_done(svc)
        real = storage_mod._move_aside
        dest = self.pdir / 'src' / 'keep.txt'

        def tamper(src, dst):
            if same(src, dest):
                [stage] = [p for p in self.pdir.iterdir() if p.name.startswith(storage_mod.UPDATE_DIR + '-')]
                (stage / 'new' / 'src' / 'keep.txt').write_text('different\n', encoding='utf-8')
            return real(src, dst)
        with patch.object(storage_mod, '_move_aside', tamper):
            svc.tick()
        self.assertEqual(self.read('src/keep.txt'), 'keep\n')  # resta la versione precedente
        self.assertTrue(self.events('storage_error'))
        self.assertIn(b'different\n', self.kept(storage_mod.RECOVERED_DIR).values())
        svc.tick()
        self.assertEqual(self.read('src/keep.txt'), 'new keep\n')
        self.assertEqual(self.storage_questions(svc), [])
        self.assertEqual(self.staging_dirs(), [])


class RecoveryPublishesApprovedBytesDrive(DriveEnv, RecoveryPublishesApprovedBytesLocal):
    pass


if __name__ == '__main__':
    unittest.main()
