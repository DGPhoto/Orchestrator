"""V37: lo stato salvato dal primo giro di V24 continua a funzionare.

Le versioni precedenti erano registrate una per voce (`path`, `rel`, `sha256`); ora una voce per
aggiornamento (`dir`, `files`, `until`). Una voce vecchia si converte alla lettura e il file resta
controllato. Git reale in cartelle temporanee, orologio simulato. Modalità local e gdrive.
"""
import os
import unittest

import test_v24_previous as prev
from orchestrator.core import storage as storage_mod


@unittest.skipIf(os.name == 'nt', prev.NO_RENAME)
class FirstRoundEntryLocal(prev.PreviousEnv):
    def test_entry_with_one_file_is_still_checked(self):
        svc, handle = self.updated()
        st = self.state()
        [entry] = st['previous']
        [(rel, sha)] = entry['files'].items()
        path = os.path.join(entry['dir'], *rel.split('/'))
        st['previous'] = [{'path': path, 'rel': rel, 'sha256': sha}]  # forma del primo giro, senza scadenza
        svc.storage.save(st)
        svc = self.restart(svc)
        svc.tick()
        [entry] = self.state()['previous']
        self.assertEqual(entry['files'], {rel: sha})
        self.assertIn('until', entry)
        self.write_through(handle)
        svc.tick()
        self.assert_reported()
        self.assertEqual(self.kept(storage_mod.PREVIOUS_DIR), {})


class FirstRoundEntryDrive(prev.v24.DriveEnv, FirstRoundEntryLocal):
    pass


if __name__ == '__main__':
    unittest.main()
