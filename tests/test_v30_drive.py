"""V30 (V4UX-25): la ricerca di Google Drive non tocca unità rimovibili, ottiche o di rete e non resta ferma
su un disco che non risponde. Unità finte: nessun disco reale viene letto, nessuna attesa reale."""
import threading
import unittest
from unittest.mock import patch

from helpers import ROOT  # noqa: F401  (percorso del motore, home temporanea)
from orchestrator.core import storage as storage_mod

REMOVABLE, FIXED, REMOTE, CDROM = 2, 3, 4, 5


class FakeDrives:
    def __init__(self, types, dirs):
        self.types, self.dirs, self.touched = types, set(dirs), []

    def is_dir(self, path):
        self.touched.append(path)
        return path in self.dirs

    def find(self, env=None, **kw):
        return storage_mod.detect_google_drive(system='Windows', env=env or {}, is_dir=self.is_dir,
                                               drive_type=self.types.__getitem__, **kw)


class Detection(unittest.TestCase):
    def test_only_local_disks_are_touched(self):
        drives = FakeDrives({'A': REMOVABLE, 'C': FIXED, 'D': CDROM, 'G': FIXED, 'N': REMOTE},
                            [f'{x}:\\My Drive' for x in 'ADGN'])
        self.assertEqual(drives.find(drive_letters='ACDGN'), ['G:\\My Drive'])
        self.assertEqual({p[0] for p in drives.touched}, {'C', 'G'})

    def test_only_present_letters_are_touched(self):
        drives = FakeDrives({'C': FIXED, 'G': FIXED}, ['G:\\Il mio Drive'])
        with patch.object(storage_mod, '_present_letters', lambda: 'CG'):
            self.assertEqual(drives.find(), ['G:\\Il mio Drive'])
        self.assertEqual({p[0] for p in drives.touched}, {'C', 'G'})

    def test_disk_that_does_not_answer_hides_nothing_else(self):
        release = threading.Event()
        self.addCleanup(release.set)
        drives = FakeDrives({'C': FIXED, 'E': FIXED, 'G': FIXED}, ['E:\\My Drive', 'G:\\My Drive'])
        real, waits = drives.is_dir, []

        def is_dir(path):
            if path.startswith('E:'):
                release.wait()
            return real(path)
        drives.is_dir = is_dir

        def finished(thread, seconds):
            waits.append(seconds)
            if thread.name.endswith(' E'):
                return False  # tempo scaduto, senza attendere davvero
            thread.join()
            return True
        with patch.object(storage_mod, '_finished', finished):
            self.assertEqual(drives.find(drive_letters='CEG', timeout=2), ['G:\\My Drive'])
        self.assertEqual(len(waits), 3)
        self.assertTrue(all(0 <= w <= 2 for w in waits))  # un solo limite per tutta la ricerca

    def test_unreadable_place_is_like_no_drive(self):
        def broken(path):
            raise OSError('device not ready')
        self.assertEqual(storage_mod.detect_google_drive(system='Windows', env={'USERPROFILE': 'C:\\Profile'},
                                                         drive_letters='C', is_dir=broken), [])
        self.assertEqual(storage_mod.detect_google_drive(system='Darwin', home='/base', is_dir=lambda p: True,
                                                         listdir=broken), [])

    def test_mac_search_has_a_limit_too(self):
        with patch.object(storage_mod, '_finished', lambda thread, seconds: False):
            self.assertEqual(storage_mod.detect_google_drive(
                system='Darwin', home='/base', is_dir=lambda p: True, listdir=lambda p: ['GoogleDrive-account']), [])


if __name__ == '__main__':
    unittest.main()
