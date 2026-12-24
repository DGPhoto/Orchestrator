"""V37 (V4RC1.5 X03, X04; V4RC13-X04 variante): il backup della storia non cancella mai un file arrivato al
posto del suo parziale e non conta come fatto un bundle che non è valido.

X03: dopo una pubblicazione fallita, al tentativo successivo il parziale registrato viene sostituito
(file temporaneo e rinomina) proprio mentre il motore lo toglie: quei byte devono restare.
X04: il parziale cambia fra la copia e la pubblicazione (conflitto della sincronizzazione): il file
pubblicato non è il bundle verificato. Non deve essere registrato come backup della versione corrente;
si conserva e si riprova.

Git reale in cartelle temporanee, Drive e orologio simulati, guasti iniettati nelle primitive del sistema.
"""
import os
import unittest
from unittest.mock import patch

import test_v05_storage as v05
from helpers import git
from orchestrator.core import storage as storage_mod

UNOWNED = b'unowned'


def atomic_write(path, data):
    tmp = str(path) + '.tmp~'
    with open(tmp, 'wb') as f:
        f.write(data)
    os.replace(tmp, str(path))


class DriveBackup(v05.StorageEnv):
    mode = 'gdrive'
    project_folder = v05.GoogleDriveMode.project_folder
    storage_cfg = v05.GoogleDriveMode.storage_cfg
    service = v05.GoogleDriveMode.service
    bundles = v05.GoogleDriveMode.bundles

    def bundle_dir(self):
        return self.pdir / storage_mod.BACKUP_DIR

    def head(self):
        return self.origin_git('rev-parse', 'main').strip()

    def copies(self, data):
        return [p for p in self.pdir.rglob('*') if p.is_file() and p.read_bytes() == data]

    def verify(self, name):
        try:
            git(self.root, '--git-dir', str(self.origin()), 'bundle', 'verify', '-q', str(self.bundle_dir() / name))
            return True
        except Exception:
            return False

    def current(self):
        """Bundle validi che contengono la versione corrente."""
        head = self.head()
        out = []
        for n in self.bundles():
            if not self.verify(n):
                continue
            heads = git(self.root, '--git-dir', str(self.origin()), 'bundle', 'list-heads', str(self.bundle_dir() / n))
            if head in heads:
                out.append(n)
        return out


class PartialReplacedBeforeRemoval(DriveBackup):
    """V4RC15-X03."""

    def test_replacement_right_before_the_removal_is_kept(self):
        svc = self.service()
        self.until_done(svc)
        real_replace = storage_mod._replace

        def failing(src, dst, *a, **kw):
            if str(dst).endswith('.bundle'):
                raise OSError('input/output error')
            return real_replace(src, dst, *a, **kw)
        with patch.object(storage_mod, '_replace', failing):
            svc.tick()
        partial = str(self.bundle_dir() / self.state()['backup']['partial'])
        self.assertTrue(os.path.exists(partial))
        real_unlink, real_rename = os.unlink, os.rename
        real_noreplace = getattr(storage_mod, '_rename_noreplace', None)
        fired = []

        def swap(path):
            if not fired and same(path, partial):
                fired.append(path)
                atomic_write(partial, UNOWNED)  # un altro programma sostituisce il file proprio ora

        def unlink(path, *a, **kw):
            swap(path)  # subito prima della vera rimozione di quel nome
            return real_unlink(path, *a, **kw)

        def rename(src, dst, *a, **kw):
            swap(src)
            return real_rename(src, dst, *a, **kw)

        def noreplace(src, dst):
            swap(src)
            return real_noreplace(src, dst)
        with patch.object(storage_mod.os, 'unlink', unlink), patch.object(storage_mod.os, 'rename', rename), \
                patch.object(storage_mod, '_rename_noreplace', noreplace, create=True):
            svc.tick()
        self.assertTrue(fired)
        self.assertEqual(len(self.copies(UNOWNED)), 1)  # i byte estranei restano, anche in recovered/
        self.assertEqual(self.state()['backup']['head'], self.head())  # e il backup è riuscito
        self.assertEqual(len(self.current()), 1)


class BundleChangedInTransit(DriveBackup):
    """V4RC15-X04."""

    def test_bundle_changed_before_publication_is_not_counted(self):
        svc = self.service()
        self.until_done(svc)  # nuova integrazione: il backup avviene al giro dopo
        real_replace = storage_mod._replace
        changed = []

        def conflict(src, dst, *a, **kw):
            if str(dst).endswith('.bundle') and not changed:
                changed.append(dst)
                with open(src, 'wb') as f:
                    f.write(b'sync conflict')  # la sincronizzazione riscrive il parziale
            return real_replace(src, dst, *a, **kw)
        with patch.object(storage_mod, '_replace', conflict):
            svc.tick()
        self.assertTrue(changed)
        # Il file cambiato in transito non conta come backup (scan_seconds 0: il nuovo tentativo può
        # avvenire già nello stesso giro): ogni bundle registrato è valido e ha l'impronta registrata.
        for b in (self.state().get('backup') or {}).get('bundles', []):
            self.assertTrue(self.verify(b['name']))
            self.assertEqual(storage_mod.file_hash(self.bundle_dir() / b['name']), b['sha256'])
        self.assertTrue(self.events('storage_backup_failed'))
        for _ in range(3):
            self.clock.advance(300)
            svc.tick()
        st = self.state()['backup']
        self.assertEqual(st['head'], self.head())
        last = st['bundles'][-1]
        self.assertTrue(self.verify(last['name']))
        self.assertEqual(storage_mod.file_hash(self.bundle_dir() / last['name']), last['sha256'])
        self.assertEqual(self.current(), [last['name']])
        self.assertEqual(len(self.copies(b'sync conflict')), 1)  # il file difforme è conservato, a parte
        self.assertTrue(all(self.verify(b['name']) for b in st['bundles']))


class RotationReplacedBeforeRemoval(DriveBackup):
    """Stessa classe (V37): un vecchio bundle sostituito mentre la rotazione lo toglie non sparisce."""

    def storage_cfg(self):
        return dict(super().storage_cfg(), backup_keep=1)

    def test_old_bundle_replaced_during_rotation_is_kept(self):
        svc = self.service()
        self.until_done(svc)
        svc.tick()
        [old] = self.state()['backup']['bundles']
        self.clock.advance(60)
        path = str(self.bundle_dir() / old['name'])
        real_unlink, real_rename = os.unlink, os.rename
        real_noreplace = getattr(storage_mod, '_rename_noreplace', None)
        fired = []

        def swap(p):
            if not fired and same(p, path):
                fired.append(p)
                atomic_write(path, UNOWNED)

        def unlink(p, *a, **kw):
            swap(p)
            return real_unlink(p, *a, **kw)

        def rename(src, dst, *a, **kw):
            swap(src)
            return real_rename(src, dst, *a, **kw)

        def noreplace(src, dst):
            swap(src)
            return real_noreplace(src, dst)
        st = self.state()
        st['backup']['head'] = None  # nuovo backup della stessa storia: la rotazione toglie il vecchio
        svc.storage.save(st)
        with patch.object(storage_mod.os, 'unlink', unlink), patch.object(storage_mod.os, 'rename', rename), \
                patch.object(storage_mod, '_rename_noreplace', noreplace, create=True):
            svc.tick()
        self.assertTrue(fired)
        self.assertEqual(len(self.copies(UNOWNED)), 1)
        [new] = self.state()['backup']['bundles']
        self.assertNotEqual(new['name'], old['name'])


def same(a, b):
    return os.path.abspath(str(a)) == os.path.abspath(str(b))


if __name__ == '__main__':
    unittest.main()
