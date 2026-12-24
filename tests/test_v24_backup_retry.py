"""V24 (V4RC1.3 X04, seguito): una copia di backup fallita a metà non si accumula.

Con il disco pieno il motore riconosce i byte che ha scritto lui e toglie il parziale, a ogni tentativo; se
qualcuno ha modificato il parziale lo conserva in `.orchestrator-backup/recovered/`. Git reale in cartelle
temporanee, Drive e orologio simulati, errore di scrittura iniettato in `open`.
"""
import errno
import os
import unittest
from unittest.mock import patch

import test_v05_storage as v05
from helpers import git
from orchestrator.core import storage as storage_mod


class HalfWritten:
    """File che scrive metà del primo blocco e poi segnala il disco pieno. `extra`: byte aggiunti da altri."""

    def __init__(self, f, extra):
        self.f, self.extra = f, extra

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.f.close()

    def write(self, chunk):
        self.f.write(chunk[:len(chunk) // 2] + self.extra)
        self.f.flush()
        raise OSError(errno.ENOSPC, 'No space left on device')


def disk_full_while_copying(name='.bundle.partial-', extra=b'', times=None):
    """`times`: quante copie falliscono (None = tutte). Con `scan_seconds` 0 un giro può fare due tentativi."""
    failed = []

    def fake(path, mode='r', *a, **kw):
        f = open(path, mode, *a, **kw)
        if mode == 'xb' and name in os.path.basename(str(path)) and (times is None or len(failed) < times):
            failed.append(path)
            return HalfWritten(f, extra)
        return f
    return patch.object(storage_mod, 'open', fake, create=True)


class FailedCopies(v05.StorageEnv):
    mode = 'gdrive'
    project_folder = v05.GoogleDriveMode.project_folder
    storage_cfg = v05.GoogleDriveMode.storage_cfg
    service = v05.GoogleDriveMode.service
    bundles = v05.GoogleDriveMode.bundles

    def bundle_dir(self):
        return self.pdir / storage_mod.BACKUP_DIR

    def partials(self):
        return [n for n in os.listdir(self.bundle_dir()) if '.partial-' in n]

    def recovered(self):
        d = self.bundle_dir() / storage_mod.RECOVERED_DIR
        return [p.read_bytes() for p in d.rglob('*') if p.is_file()]

    def assert_backed_up(self):
        head = self.origin_git('rev-parse', 'main').strip()
        self.assertEqual(self.state()['backup']['head'], head)
        self.assertEqual(len([n for n in self.bundles() if head in git(
            self.root, '--git-dir', str(self.origin()), 'bundle', 'list-heads', str(self.bundle_dir() / n))]), 1)
        self.assertEqual(self.partials(), [])

    def ready(self):
        svc = self.service()
        self.until_done(svc)  # il backup della nuova versione avviene al giro dopo
        return svc

    def test_copies_failed_halfway_do_not_pile_up(self):
        svc = self.ready()
        before = self.bundles()
        with disk_full_while_copying():
            for _ in range(4):
                svc.tick()
                self.clock.advance(300)
                self.assertEqual(self.partials(), [])  # lo spazio si libera subito
                self.assertEqual(self.recovered(), [])
                self.assertEqual(self.bundles(), before)
        self.assertEqual(len(self.events('storage_backup_failed')), 1)
        self.assertEqual(self.events('storage_kept'), [])
        svc.tick()
        self.assert_backed_up()
        self.assertEqual(self.recovered(), [])

    def fail_with_partial_in_use(self, svc):
        """Copia fallita e parziale che in quel momento non si può togliere: resta registrato."""
        real = os.unlink

        def in_use(path, *a, **kw):
            if '.bundle.partial-' in str(path):
                raise PermissionError(errno.EACCES, 'in use', str(path))
            return real(path, *a, **kw)
        with disk_full_while_copying(), patch.object(storage_mod.os, 'unlink', in_use):
            svc.tick()
        [name] = self.partials()
        self.assertEqual(self.state()['backup']['partial'], name)
        return self.bundle_dir() / name

    def test_half_copy_in_use_is_removed_by_the_next_attempt_even_after_a_restart(self):
        svc = self.ready()
        self.fail_with_partial_in_use(svc)
        svc = self.restart(svc)
        svc.tick()
        self.assert_backed_up()
        self.assertEqual(self.recovered(), [])

    def test_half_copy_changed_between_two_attempts_is_kept(self):
        svc = self.ready()
        partial = self.fail_with_partial_in_use(svc)
        data = partial.read_bytes() + b'added by someone'
        partial.write_bytes(data)
        svc.tick()
        self.assertEqual(self.recovered(), [data])
        self.assert_backed_up()

    def test_half_copy_changed_before_the_error_is_kept(self):
        svc = self.ready()
        with disk_full_while_copying(extra=b'added by someone', times=1):
            svc.tick()
            svc.tick()
        [kept] = self.recovered()
        self.assertTrue(kept.endswith(b'added by someone'))
        self.assert_backed_up()
        # Il messaggio parla del backup, non di un file dell'utente cambiato durante l'aggiornamento.
        self.assertEqual(self.events('storage_kept'), [])
        self.assertIn('did not finish', str(self.events('storage_backup_failed')))

    def test_half_copy_unreadable_at_first_is_removed_by_the_next_attempt(self):
        svc = self.ready()
        real = storage_mod._prefix_hash
        calls = []

        def unreadable_once(path, source):
            calls.append(str(path))
            if len(calls) == 1:
                raise OSError(errno.EIO, 'I/O error')
            return real(path, source)
        with disk_full_while_copying(times=1), patch.object(storage_mod, '_prefix_hash', unreadable_once):
            svc.tick()
            svc.tick()
        self.assertEqual(calls, calls[:1] * 2)  # lo stesso parziale, ricontrollato
        self.assert_backed_up()
        self.assertEqual(self.recovered(), [])

    @unittest.skipIf(os.name == 'nt', 'POSIX branch')
    def test_publication_without_hard_links_leaves_no_cut_backup(self):
        """Disco senza rinomina atomica che non sostituisce (V37) e senza collegamenti fisici: si pubblica con
        una copia; se fallisce a metà non resta un bundle troncato."""
        svc = self.ready()
        before = self.bundles()
        real = storage_mod._copy_exclusive

        def copy(src, dst, *a, **kw):
            if str(dst).endswith('.bundle'):
                with disk_full_while_copying('.bundle'):
                    return real(src, dst, *a, **kw)
            return real(src, dst, *a, **kw)
        no_rename = storage_mod.NoAtomicRename(errno.EINVAL, 'not supported')
        with patch.object(storage_mod.os, 'link', side_effect=OSError(errno.EPERM, 'not permitted')), \
                patch.object(storage_mod, '_rename_noreplace', side_effect=no_rename), \
                patch.object(storage_mod, '_copy_exclusive', copy):
            for _ in range(2):
                svc.tick()
                self.clock.advance(300)
                self.assertEqual(self.bundles(), before)
        svc.tick()
        self.assert_backed_up()
        self.assertEqual(self.recovered(), [])


if __name__ == '__main__':
    unittest.main()
