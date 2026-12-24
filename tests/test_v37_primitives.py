"""V37: le primitive su cui poggia l'invariante "mai sostituire né cancellare un file che non è quello atteso".

- `_rename_noreplace`: la destinazione esistente fa fallire la rinomina nella stessa operazione del sistema.
- `_restore`/`_replace`: dove il disco non offre la rinomina che non sostituisce, mai un controllo seguito da
  una rinomina che sostituisce; senza collegamenti fisici `_restore` rifiuta (il chiamante conserva).
- `_drop_name`: un nome si toglie solo dopo averlo spostato in un nome privato e controllato lì; un file
  arrivato al suo posto prima dello spostamento si conserva, uno arrivato dopo non si tocca.
Cartelle temporanee, nessun processo esterno.
"""
import errno
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import helpers  # noqa: F401  (percorso del pacchetto, come gli altri test)
from orchestrator.core import storage as storage_mod

NO_RENAME = storage_mod.NoAtomicRename(errno.EINVAL, 'not supported') if hasattr(storage_mod, 'NoAtomicRename') else None


class Primitives(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def put(self, name, data):
        p = self.root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        return str(p)

    def files(self):
        return sorted((p.relative_to(self.root).as_posix(), p.read_bytes()) for p in self.root.rglob('*') if p.is_file())

    def test_rename_never_replaces_a_file_or_a_folder(self):
        src, dst = self.put('src', b'engine'), self.put('dst', b'user')
        with self.assertRaises(FileExistsError):
            storage_mod._rename_noreplace(src, dst)
        self.assertEqual(self.files(), [('dst', b'user'), ('src', b'engine')])
        os.mkdir(self.root / 'empty')
        self.put('full/x', b'x')
        with self.assertRaises(FileExistsError):
            storage_mod._rename_noreplace(str(self.root / 'full'), str(self.root / 'empty'))
        storage_mod._rename_noreplace(src, str(self.root / 'new'))
        self.assertEqual((self.root / 'new').read_bytes(), b'engine')
        with self.assertRaises(FileNotFoundError):
            storage_mod._rename_noreplace(src, str(self.root / 'other'))

    @unittest.skipUnless(sys.platform.startswith('linux') or sys.platform == 'darwin', 'POSIX system call')
    def test_the_system_call_is_found(self):
        self.assertIsNotNone(storage_mod._noreplace_call())

    @unittest.skipIf(os.name == 'nt', 'POSIX branch')
    def test_restore_without_atomic_rename_and_hard_links_refuses(self):
        src = self.put('work/old/a', b'user bytes')
        dst = str(self.root / 'a')
        with patch.object(storage_mod, '_rename_noreplace', side_effect=NO_RENAME), \
                patch.object(storage_mod.os, 'link', side_effect=OSError(errno.ENOTSUP, 'no links')), \
                patch.object(storage_mod.os, 'rename', side_effect=AssertionError('never a checked rename')):
            with self.assertRaises(storage_mod.NoAtomicRename):
                storage_mod._restore(src, dst)
        self.assertEqual(self.files(), [('work/old/a', b'user bytes')])

    @unittest.skipIf(os.name == 'nt', 'POSIX branch')
    def test_restore_with_hard_links_keeps_a_replaced_work_name(self):
        """Dopo il collegamento il nome di lavoro viene sostituito: il file nuovo non si cancella."""
        src = self.put('work/old/a', b'user bytes')
        dst = str(self.root / 'a')
        real_link = os.link

        def link(a, b, *args, **kw):
            out = real_link(a, b, *args, **kw)
            tmp = src + '.tmp~'
            Path(tmp).write_bytes(b'replaced')
            os.replace(tmp, src)
            return out
        with patch.object(storage_mod, '_rename_noreplace', side_effect=NO_RENAME), \
                patch.object(storage_mod.os, 'link', link):
            left = storage_mod._restore(src, dst)
        self.assertEqual(Path(dst).read_bytes(), b'user bytes')
        self.assertIsNotNone(left)
        self.assertEqual(Path(left).read_bytes(), b'replaced')

    @unittest.skipIf(os.name == 'nt', 'POSIX branch')
    def test_replace_with_hard_links_removes_only_a_second_name(self):
        src = self.put('work/pub/a', b'approved')
        dst = str(self.root / 'a')
        with patch.object(storage_mod, '_rename_noreplace', side_effect=NO_RENAME):
            self.assertIsNone(storage_mod._replace(src, dst))
            with self.assertRaises(FileExistsError):
                storage_mod._replace(self.put('work/pub/b', b'other'), dst)
        self.assertEqual(self.files(), [('a', b'approved'), ('work/pub/b', b'other')])

    def test_drop_name_keeps_a_file_that_arrived_before_the_move(self):
        path = self.put('backup/x.partial', b'engine')
        real = storage_mod._move_aside

        def swap_first(src, dst):
            tmp = src + '.tmp~'
            Path(tmp).write_bytes(b'unowned')
            os.replace(tmp, src)
            return real(src, dst)
        with patch.object(storage_mod, '_move_aside', swap_first):
            left = storage_mod._drop_name(path, lambda t: storage_mod.file_hash(t) == storage_mod._hash_bytes(b'engine'))
        self.assertEqual(Path(left).read_bytes(), b'unowned')
        self.assertFalse(os.path.exists(path))

    def test_drop_name_never_touches_a_file_that_arrived_after_the_move(self):
        path = self.put('backup/x.partial', b'engine')
        real = storage_mod._move_aside

        def then_save(src, dst):
            out = real(src, dst)
            Path(src).write_bytes(b'arrived later')
            return out
        with patch.object(storage_mod, '_move_aside', then_save):
            self.assertIsNone(storage_mod._drop_name(path, lambda t: True))
        self.assertEqual(self.files(), [('backup/x.partial', b'arrived later')])

    def test_drop_name_puts_the_file_back_if_it_cannot_be_removed(self):
        path = self.put('backup/x.partial', b'engine')
        with patch.object(storage_mod.os, 'unlink', side_effect=PermissionError(errno.EACCES, 'in use')):
            with self.assertRaises(PermissionError):
                storage_mod._drop_name(path, lambda t: True)
        self.assertEqual(self.files(), [('backup/x.partial', b'engine')])


if __name__ == '__main__':
    unittest.main()
