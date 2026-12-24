"""V37 (V4RC1.5 X05): l'aggiornamento della cartella non riscrive lo stato completo per ogni file.

Prova del verificatore: in local, file f0000 e seguenti, tutti cambiati da 0 a 1 in una versione. Intorno a
`Storage.save` si contano le chiamate e si sommano le dimensioni dello stato scritto. Il numero di
salvataggi non deve crescere con il numero di file (prima: uno per file, quindi byte riscritti in crescita
quadratica e comandi e heartbeat in attesa); i byte crescono al più in proporzione ai file.
Git reale in cartelle temporanee, agenti e orologio simulati; nessuna misura di tempo reale.
"""
import json
import unittest
from unittest.mock import patch

import test_v05_storage as v05
from orchestrator.core import storage as storage_mod


def names(n):
    return [f'src/f{i:04d}.txt' for i in range(n)]


class ManyFiles(v05.StorageEnv):
    def measure(self, count):
        for rel in names(count):
            self.write(rel, '0\n')
        self.set_scenario({'code': [{'write': {rel: '1\n' for rel in names(count)}, 'status': 'DONE'}],
                           'review': [{'verdict': 'APPROVED'}]})
        svc = self.service()
        self.until_done(svc)
        real = storage_mod.Storage.save
        calls = []

        def save(storage, st):
            calls.append(len(json.dumps(st)))
            return real(storage, st)
        with patch.object(storage_mod.Storage, 'save', save):
            svc.tick()
        self.assertEqual({self.read(rel) for rel in names(count)}, {'1\n'})  # tutti i byte finali
        self.assertEqual(self.storage_questions(svc), [])
        previous = self.pdir / storage_mod.BACKUP_DIR / storage_mod.PREVIOUS_DIR
        self.assertEqual(len([p for p in previous.rglob('*') if p.is_file()]), count)  # nessuna versione persa
        return len(calls), sum(calls)


class SavesLocal(ManyFiles):
    def test_number_of_state_writes_does_not_grow_with_the_files(self):
        small_saves, small_bytes = self.measure(16)
        self.tearDown_and_setUp()
        big_saves, big_bytes = self.measure(128)
        self.assertEqual(big_saves, small_saves)
        self.assertLess(big_saves, 16)  # prima: uno per file (16 e 128 file → più di 16)
        self.assertLess(big_bytes, small_bytes * 8 * 2)  # al più proporzionale (8 volte i file)

    def tearDown_and_setUp(self):
        self.doCleanups()
        self.setUp()


class SavesDrive(SavesLocal):
    mode = 'gdrive'
    project_folder = v05.GoogleDriveMode.project_folder
    storage_cfg = v05.GoogleDriveMode.storage_cfg
    service = v05.GoogleDriveMode.service


if __name__ == '__main__':
    unittest.main()
