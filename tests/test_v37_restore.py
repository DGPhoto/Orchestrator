"""V37 (V4RC1.5 X01, X02; V4RC12-X01 varianti): nessun salvataggio perso mentre il motore rimette a posto un
file o sposta le versioni precedenti.

X01: il motore rimette al suo posto il file dell'utente (preso da uno spostamento proprio mentre l'utente
salvava). Fra il controllo della destinazione e lo spostamento l'utente salva di nuovo: lo spostamento non
deve mai sostituire quel salvataggio. Anche dove il disco non offre né la rinomina che non sostituisce né i
collegamenti fisici. X02: il nome di lavoro `old/<file>` viene sostituito (file temporaneo e rinomina)
proprio mentre il motore lo sposta o lo toglie: quel contenuto non deve mai sparire.

Ogni prova cerca i byte in tutta la cartella, `recovered/` compresa. Git reale in cartelle temporanee, agenti
e orologio simulati, salvataggi iniettati nelle primitive del sistema. Modalità local e gdrive.
"""
import errno
import os
import unittest
from unittest.mock import patch

import test_v24_folder as v24
from orchestrator.core import storage as storage_mod

LATEST = v24.LATEST
ANOTHER = b'another save'
same = v24.same


def atomic_write(path, data):
    """Come un editor: file temporaneo e rinomina (os.replace non è intercettato dai test)."""
    tmp = str(path) + '.tmp~'
    with open(tmp, 'wb') as f:
        f.write(data)
    os.replace(tmp, str(path))


class SecondSaveDuringPutBackLocal(v24.FolderEnv):
    """V4RC15-X01: un secondo salvataggio arriva mentre il motore rimette a posto il primo."""

    def run_case(self, no_atomic_rename):
        self.change_keep()
        svc = self.service()
        self.until_done(svc)
        dest = self.pdir / 'src' / 'keep.txt'
        real_move, real_link, real_rename = storage_mod._move_aside, os.link, os.rename
        real_noreplace = getattr(storage_mod, '_rename_noreplace', None)
        real_open = open
        fired = {'first': False, 'second': False}

        def second_save():
            if not fired['second']:
                fired['second'] = True
                dest.write_bytes(ANOTHER)  # l'utente salva di nuovo, nell'istante prima dello spostamento

        def move_aside(src, dst):
            if same(src, dest) and not fired['first']:
                fired['first'] = True
                dest.write_bytes(LATEST)  # salvataggio subito prima che il motore sposti il file
            return real_move(src, dst)

        def link(src, dst, *a, **kw):
            if same(dst, dest):
                raise OSError(errno.ENOTSUP, 'hard links not supported')  # solo per il ritorno verso il file
            return real_link(src, dst, *a, **kw)

        def rename(src, dst, *a, **kw):
            if same(dst, dest):
                second_save()  # dopo ogni controllo, prima della vera rinomina
            return real_rename(src, dst, *a, **kw)

        def noreplace(src, dst):
            if no_atomic_rename:
                raise storage_mod.NoAtomicRename(errno.EINVAL, 'not supported')
            if same(dst, dest):
                second_save()
            return real_noreplace(src, dst)

        def fake_open(path, mode='r', *a, **kw):
            if 'x' in mode and same(path, dest):
                second_save()  # prima della creazione esclusiva di una copia
            return real_open(path, mode, *a, **kw)
        with patch.object(storage_mod, '_move_aside', move_aside), patch.object(storage_mod.os, 'link', link), \
                patch.object(storage_mod.os, 'rename', rename), \
                patch.object(storage_mod, '_rename_noreplace', noreplace, create=True), \
                patch.object(storage_mod, 'open', fake_open, create=True):
            svc.tick()
        self.assertTrue(fired['first'])
        self.assertTrue(fired['second'])
        svc.tick()
        svc.tick()
        self.assertEqual(len(self.files_with(LATEST)), 1)  # il primo salvataggio, conservato
        self.assertEqual(len(self.files_with(ANOTHER)), 1)  # il secondo, mai sostituito
        self.assertEqual(dest.read_bytes(), ANOTHER)  # al suo posto resta l'ultimo salvataggio
        [q] = self.storage_questions(svc)
        self.assertIn('src/keep.txt', q['problem'])
        self.assertEqual(self.origin_show('src/keep.txt'), 'new keep\n')
        self.assertTrue(self.events('storage_kept'))

    def test_second_save_before_the_move_back_is_never_replaced(self):
        """Prova del verificatore: collegamenti negati per il ritorno, salvataggio subito prima dello spostamento."""
        self.run_case(no_atomic_rename=False)

    @unittest.skipIf(os.name == 'nt', 'POSIX: Windows always renames without replacing')
    def test_disk_without_atomic_rename_and_without_hard_links_keeps_both(self):
        """Variante: il disco non offre né la rinomina che non sostituisce né i collegamenti fisici."""
        self.run_case(no_atomic_rename=True)


class SecondSaveDuringPutBackDrive(v24.DriveEnv, SecondSaveDuringPutBackLocal):
    pass


@unittest.skipIf(os.name == 'nt', 'POSIX: a file replaced while the engine moves its folder')
class WorkNameReplacedLocal(v24.FolderEnv):
    """V4RC15-X02: `old/<file>` è sostituito atomicamente proprio prima che il motore lo sposti o lo tolga."""

    def test_replacement_of_the_moved_previous_version_is_never_removed(self):
        self.change_keep()
        svc = self.service()
        self.until_done(svc)
        real_unlink, real_rename = os.unlink, os.rename
        real_noreplace = getattr(storage_mod, '_rename_noreplace', None)
        fired = []

        def is_old(path):
            p = str(path).replace('\\', '/')
            return p.endswith('/old/src/keep.txt') or p.endswith('/old') and storage_mod.UPDATE_DIR in p

        def replace_once(path):
            if not fired:
                p = str(path).replace('\\', '/')
                target = p if p.endswith('/old/src/keep.txt') else p + '/src/keep.txt'
                if os.path.exists(target):
                    fired.append(target)
                    atomic_write(target, LATEST)

        def unlink(path, *a, **kw):
            if is_old(path):
                replace_once(path)  # dopo il collegamento, subito prima della vera rimozione
            return real_unlink(path, *a, **kw)

        def rename(src, dst, *a, **kw):
            if is_old(src):
                replace_once(src)
            return real_rename(src, dst, *a, **kw)

        def noreplace(src, dst):
            if is_old(src):
                replace_once(src)
            return real_noreplace(src, dst)
        with patch.object(storage_mod.os, 'unlink', unlink), patch.object(storage_mod.os, 'rename', rename), \
                patch.object(storage_mod, '_rename_noreplace', noreplace, create=True):
            svc.tick()
        self.assertTrue(fired)
        self.assertEqual(self.read('src/keep.txt'), 'new keep\n')
        self.assertEqual(len(self.files_with(LATEST)), 1)
        svc.tick()
        self.assertEqual(len(self.files_with(LATEST)), 1)  # nessuna copia persa al giro dopo
        self.assertEqual(list(self.kept(storage_mod.RECOVERED_DIR).values()), [LATEST])
        self.assertTrue(self.events('storage_kept'))  # l'utente lo sa
        self.assertEqual(self.staging_dirs(), [])


class WorkNameReplacedDrive(v24.DriveEnv, WorkNameReplacedLocal):
    pass


@unittest.skipIf(os.name == 'nt', 'Windows does not rename a file another program keeps open')
class OpenDescriptorVariantsLocal(v24.FolderEnv):
    """V4RC12-X01, varianti della quinta verifica (devono restare chiuse)."""

    def test_write_and_fsync_after_the_next_check_keeps_one_copy(self):
        self.change_keep()
        svc = self.service()
        self.until_done(svc)
        with open(self.pdir / 'src' / 'keep.txt', 'r+b') as handle:
            svc.tick()
            svc.tick()
            handle.seek(0)
            handle.write(LATEST)
            handle.flush()
            os.fsync(handle.fileno())
        svc.tick()
        self.assertEqual(len(self.files_with(LATEST)), 1)
        self.assertEqual(self.kept(storage_mod.RECOVERED_DIR), {'src/keep.txt': LATEST})
        self.assertEqual(self.read('src/keep.txt'), 'new keep\n')

    def test_save_before_the_first_move_goes_back_in_place(self):
        self.change_keep()
        svc = self.service()
        self.until_done(svc)
        dest = self.pdir / 'src' / 'keep.txt'
        real = storage_mod._move_aside

        def move_aside(src, dst):
            if same(src, dest):
                dest.write_bytes(LATEST)
            return real(src, dst)
        with patch.object(storage_mod, '_move_aside', move_aside):
            svc.tick()
        self.assertEqual(dest.read_bytes(), LATEST)
        svc.tick()
        [q] = self.storage_questions(svc)
        self.assertIn('src/keep.txt', q['problem'])
        self.assertEqual(len(self.files_with(LATEST)), 1)


class OpenDescriptorVariantsDrive(v24.DriveEnv, OpenDescriptorVariantsLocal):
    pass


if __name__ == '__main__':
    unittest.main()
