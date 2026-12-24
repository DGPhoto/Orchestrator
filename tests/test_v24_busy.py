"""V24 (gate P1): aggiornamento fermato da un file occupato per molti giri.

Su Windows un file aperto (Excel, Word) non si può spostare: `_move_aside` solleva PermissionError,
l'aggiornamento si ferma con "in use" e si riprova al giro dopo. La copia preparata si rifà dal commit
una sola volta per processo (minaccia X05: copia tenuta aperta da prima di un'interruzione); nei
ritentativi seguenti si riusa: niente cartelle `stale-*` accumulate né `git archive` a ogni giro.

Git reale in cartelle temporanee, agenti e orologio simulati, PermissionError iniettato in `_move_aside`.
Modalità local e gdrive (Drive simulato).
"""
import errno
import os
import unittest
from unittest.mock import patch

import test_v05_storage as v05
from orchestrator.core import storage as storage_mod

BUSY_TICKS = 4


def same(a, b):
    return os.path.abspath(str(a)) == os.path.abspath(str(b))


class BusyFileLocal(v05.StorageEnv):
    def change_keep(self):
        self.set_scenario({'code': [{'write': {'src/a.txt': 'A', 'src/keep.txt': 'new keep\n'}, 'status': 'DONE'}],
                           'review': [{'verdict': 'APPROVED'}]})

    def stale_dirs(self):
        return sorted(p.relative_to(self.pdir).as_posix() for p in self.pdir.glob(storage_mod.UPDATE_DIR + '*/stale-*'))

    def test_busy_file_retries_reuse_the_prepared_copy(self):
        self.change_keep()
        svc = self.service()
        self.until_done(svc)
        dest = self.pdir / 'src' / 'keep.txt'
        real_move, real_archive = storage_mod._move_aside, storage_mod.Storage._archive
        archives, busy = [], []

        def locked(src, dst):
            if same(src, dest):
                busy.append(src)
                raise PermissionError(errno.EACCES, 'in use', str(src))
            return real_move(src, dst)

        def archive(storage, *a, **kw):
            archives.append(len(busy))
            return real_archive(storage, *a, **kw)
        seen = []
        with patch.object(storage_mod, '_move_aside', locked), patch.object(storage_mod.Storage, '_archive', archive):
            for _ in range(BUSY_TICKS):
                svc.tick()
                self.assertEqual(self.read('src/keep.txt'), 'keep\n')  # il file occupato resta com'è
                seen.append(self.stale_dirs())
        self.assertGreaterEqual(len(busy), BUSY_TICKS)  # il blocco è stato davvero incontrato a ogni giro
        self.assertEqual(self.state()['journal']['op'], 'export')
        # Un solo rinfresco (al primo ritentativo): `new/` e `pub/` spostate una volta, poi nulla di nuovo.
        self.assertLessEqual(len(seen[-1]), 2)
        self.assertEqual(seen[1:], [seen[1]] * (BUSY_TICKS - 1), seen)
        # Un archivio per preparare la copia e al più uno per rifarla: nessuno nei giri successivi.
        self.assertLessEqual(len(archives), 2)
        self.assertTrue(all(n <= 1 for n in archives), archives)
        self.assertTrue(self.events('storage_busy'))
        svc.tick()  # il file non è più aperto
        self.assertEqual(self.read('src/keep.txt'), 'new keep\n')
        self.assertEqual(self.read('src/a.txt'), 'A')
        self.assertEqual(self.origin_show('src/keep.txt'), 'new keep\n')
        self.assertIsNone(self.state()['journal'])
        self.assertEqual(self.storage_questions(svc), [])
        svc.tick()
        self.assertEqual(self.stale_dirs(), [])
        self.assertEqual(self.storage_questions(svc), [])


class BusyFileDrive(BusyFileLocal):
    mode = 'gdrive'
    project_folder = v05.GoogleDriveMode.project_folder
    storage_cfg = v05.GoogleDriveMode.storage_cfg
    service = v05.GoogleDriveMode.service


if __name__ == '__main__':
    unittest.main()
