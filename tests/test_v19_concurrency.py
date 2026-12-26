"""V19 (V4RC1.2 X01, X02): nessun file dell'utente perso durante l'aggiornamento della cartella.

X01: un salvataggio che arriva fra il controllo dell'impronta e la sostituzione (o la cancellazione)
non viene mai perso. X02: la cartella di lavoro è univoca, creata in esclusiva e registrata; ciò che
il motore non ha creato non viene mai cancellato. Git reale in cartelle temporanee, agenti e orologio
simulati, guasti iniettati in `_replace` e `file_hash`.
"""
import errno
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_v05_storage import Crash, StorageEnv
from orchestrator.core import storage as storage_mod
from orchestrator.core.service import Service


def same(a, b):
    return os.path.abspath(str(a)) == os.path.abspath(str(b))


class V19Env(StorageEnv):
    def staging_dirs(self):
        return sorted(p.name for p in self.pdir.iterdir() if p.name.startswith(storage_mod.UPDATE_DIR))

    def recovered(self):
        d = self.pdir / storage_mod.BACKUP_DIR / storage_mod.RECOVERED_DIR
        return {p.relative_to(d).as_posix().split('/', 1)[1]: p.read_text(encoding='utf-8')
                for p in d.rglob('*') if p.is_file()} if d.exists() else {}

    def change_keep(self, delete=False):
        step = {'write': {'src/a.txt': 'A'}, 'status': 'DONE'}
        if delete:
            step['delete'] = ['src/keep.txt']
        else:
            step['write']['src/keep.txt'] = 'new keep\n'
        self.set_scenario({'code': [step], 'review': [{'verdict': 'APPROVED'}]})


class LateSave(V19Env):
    """X01: la copia più recente non sparisce mai, né in sostituzione né in cancellazione."""

    def test_save_just_before_the_replacement_is_kept_and_asked(self):
        self.change_keep()
        svc = self.service()
        self.until_done(svc)
        real = storage_mod._replace
        dest = self.pdir / 'src' / 'keep.txt'

        def save_first(src, dst):
            if same(dst, dest):
                self.write('src/keep.txt', 'late save\n')  # l'utente salva un istante prima
            return real(src, dst)
        with patch.object(storage_mod, '_replace', save_first):
            svc.tick()
        self.assertEqual(self.read('src/keep.txt'), 'late save\n')
        self.assertEqual(self.read('src/a.txt'), 'A')
        svc.tick()
        [q] = self.storage_questions(svc)
        self.assertIn('src/keep.txt', q['problem'])
        self.assertEqual(self.origin_show('src/keep.txt'), 'new keep\n')  # la versione approvata resta nella storia
        self.assertEqual(self.staging_dirs(), [])

    def save_right_after_the_check(self, delete):
        """Il motore legge l'impronta del file (uguale all'ultima esportazione) e l'utente salva subito dopo."""
        self.change_keep(delete=delete)
        svc = self.service()
        self.until_done(svc)
        real_hash, real_apply = storage_mod.file_hash, storage_mod.Storage._apply
        dest = self.pdir / 'src' / 'keep.txt'
        state = {'applying': False, 'done': False}

        def check_then_save(path):
            h = real_hash(path)
            if state['applying'] and not state['done'] and same(path, dest) and h is not None:
                state['done'] = True
                self.write('src/keep.txt', 'saved right after the check\n')
            return h

        def applying(storage, *a, **kw):
            state['applying'] = True
            return real_apply(storage, *a, **kw)
        with patch.object(storage_mod, 'file_hash', check_then_save), \
                patch.object(storage_mod.Storage, '_apply', applying):
            svc.tick()
        self.assertTrue(state['done'])
        self.assertEqual(self.read('src/keep.txt'), 'saved right after the check\n')
        self.assertEqual(self.read('src/a.txt'), 'A')
        svc.tick()
        [q] = self.storage_questions(svc)
        self.assertIn('src/keep.txt', q['problem'])
        self.assertEqual(self.recovered(), {})
        self.assertEqual(self.staging_dirs(), [])

    def test_save_just_after_the_check_is_kept_on_replacement(self):
        self.save_right_after_the_check(delete=False)

    def test_save_just_after_the_check_is_kept_on_removal(self):
        self.save_right_after_the_check(delete=True)

    def test_crash_after_the_old_file_was_moved_is_recovered(self):
        self.change_keep()
        svc = self.service()
        self.until_done(svc)
        real = storage_mod._move_aside

        def power_cut(src, dst):
            real(src, dst)
            if same(src, self.pdir / 'src' / 'keep.txt'):
                raise Crash()  # il file vecchio è stato spostato, quello nuovo non ancora pubblicato
        with patch.object(storage_mod, '_move_aside', power_cut), self.assertRaises(Crash):
            svc.tick()
        self.assertFalse((self.pdir / 'src' / 'keep.txt').exists())
        svc = self.restart(svc)
        svc.tick()
        self.assertEqual(self.read('src/keep.txt'), 'new keep\n')
        self.assertEqual(self.read('src/a.txt'), 'A')
        svc.tick()
        self.assertEqual(self.storage_questions(svc), [])
        self.assertEqual(self.staging_dirs(), [])
        self.assertTrue(self.events('storage_recovered'))

    def test_new_file_saved_while_the_old_one_was_moved_wins(self):
        self.change_keep()
        svc = self.service()
        self.until_done(svc)
        real = storage_mod._move_aside

        def power_cut(src, dst):
            real(src, dst)
            if same(src, self.pdir / 'src' / 'keep.txt'):
                raise Crash()
        with patch.object(storage_mod, '_move_aside', power_cut), self.assertRaises(Crash):
            svc.tick()
        self.write('src/keep.txt', 'written while stopped\n')
        svc = self.restart(svc)
        svc.tick()
        svc.tick()
        self.assertEqual(self.read('src/keep.txt'), 'written while stopped\n')
        [q] = self.storage_questions(svc)
        self.assertIn('src/keep.txt', q['problem'])
        self.assertEqual(self.staging_dirs(), [])


class SaveDuringTheMove(V19Env):
    """X01 (gate): un salvataggio con file temporaneo e rinomina che arriva DURANTE lo spostamento del
    file dell'utente (fra collegamento o copia e rimozione, o subito dopo la rinomina) non si perde mai.

    Il salvataggio si inietta dentro `os.link`/`os.unlink`/`os.rename`: con collegamento+rimozione la
    rimozione cancellerebbe proprio il file appena salvato."""

    def atomic_save(self, rel, text):
        dest = self.pdir / rel
        tmp = dest.with_name(dest.name + '.tmp~')
        tmp.write_bytes(text.encode('utf-8'))
        os.replace(str(tmp), str(dest))  # come un editor: file temporaneo e rinomina

    def saving_during_move(self, rel, text, no_links=False):
        """Patch che salva `rel` una volta, appena il motore ha preso il file ma prima che lo tolga."""
        target = self.pdir / rel
        real_link, real_unlink, real_rename = os.link, os.unlink, os.rename
        done = []

        def save_once():
            if not done:
                done.append(True)
                self.atomic_save(rel, text)

        def link(src, dst, *a, **kw):
            if no_links:
                raise OSError(errno.EPERM, 'hard links not permitted')
            return real_link(src, dst, *a, **kw)

        def unlink(path, *a, **kw):
            if same(path, target):
                save_once()  # fra collegamento (o copia) e rimozione
            return real_unlink(path, *a, **kw)

        def rename(src, dst, *a, **kw):
            out = real_rename(src, dst, *a, **kw)
            if same(src, target):
                save_once()  # subito dopo la rinomina atomica
            return out
        patches = [patch.object(storage_mod.os, 'link', link), patch.object(storage_mod.os, 'unlink', unlink),
                   patch.object(storage_mod.os, 'rename', rename)]
        return patches, done

    def run_patched(self, svc, patches):
        for p in patches:
            p.start()
        try:
            svc.tick()
        finally:
            for p in reversed(patches):
                p.stop()

    def update(self, no_links):
        self.change_keep()
        svc = self.service()
        self.until_done(svc)
        patches, done = self.saving_during_move('src/keep.txt', 'late save\n', no_links)
        self.run_patched(svc, patches)
        self.assertTrue(done)
        self.assertEqual(self.read('src/keep.txt'), 'late save\n')
        self.assertEqual(self.read('src/a.txt'), 'A')
        svc.tick()
        self.assertEqual(self.read('src/keep.txt'), 'late save\n')
        [q] = self.storage_questions(svc)
        self.assertIn('src/keep.txt', q['problem'])
        self.assertEqual(self.origin_show('src/keep.txt'), 'new keep\n')

    def test_update_keeps_a_save_made_during_the_move(self):
        self.update(no_links=False)

    @unittest.skipIf(os.name == 'nt', 'POSIX branch')
    def test_update_keeps_a_save_made_during_the_move_without_hard_links(self):
        self.update(no_links=True)

    def discard(self, no_links):
        svc = self.service()
        self.write('src/keep.txt', 'my keep\n')
        svc.tick()
        [q] = self.storage_questions(svc)
        self.assertTrue(self.answer(svc, q['id'], '2')['ok'])
        patches, done = self.saving_during_move('src/keep.txt', 'late save\n', no_links)
        self.run_patched(svc, patches)
        self.assertTrue(done)
        self.assertEqual(self.read('src/keep.txt'), 'late save\n')
        [aside] = list((self.pdir / storage_mod.BACKUP_DIR / 'discarded').iterdir())
        self.assertEqual((aside / 'src' / 'keep.txt').read_text(encoding='utf-8'), 'my keep\n')
        svc.tick()
        self.assertEqual(self.read('src/keep.txt'), 'late save\n')
        [q2] = self.storage_questions(svc)
        self.assertIn('src/keep.txt', q2['problem'])

    def test_discard_keeps_a_save_made_during_the_move(self):
        self.discard(no_links=False)

    @unittest.skipIf(os.name == 'nt', 'POSIX branch')
    def test_discard_keeps_a_save_made_during_the_move_without_hard_links(self):
        self.discard(no_links=True)

    def test_failed_publication_puts_the_moved_file_back_in_place(self):
        """La pubblicazione e il ripristino con collegamento falliscono: il file torna al suo posto con la
        rinomina inversa, non resta nascosto nella cartella di lavoro."""
        self.change_keep()
        svc = self.service()
        self.until_done(svc)
        dest = self.pdir / 'src' / 'keep.txt'
        real = storage_mod._replace

        def broken(src, dst):
            if same(dst, dest):
                raise OSError(errno.EIO, 'input/output error')
            return real(src, dst)
        with patch.object(storage_mod, '_replace', broken):
            svc.tick()
        self.assertEqual(self.read('src/keep.txt'), 'keep\n')
        self.assertEqual(self.read('src/a.txt'), 'A')
        self.assertTrue(self.events('storage_error'))
        self.assertEqual(self.recovered(), {})
        svc.tick()
        self.assertEqual(self.read('src/keep.txt'), 'new keep\n')
        self.assertEqual(self.storage_questions(svc), [])

    def test_user_file_is_never_copied_when_it_cannot_be_renamed(self):
        """Se la rinomina non riesce il file resta dov'è: mai copia seguita da rimozione."""
        self.change_keep()
        svc = self.service()
        self.until_done(svc)
        target = self.pdir / 'src' / 'keep.txt'
        real_rename, real_copy, real_link = os.rename, storage_mod._copy_exclusive, os.link
        touched = []

        def rename(src, dst, *a, **kw):
            if same(src, target):
                raise OSError(errno.EXDEV, 'cross-device link')
            return real_rename(src, dst, *a, **kw)

        def copy(src, dst):
            if same(src, target):
                touched.append('copy')
            return real_copy(src, dst)

        def link(src, dst, *a, **kw):
            if same(src, target):
                touched.append('link')
            return real_link(src, dst, *a, **kw)
        with patch.object(storage_mod.os, 'rename', rename), patch.object(storage_mod.os, 'link', link), \
                patch.object(storage_mod, '_copy_exclusive', copy):
            svc.tick()
        self.assertEqual(touched, [])
        self.assertEqual(self.read('src/keep.txt'), 'keep\n')
        self.assertTrue(self.events('storage_error'))
        svc.tick()
        self.assertEqual(self.read('src/keep.txt'), 'new keep\n')
        self.assertEqual(self.read('src/a.txt'), 'A')


class EngineFolder(V19Env):
    """X02: si cancella solo ciò che il motore ha creato e registrato."""

    def test_folder_with_the_old_fixed_name_is_never_removed(self):
        self.write('.orchestrator-update/user.txt', 'mine\n')
        self.write('.orchestrator-update/sub/notes.txt', 'notes\n')
        svc = self.service()
        self.until_done(svc)
        svc.tick()
        svc.tick()
        self.assertEqual(self.read('src/a.txt'), 'A')
        self.assertEqual(self.read('.orchestrator-update/user.txt'), 'mine\n')
        self.assertEqual(self.read('.orchestrator-update/sub/notes.txt'), 'notes\n')
        self.assertNotIn('.orchestrator-update/user.txt', self.origin_files())
        self.assertEqual(self.storage_questions(svc), [])

    def test_work_folder_is_unique_registered_before_it_exists_and_removed(self):
        svc = self.service()
        self.until_done(svc)
        real_mkdir = os.mkdir
        seen = []

        def mkdir(path, *a, **kw):
            name = os.path.basename(str(path))
            if name.startswith(storage_mod.UPDATE_DIR):
                seen.append((name, name in (self.state().get('stagings') or {})))
            return real_mkdir(path, *a, **kw)
        with patch.object(storage_mod.os, 'mkdir', mkdir):
            svc.tick()
        self.assertEqual(self.read('src/a.txt'), 'A')
        [(name, registered)] = seen
        self.assertNotEqual(name, storage_mod.UPDATE_DIR)
        self.assertTrue(registered)
        self.assertEqual(self.staging_dirs(), [])
        self.assertEqual(self.state().get('stagings'), {})

    def test_name_collision_stops_without_touching_the_folder(self):
        self.write('.orchestrator-update-0000000000aa/mine.txt', 'mine\n')
        svc = self.service()
        self.until_done(svc)
        with patch.object(storage_mod, '_token', return_value='0000000000aa'):
            svc.tick()
        self.assertFalse((self.pdir / 'src' / 'a.txt').exists())
        self.assertEqual(self.read('.orchestrator-update-0000000000aa/mine.txt'), 'mine\n')
        self.assertTrue(self.events('storage_error'))
        svc.tick()  # nuovo nome: l'aggiornamento riesce, la cartella dell'utente resta
        self.assertEqual(self.read('src/a.txt'), 'A')
        self.assertEqual(self.read('.orchestrator-update-0000000000aa/mine.txt'), 'mine\n')
        self.assertEqual(self.staging_dirs(), ['.orchestrator-update-0000000000aa'])

    def test_unknown_file_inside_the_work_folder_is_kept_not_deleted(self):
        self.change_keep()
        svc = self.service()
        self.until_done(svc)
        real = storage_mod._replace
        dropped = []

        def drop_file(src, dst):
            if not dropped:
                [stage] = [p for p in self.pdir.iterdir() if p.name.startswith(storage_mod.UPDATE_DIR + '-')]
                (stage / 'new' / 'stranger.txt').write_text('not from the engine\n', encoding='utf-8')
                dropped.append(stage)
            return real(src, dst)
        with patch.object(storage_mod, '_replace', drop_file):
            svc.tick()
        self.assertEqual(self.read('src/keep.txt'), 'new keep\n')
        self.assertEqual(self.staging_dirs(), [])
        kept = self.recovered()
        self.assertEqual([v for k, v in kept.items() if k.endswith('stranger.txt')], ['not from the engine\n'])
        self.assertTrue(self.events('storage_kept'))

    def test_interrupted_update_of_the_previous_version_is_completed(self):
        """Compatibilità: journal V05 con la cartella fissa; solo i file preparati allora si tolgono."""
        self.change_keep()
        svc = self.service()
        self.until_done(svc)
        storage = svc.storage
        head = svc.store.integration('app', 'main')['head']
        d, _ = svc.pipeline.ensure_integration('app', 'main')
        st = storage.load()
        name, new = storage._stage(d, head, storage.exclusions(head), st)
        legacy = self.pdir / storage_mod.UPDATE_DIR
        os.rename(self.pdir / name / 'new', legacy)
        os.rmdir(self.pdir / name)
        st.pop('stagings')
        st['journal'] = {'op': 'export', 'commit': head, 'old': st['exported']['files'], 'new': new,
                         'started': '2026-01-01T00:00:00Z'}
        storage.save(st)
        self.write('.orchestrator-update/mine.txt', 'mine\n')
        svc = self.restart(svc)
        svc.tick()
        self.assertEqual(self.read('src/a.txt'), 'A')
        self.assertEqual(self.read('src/keep.txt'), 'new keep\n')
        self.assertEqual(sorted(p.relative_to(legacy).as_posix() for p in legacy.rglob('*') if p.is_file()),
                         ['mine.txt'])
        self.assertEqual(self.staging_dirs(), [storage_mod.UPDATE_DIR])
        svc.tick()
        self.assertEqual(self.storage_questions(svc), [])


class NoOverwritePrimitive(unittest.TestCase):
    """`_replace` non rimpiazza mai: nemmeno quando i collegamenti fisici non sono ammessi."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / 'new').write_text('engine\n', encoding='utf-8')
        (self.root / 'dest').write_text('user\n', encoding='utf-8')

    def check(self):
        with self.assertRaises(FileExistsError):
            storage_mod._replace(str(self.root / 'new'), str(self.root / 'dest'))
        self.assertEqual((self.root / 'dest').read_text(encoding='utf-8'), 'user\n')
        self.assertEqual((self.root / 'new').read_text(encoding='utf-8'), 'engine\n')
        storage_mod._replace(str(self.root / 'new'), str(self.root / 'other'))
        self.assertFalse((self.root / 'new').exists())
        self.assertEqual((self.root / 'other').read_text(encoding='utf-8'), 'engine\n')

    def test_never_replaces_an_existing_file(self):
        self.check()

    @unittest.skipIf(os.name == 'nt', 'POSIX branch')
    def test_without_hard_links_copies_into_a_new_file(self):
        with patch.object(storage_mod.os, 'link', side_effect=OSError(errno.EPERM, 'not permitted')):
            self.check()


if __name__ == '__main__':
    unittest.main()
