"""V24 (V4RC1.3 X01, seguito): una scrittura tardiva in una versione precedente si segnala anche molti
controlli dopo l'aggiornamento, dopo un riavvio e dopo uno spostamento non riuscito.

Un programma tiene aperto il file che il motore ha spostato in `.orchestrator-backup/previous/`. Git reale in
cartelle temporanee, orologio simulato, nessuna attesa reale. Modalità local e gdrive (Drive simulato).
"""
import errno
import os
import unittest
from unittest.mock import patch

import test_v24_folder as v24
from orchestrator.core import storage as storage_mod

Crash = v24.Crash
LATEST = v24.LATEST
NO_RENAME = 'Windows does not rename a file another program keeps open'


class PreviousEnv(v24.FolderEnv):
    def write_through(self, handle):
        handle.seek(0)
        handle.write(LATEST)
        handle.flush()

    def updated(self):
        """Servizio con l'aggiornamento concluso e il file precedente ancora aperto in un programma."""
        self.change_keep()
        svc = self.service()
        self.until_done(svc)
        handle = open(self.pdir / 'src' / 'keep.txt', 'r+b')
        self.addCleanup(handle.close)
        svc.tick()
        self.assertEqual(self.read('src/keep.txt'), 'new keep\n')
        return svc, handle

    def assert_reported(self):
        self.assertEqual(self.kept(storage_mod.RECOVERED_DIR), {'src/keep.txt': LATEST})
        self.assertEqual(len(self.events('storage_kept')), 1)
        self.assertEqual(self.state().get('previous'), [])


@unittest.skipIf(os.name == 'nt', NO_RENAME)
class LateWriteLocal(PreviousEnv):
    def test_write_many_checks_later_is_reported(self):
        svc, handle = self.updated()
        for _ in range(3):
            self.clock.advance(600)
            svc.tick()
        self.assertEqual(self.events('storage_kept'), [])
        svc = self.restart(svc)  # l'elenco è nello stato, non in memoria
        svc.tick()
        self.write_through(handle)
        self.clock.advance(600)
        svc.tick()
        self.assert_reported()


class LateWriteDrive(v24.DriveEnv, LateWriteLocal):
    pass


@unittest.skipIf(os.name == 'nt', NO_RENAME)
class WatchedFiles(PreviousEnv):
    def test_file_that_cannot_be_moved_is_tried_again(self):
        svc, handle = self.updated()
        self.write_through(handle)
        real = storage_mod._relocate

        def in_use(src, dst):
            if '/previous/' in str(src):
                raise PermissionError(errno.EACCES, 'in use')
            return real(src, dst)
        with patch.object(storage_mod, '_relocate', in_use):
            svc.tick()
            svc.tick()
        self.assertEqual(len(self.state()['previous']), 1)  # la voce resta
        self.assertEqual(len(self.events('storage_busy')), 1)  # un avviso, non uno per giro
        self.assertEqual(self.kept(storage_mod.PREVIOUS_DIR), {'src/keep.txt': LATEST})
        svc.tick()
        self.assert_reported()

    def test_checks_stop_after_the_declared_period_and_the_file_stays(self):
        svc, _ = self.updated()
        self.clock.advance(storage_mod.PREVIOUS_WATCH_SECONDS - 1)
        svc.tick()
        self.assertEqual(len(self.state()['previous']), 1)
        self.clock.advance(1)
        svc.tick()
        self.assertEqual(self.state()['previous'], [])
        self.assertEqual(self.kept(storage_mod.PREVIOUS_DIR), {'src/keep.txt': b'keep\n'})

    def test_entry_without_a_period_is_still_checked(self):
        """Compatibilità: voce salvata prima che il periodo fosse registrato."""
        svc, handle = self.updated()
        st = self.state()
        st['previous'][0].pop('until')
        svc.storage.save(st)
        svc.tick()
        self.assertIn('until', self.state()['previous'][0])
        self.write_through(handle)
        svc.tick()
        self.assert_reported()

    def test_cleanup_interrupted_after_the_move_is_still_checked(self):
        """Spegnimento fra lo spostamento in previous/ e il salvataggio dell'elenco."""
        self.change_keep()
        svc = self.service()
        self.until_done(svc)
        with open(self.pdir / 'src' / 'keep.txt', 'r+b') as handle:
            with patch.object(storage_mod.Storage, '_watch_previous', side_effect=Crash()), \
                    self.assertRaises(Crash):
                svc.tick()
            self.assertEqual(self.kept(storage_mod.PREVIOUS_DIR), {'src/keep.txt': b'keep\n'})
            self.write_through(handle)
        svc = self.restart(svc)
        svc.tick()
        svc.tick()
        self.assert_reported()
        self.assertEqual(self.staging_dirs(), [])


@unittest.skipIf(os.name == 'nt', NO_RENAME)
class CheckInterval(PreviousEnv):
    def storage_cfg(self):
        return dict(super().storage_cfg(), scan_seconds=300)

    def test_previous_versions_are_checked_at_the_scan_interval(self):
        svc, handle = self.updated()
        svc.tick()  # primo controllo: nulla di cambiato
        self.write_through(handle)
        self.clock.advance(100)
        svc.tick()
        self.assertEqual(self.events('storage_kept'), [])
        self.clock.advance(200)
        svc.tick()
        self.assert_reported()


if __name__ == '__main__':
    unittest.main()
