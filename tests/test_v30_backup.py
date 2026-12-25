"""V30 (V4UX-28): i backup della storia non conservano senza fine i file cancellati o esclusi.

Un bundle contiene tutta la storia: togliere i bundle vecchi non basta, perché anche il più recente avrebbe
ogni file mai esistito. Si guarda quindi dentro i bundle, clonandoli e cercando il contenuto in ogni
versione. Git reale in cartelle temporanee, Drive e orologio simulati.
"""
import io
import os
import unittest
from unittest.mock import patch

import test_v05_storage as v05
from helpers import git
from orchestrator.core import storage as storage_mod
from orchestrator.core.config import ConfigError, load_config
from orchestrator.core.gitops import Git
from orchestrator.core.util import read_json, write_json

DAY = 24 * 3600
OLD_TEXT = 'words of the old file\n'


class DriveBackup(v05.StorageEnv):
    mode = 'gdrive'
    project_folder = v05.GoogleDriveMode.project_folder
    service = v05.GoogleDriveMode.service
    bundles = v05.GoogleDriveMode.bundles
    extra = {}

    def storage_cfg(self):
        return dict(v05.GoogleDriveMode.storage_cfg(self), **self.extra)

    def plan(self):
        # Il task aspetta un'approvazione e non parte: le versioni nascono dalle modifiche importate.
        wait = [{'id': 'START', 'role': 'technical_lead', 'stage': 'start'}]
        return dict(super().plan(), tasks=[self.task('T1', ['src/*'], approval_required=wait)])

    def bundle_dir(self):
        return self.pdir / storage_mod.BACKUP_DIR

    def configure(self, svc, **over):
        """L'utente cambia project.json e riavvia: le impostazioni di archiviazione si leggono all'avvio."""
        cfg = read_json(self.instance / 'project.json')
        cfg['storage'].update(over)
        write_json(self.instance / 'project.json', cfg)
        return self.restart(svc, 'op')

    def head(self):
        return self.origin_git('rev-parse', 'main').strip()

    def save_version(self, svc, changes):
        """L'utente cambia la cartella (None = cancella) e sceglie "import"."""
        self.clock.advance(60)  # nomi dei bundle in ordine di tempo
        for rel, text in changes.items():
            if text is None:
                (self.pdir / rel).unlink()
            else:
                self.write(rel, text)
        svc.tick()
        [q] = self.storage_questions(svc)
        self.answer(svc, q['id'], '1')
        svc.tick()
        self.assertEqual(self.state()['backup']['head'], self.head())

    def restore(self, name):
        clone = self.root / f'restored-{len(list(self.root.glob("restored-*")))}'
        git(self.root, 'clone', '-q', str(self.bundle_dir() / name), str(clone))
        return clone

    def paths_in(self, name):
        """Ogni percorso di ogni versione contenuta nel bundle."""
        clone = self.restore(name)
        return set(git(clone, '-c', 'core.quotepath=false', 'log', '--all', '-m', '--no-renames', '--name-only',
                       '--format=').splitlines()) - {''}

    def texts_in(self, name):
        clone = self.restore(name)
        ids = [x.split()[0] for x in git(clone, 'rev-list', '--all', '--objects').splitlines()]
        return [git(clone, 'cat-file', 'blob', i) + '\n' for i in ids if git(clone, 'cat-file', '-t', i) == 'blob']


class DeletedFiles(DriveBackup):
    def test_deleted_file_leaves_the_backups_after_the_period(self):
        self.write('old.txt', OLD_TEXT)
        svc = self.service()
        self.save_version(svc, {'old.txt': None})
        self.assertIn(OLD_TEXT, self.texts_in(self.bundles()[-1]))  # entro il periodo si può ancora recuperare
        self.clock.advance(29 * DAY)
        svc.tick()
        self.assertIn(OLD_TEXT, self.texts_in(self.bundles()[-1]))
        self.clock.advance(2 * DAY)  # nessuna nuova versione: il backup si rifà da sé
        svc.tick()
        self.assertTrue(self.bundles())
        for name in self.bundles():
            self.assertNotIn(OLD_TEXT, self.texts_in(name))
            self.assertNotIn('old.txt', self.paths_in(name))
        svc.tick()
        self.assertEqual(len(self.bundles()), 1)  # e una volta sola

    def test_rest_of_the_history_is_complete_and_the_project_is_untouched(self):
        self.write('old.txt', OLD_TEXT)
        svc = self.service()
        self.save_version(svc, {'base.txt': 'second\n'})
        self.save_version(svc, {'old.txt': None, 'src/"q" è.txt' if os.name != 'nt' else 'src/è.txt': 'new\n'})
        before, files = self.origin_git('rev-list', '--all'), self.origin_files()
        folder = {p: p.read_bytes() for p in self.pdir.rglob('*')
                  if p.is_file() and storage_mod.BACKUP_DIR not in p.parts}
        self.clock.advance(31 * DAY)
        svc.tick()
        [name] = self.bundles()
        clone = self.restore(name)
        self.assertEqual(git(clone, 'log', '--format=%an|%ae|%at|%ct|%s').splitlines(),
                         self.origin_git('log', '--format=%an|%ae|%at|%ct|%s', 'main').splitlines())
        self.assertEqual(sorted(x for x in git(clone, 'ls-tree', '-r', '-z', '--name-only', 'HEAD').split('\0') if x),
                         files)
        self.assertTrue({'base\n', 'second\n'} <= set(self.texts_in(name)))  # le versioni dei file presenti restano
        self.assertEqual(self.origin_git('rev-list', '--all'), before)  # la storia privata non cambia
        self.assertEqual(self.origin_git('log', '--all', '--format=', '--name-only', '--', 'old.txt').split(),
                         ['old.txt', 'old.txt'])
        self.assertEqual({p: p.read_bytes() for p in folder}, folder)

    def test_file_created_again_keeps_only_its_new_content(self):
        self.write('old.txt', OLD_TEXT)
        svc = self.service()
        self.save_version(svc, {'old.txt': None})
        self.clock.advance(31 * DAY)
        svc.tick()
        self.save_version(svc, {'old.txt': 'a new file\n'})
        texts = self.texts_in(self.bundles()[-1])
        self.assertIn('a new file\n', texts)
        self.assertNotIn(OLD_TEXT, texts)

    def test_file_put_back_in_time_is_not_removed(self):
        self.write('old.txt', OLD_TEXT)
        svc = self.service()
        self.save_version(svc, {'old.txt': None})
        self.clock.advance(10 * DAY)
        self.save_version(svc, {'old.txt': 'back\n'})
        self.clock.advance(31 * DAY)
        svc.tick()
        self.assertTrue({OLD_TEXT, 'back\n'} <= set(self.texts_in(self.bundles()[-1])))

    def test_period_continues_after_a_restart_and_a_failure(self):
        self.write('old.txt', OLD_TEXT)
        svc = self.service()
        self.save_version(svc, {'old.txt': None})
        self.clock.advance(31 * DAY)
        svc = self.restart(svc)
        before = self.bundles()
        with patch.object(storage_mod.Storage, '_without', side_effect=OSError('disk full')):
            svc.tick()
        self.assertTrue(set(self.bundles()) & set(before))  # nessun nuovo backup: l'ultimo buono resta
        self.assertTrue(self.events('storage_backup_failed'))
        svc.tick()
        self.assertEqual(len(self.bundles()), 1)
        self.assertNotIn(OLD_TEXT, self.texts_in(self.bundles()[0]))


class NoPeriod(DriveBackup):
    extra = {'backup_days': 0}

    def test_zero_days_keeps_only_the_newest_without_deleted_files(self):
        self.write('old.txt', OLD_TEXT)
        svc = self.service()
        self.save_version(svc, {'old.txt': None})
        svc.tick()
        [name] = self.bundles()
        self.assertNotIn(OLD_TEXT, self.texts_in(name))


class OldBundles(DriveBackup):
    def test_old_bundles_are_removed_by_age_without_new_versions(self):
        svc = self.service()
        self.save_version(svc, {'base.txt': 'second\n'})
        self.assertEqual(len(self.bundles()), 2)
        newest = self.bundles()[-1]
        self.write('.orchestrator-backup/history-00000000T000000000000Z-mine.bundle', 'mine\n')
        self.clock.advance(31 * DAY)
        svc.tick()
        self.assertEqual(self.bundles(), ['history-00000000T000000000000Z-mine.bundle', newest])

    def test_damaged_newest_backup_is_replaced_before_the_old_ones_go(self):
        svc = self.service()
        self.save_version(svc, {'base.txt': 'second\n'})
        old, newest = self.bundles()
        (self.bundle_dir() / newest).write_bytes(b'damaged')
        self.clock.advance(31 * DAY)
        with patch.object(storage_mod.Storage, '_backup', return_value=False):  # il nuovo backup non riesce
            svc.tick()
        self.assertIn(old, self.bundles())
        svc.tick()
        self.assertNotIn(old, self.bundles())
        self.assertIn('second\n', self.texts_in(self.bundles()[-1]))
        self.assertEqual((self.bundle_dir() / newest).read_bytes(), b'damaged')  # non è più del motore: resta

    def test_bundles_recorded_by_the_previous_version_expire_too(self):
        svc = self.service()
        self.save_version(svc, {'base.txt': 'second\n'})
        st = self.state()
        b = st['backup']
        st['backup'] = {'head': b['head'], 'at': b['at'], 'partial': None,
                        'bundles': [{'name': x['name'], 'sha256': x['sha256']} for x in b['bundles']]}
        svc.storage.save(st)
        svc = self.restart(svc)
        svc.tick()
        self.assertEqual(len(self.bundles()), 2)  # niente di escluso: nessun backup in più
        self.clock.advance(31 * DAY)
        svc.tick()
        self.assertEqual(len(self.bundles()), 1)

    def test_backup_false_deletes_them_all_and_true_starts_again(self):
        svc = self.service()
        self.save_version(svc, {'base.txt': 'second\n'})
        self.write('.orchestrator-backup/notes.txt', 'mine\n')
        svc = self.configure(svc, backup=False)
        svc.tick()
        self.assertEqual(self.bundles(), [])
        self.assertEqual(self.read('.orchestrator-backup/notes.txt'), 'mine\n')
        self.assertEqual(self.read('base.txt'), 'second\n')
        self.save_version_without_backup(svc)
        self.assertEqual(self.bundles(), [])
        svc = self.configure(svc, backup=True)
        svc.tick()
        self.assertEqual(len(self.bundles()), 1)

    def save_version_without_backup(self, svc):
        self.write('base.txt', 'third\n')
        svc.tick()
        [q] = self.storage_questions(svc)
        self.answer(svc, q['id'], '1')
        svc.tick()
        self.assertEqual(self.origin_show('base.txt'), 'third\n')

    def test_bundles_left_after_changing_mode_expire(self):
        svc = self.service()
        self.assertEqual(len(self.bundles()), 1)
        svc = self.configure(svc, mode='local')
        svc.tick()
        self.assertEqual(len(self.bundles()), 1)
        self.clock.advance(31 * DAY)
        svc.tick()
        self.assertEqual(self.bundles(), [])


class ExcludedFiles(DriveBackup):
    def assert_never(self, *paths):
        self.assertTrue(self.bundles())
        for name in self.bundles():
            self.assertFalse(self.paths_in(name) & set(paths), name)

    def test_file_excluded_later_leaves_every_backup_at_once(self):
        self.write('out/report.txt', OLD_TEXT)
        svc = self.service()
        self.save_version(svc, {'base.txt': 'second\n'})
        self.assertIn('out/report.txt', self.paths_in(self.bundles()[-1]))
        svc = self.configure(svc, ignore=['out/'])
        svc.tick()
        self.assert_never('out/report.txt')
        self.assertEqual(self.read('out/report.txt'), OLD_TEXT)  # il file dell'utente resta
        self.assertIn('out/report.txt', self.origin_files())
        svc = self.configure(svc, ignore=[])  # si torna indietro: di nuovo nel backup
        svc.tick()
        self.assertIn('out/report.txt', self.paths_in(self.bundles()[-1]))

    def test_gitignore_in_a_subfolder(self):
        self.write('out/report.txt', OLD_TEXT)
        svc = self.service()
        svc.tick()
        self.write('out/.gitignore', 'report.txt\n')
        svc.tick()
        self.assert_never('out/report.txt')

    @staticmethod
    def failure(name):
        """Il motore si ferma prima del backup, oppure il backup fallisce preparando la storia o copiandola."""
        error = OSError('disk full')
        if name == 'stopped':
            return patch.object(storage_mod.Storage, '_backup', return_value=False)
        if name == 'copying':
            return patch.object(storage_mod, '_copy_exclusive', side_effect=error)
        return patch.object(storage_mod.Storage, '_older_contain', side_effect=error)

    def change_with_a_failure(self, svc, failure, restart, **settings):
        """Cambiano le impostazioni, il primo backup non riesce e non arrivano nuove versioni."""
        self.clock.advance(60)
        svc = self.configure(svc, **settings)
        before = self.bundles()
        with self.failure(failure) as attempt:
            svc.tick()
        attempt.assert_called()  # il backup è stato davvero tentato
        self.assertEqual(self.bundles(), before)
        if restart:
            svc = self.restart(svc)
        self.clock.advance(2 * storage_mod.DEFAULT_SCAN_SECONDS)
        svc.tick()
        return svc

    def check_exclusion_after(self, failure, restart):
        self.write('out/report.txt', OLD_TEXT)
        svc = self.service()
        svc.tick()
        self.assertIn('out/report.txt', self.paths_in(self.bundles()[-1]))
        svc = self.change_with_a_failure(svc, failure, restart, ignore=['out/'])
        self.assert_never('out/report.txt')
        names = self.bundles()
        self.clock.advance(2 * storage_mod.DEFAULT_SCAN_SECONDS)
        svc.tick()
        self.assertEqual(self.bundles(), names)  # riuscito: non si rifà ancora
        # Il verso opposto: il file non è più escluso e torna nel backup.
        self.change_with_a_failure(svc, failure, restart, ignore=[])
        self.assertIn('out/report.txt', self.paths_in(self.bundles()[-1]))

    def test_exclusion_is_applied_after_a_backup_that_could_not_be_prepared(self):
        self.check_exclusion_after('preparing', restart=False)

    def test_exclusion_is_applied_after_a_failed_copy_and_a_restart(self):
        self.check_exclusion_after('copying', restart=True)

    def test_exclusion_is_applied_after_a_stop_before_the_backup(self):
        self.check_exclusion_after('stopped', restart=True)

    def test_longer_period_is_applied_after_a_failed_backup(self):
        self.write('old.txt', OLD_TEXT)
        svc = self.service()
        self.save_version(svc, {'old.txt': None})
        self.clock.advance(31 * DAY)
        svc.tick()
        self.assert_never('old.txt')
        self.change_with_a_failure(svc, 'copying', True, backup_days=60)
        self.assertIn('old.txt', self.paths_in(self.bundles()[-1]))


class NamesThatDifferOnlyInCase(DriveBackup):
    """Su Windows e macOS `git init` scrive `core.ignorecase=true`: la copia della storia non deve per questo
    confondere due nomi che differiscono solo per le maiuscole. Qui l'impostazione è forzata su ogni sistema."""

    def setUp(self):
        super().setUp()
        self.forced = 0
        real = Git.run

        def run(g, cwd, *args, **kw):
            out = real(g, cwd, *args, **kw)
            if args[0] == 'init' and args[-1].endswith('backup.git'):
                real(g, cwd, '--git-dir', args[-1], 'config', 'core.ignorecase', 'true')
                self.forced += 1
            return out
        p = patch.object(Git, 'run', run)
        p.start()
        self.addCleanup(p.stop)

    def versions_after(self, *later):
        """Nomi dei file, dalla versione più vecchia, nell'ultimo backup rifatto senza `out/`."""
        self.write('out/report.txt', OLD_TEXT)
        self.write('readme.md', 'about\n')
        svc = self.service()
        self.save_version(svc, {'readme.md': None, 'README.md': 'about\n'})
        for changes in later:
            self.save_version(svc, changes)
        svc = self.configure(svc, ignore=['out/'])
        svc.tick()
        self.assertEqual(self.events('storage_backup_failed'), [])
        self.assertTrue(self.forced)
        clone = self.restore(self.bundles()[-1])
        self.assertNotIn('out/report.txt', self.paths_in(self.bundles()[-1]))
        out = [git(clone, 'ls-tree', '-r', '--name-only', c).splitlines()
               for c in git(clone, 'rev-list', '--reverse', 'HEAD').splitlines()]
        return [[p for p in names if p.lower() == 'readme.md'] for names in out]

    def assert_renamed_once(self, versions, after):
        self.assertIn(['readme.md'], versions)
        first = versions.index(['README.md'])
        self.assertNotIn(['README.md'], versions[:first])
        self.assertEqual(versions[first:], [['README.md']] * after)

    def test_renamed_file_stays_in_the_backup(self):
        self.assert_renamed_once(self.versions_after(), 1)

    def test_renamed_file_is_in_the_versions_in_between_too(self):
        # Modificato dopo: l'ultima versione è giusta comunque, contano quelle intermedie.
        self.assert_renamed_once(self.versions_after({'base.txt': 'second\n'}, {'README.md': 'more\n'}), 3)


class ExcludedFromTask(DriveBackup):
    extra = {'ignore': ['*.log']}

    def plan(self):
        return v05.StorageEnv.plan(self)

    def test_excluded_file_committed_by_a_task_never_enters(self):
        self.set_scenario({'code': [{'write': {'src/a.txt': 'A', 'src/run.log': OLD_TEXT}, 'status': 'DONE'}],
                           'review': [{'verdict': 'APPROVED'}]})
        svc = self.service()
        self.until_done(svc)
        self.clock.advance(60)
        svc.tick()
        self.assertIn('src/run.log', self.origin_files())
        names = self.bundles()
        self.assertEqual(len(names), 2)  # il primo non lo conteneva: resta
        for name in names:
            self.assertNotIn(OLD_TEXT, self.texts_in(name))
        self.assertIn('src/a.txt', self.paths_in(names[-1]))


class Pieces(unittest.TestCase):
    def test_stream_filter_never_reads_messages_as_files(self):
        message = b'M 100644 aa old.txt\nD old.txt\n'
        text = (b'commit refs/heads/main\nmark :1\noriginal-oid c1\ndata ' + str(len(message)).encode() + b'\n'
                + message + b'M 100644 aa old.txt\nM 100644 bb "a \\"b\\"\\303\\250.txt"\nD x y.txt\n')
        seen, out = [], io.BytesIO()

        def dropped(commit, path):
            seen.append((commit, path))
            return path == 'old.txt'
        storage_mod._filter_stream(io.BytesIO(text), out, dropped)
        self.assertEqual(seen, [('c1', 'old.txt'), ('c1', 'a "b"è.txt'), ('c1', 'x y.txt')])
        self.assertEqual(out.getvalue(), text.replace(b'original-oid c1\n', b'')
                         .replace(message + b'M 100644 aa old.txt\n', message))


class Settings(DriveBackup):
    def test_values_are_checked(self):
        for key, bad in (('backup_days', -1), ('backup_days', '30'), ('backup_days', True), ('backup', 'no'),
                         ('backup', 0)):
            cfg = self.project()
            cfg['storage'][key] = bad
            write_json(self.instance / 'project.json', cfg)
            with self.assertRaisesRegex(ConfigError, f'storage.{key}: use'):
                load_config(self.instance)
        cfg = self.project()
        cfg['storage'].update(backup_days=7, backup=False)
        write_json(self.instance / 'project.json', cfg)
        load_config(self.instance)


if __name__ == '__main__':
    unittest.main()
