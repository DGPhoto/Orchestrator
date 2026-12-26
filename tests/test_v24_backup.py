"""V24 (V4RC1.3 X04): il tentativo successivo di backup non cancella mai un file che il motore non ha
creato, né una sua copia parziale modificata o incompleta.

Prenotazione del nome e proprietà sono distinte: il nome si registra prima della creazione, il file è del
motore solo quando la creazione esclusiva riesce, e si cancella solo con l'impronta registrata a copia
completa. Ogni altro caso si conserva in `.orchestrator-backup/recovered/`. Git reale in cartelle
temporanee, Drive simulato, collisione e guasti iniettati in `_copy_exclusive` e `_replace`.
"""
import os
import unittest
from unittest.mock import patch

import test_v05_storage as v05
from helpers import git
from orchestrator.core import storage as storage_mod

Crash = v05.Crash


class PartialOwnership(v05.StorageEnv):
    mode = 'gdrive'
    project_folder = v05.GoogleDriveMode.project_folder
    storage_cfg = v05.GoogleDriveMode.storage_cfg
    service = v05.GoogleDriveMode.service
    bundles = v05.GoogleDriveMode.bundles

    def bundle_dir(self):
        return self.pdir / storage_mod.BACKUP_DIR

    def head(self):
        return self.origin_git('rev-parse', 'main').strip()

    def backed_up(self):
        head = self.head()
        return [n for n in self.bundles()
                if head in git(self.root, '--git-dir', str(self.origin()), 'bundle', 'list-heads',
                               str(self.bundle_dir() / n))]

    def copies(self, data):
        return [p for p in self.pdir.rglob('*') if p.is_file() and p.read_bytes() == data]

    def test_file_found_at_the_reserved_name_is_never_deleted(self):
        """Prova P del verificatore: il file compare subito prima della creazione esclusiva."""
        svc = self.service()
        self.until_done(svc)
        real = storage_mod._copy_exclusive
        done = []

        def collide(src, dst, *a, **kw):
            if '.bundle.partial-' in str(dst) and not done:
                done.append(dst)
                with open(dst, 'wb') as f:
                    f.write(b'unowned')
            return real(src, dst, *a, **kw)
        with patch.object(storage_mod, '_copy_exclusive', collide):
            svc.tick()
        self.assertEqual(self.read('src/a.txt'), 'A')
        [found] = self.copies(b'unowned')
        self.assertTrue(self.events('storage_backup_failed'))
        svc.tick()
        self.assertEqual(self.copies(b'unowned'), [found])  # mai cancellato, nemmeno spostato
        self.assertEqual(len(self.backed_up()), 1)  # pubblicato con un altro nome
        self.assertEqual(self.state()['backup']['head'], self.head())

    def test_partial_changed_after_a_failed_publication_is_kept(self):
        svc = self.service()
        self.until_done(svc)
        real = storage_mod._replace

        def disk_full(src, dst):
            if str(dst).endswith('.bundle'):
                raise OSError('disk full')
            return real(src, dst)
        with patch.object(storage_mod, '_replace', disk_full):
            svc.tick()
        partial = self.bundle_dir() / self.state()['backup']['partial']
        partial.write_bytes(b'modified by hand')
        svc.tick()
        self.assertFalse(partial.exists())
        [kept] = self.copies(b'modified by hand')
        self.assertIn(storage_mod.RECOVERED_DIR, kept.relative_to(self.bundle_dir()).parts)
        self.assertEqual(len(self.backed_up()), 1)
        self.assertTrue(self.events('storage_kept'))

    def test_partial_interrupted_during_the_copy_is_kept(self):
        """Copia interrotta: il file è del motore ma il contenuto non è verificato, quindi si conserva."""
        svc = self.service()
        self.until_done(svc)
        real = storage_mod._copy_exclusive
        seen = []

        def power_cut(src, dst, *a, **kw):
            real(src, dst, *a, **kw)
            seen.append(dst)
            raise Crash()
        with patch.object(storage_mod, '_copy_exclusive', power_cut), self.assertRaises(Crash):
            svc.tick()
        [dst] = seen
        with open(dst, 'rb') as f:
            data = f.read()
        svc = self.restart(svc)
        svc.tick()
        self.assertFalse(os.path.exists(dst))
        recovered = self.bundle_dir() / storage_mod.RECOVERED_DIR
        self.assertEqual([p.name for p in recovered.rglob('*') if p.is_file() and p.read_bytes() == data],
                         [os.path.basename(dst)])  # conservato, non cancellato
        self.assertEqual(len(self.backed_up()), 1)

    def test_partial_recorded_by_the_previous_version_is_kept(self):
        """Compatibilità: stato rc1 con il solo nome del parziale (proprietà non registrata)."""
        svc = self.service()
        self.until_done(svc)
        st = self.state()
        name = 'history-00000000T000000000000Z-0.bundle.partial-0000aaaa'
        st.setdefault('backup', {})['partial'] = name
        for key in ('partial_owned', 'partial_sha256'):
            st['backup'].pop(key, None)
        svc.storage.save(st)
        (self.bundle_dir() / name).write_bytes(b'whose is it')
        svc.tick()
        self.assertFalse((self.bundle_dir() / name).exists())
        self.assertEqual(len(self.copies(b'whose is it')), 1)
        self.assertEqual(len(self.backed_up()), 1)

    def test_unchanged_partial_of_the_engine_is_removed(self):
        """Regressione: il parziale del motore, completo e identico, si toglie come prima."""
        svc = self.service()
        self.until_done(svc)
        with patch.object(storage_mod, '_replace', side_effect=OSError('disk full')):
            svc.tick()
        st = self.state()['backup']
        self.assertTrue(st['partial_owned'])
        self.assertTrue(st['partial_sha256'])
        svc.tick()
        self.assertFalse([n for n in os.listdir(self.bundle_dir()) if '.partial-' in n])
        self.assertFalse((self.bundle_dir() / storage_mod.RECOVERED_DIR).exists())
        self.assertEqual(len(self.backed_up()), 1)


if __name__ == '__main__':
    unittest.main()
