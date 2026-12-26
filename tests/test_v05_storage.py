"""V05: archiviazione local / gdrive / github con cartella di progetto senza git visibile.

Repository Git reali in cartelle temporanee, agenti simulati, orologio simulato, nessuna rete,
Google Drive simulato tramite rilevamento iniettato.
"""
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from helpers import ROOT, Env, git
from orchestrator.core import storage as storage_mod
from orchestrator.core.config import ConfigError, load_config
from orchestrator.core.eventlog import read_events
from orchestrator.core.gitops import Git
from orchestrator.core.service import Service, StartupRefused
from orchestrator.core.state import DONE
from orchestrator.core.util import read_json, write_json
from orchestrator.ui.activity import describe

ACCENTED = 'docs/Relazione finale àèìòù.txt'
SPACED = 'cartella con spazi/nota del lettore.txt'
DEEP = '/'.join(['livello molto profondo ' + str(i) * 20 for i in range(6)]) + '/file finale.txt'


class Crash(BaseException):
    """Simula lo spegnimento del computer: non è un errore che il motore gestisce."""


class StorageEnv(Env):
    branches = ('main',)
    mode = 'local'

    def setUp(self):
        super().setUp()
        self.pdir = self.project_folder()
        self.pdir.mkdir(parents=True)
        self.seed_folder()
        write_json(self.instance / 'project.json', self.project())

    def project_folder(self):
        return self.root / 'Progetto Libreria àè'

    def seed_folder(self):
        for rel, text in {'base.txt': 'base\n', 'src/keep.txt': 'keep\n', ACCENTED: 'relazione\n',
                          SPACED: 'nota\n', DEEP: 'profondo\n', '.env': 'SECRET=1\n',
                          'cert/server.pem': 'pem\n'}.items():
            self.write(rel, text)

    def write(self, rel, text):
        p = self.pdir / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding='utf-8')

    def read(self, rel):
        return (self.pdir / rel).read_text(encoding='utf-8')

    def storage_cfg(self):
        return {'mode': self.mode, 'project_dir': str(self.pdir), 'scan_seconds': 0}

    def project(self, **over):
        d = super().project(**over)
        if not hasattr(self, 'pdir'):
            return d
        d['repositories'] = {'app': {'base_branch': 'main', 'protected_branches': ['production'],
                                     'integration_branches': {'main': {}},
                                     'forbidden': {'parts': ['.git'], 'part_prefixes': ['.env'], 'suffixes': ['.key']}}}
        d['storage'] = self.storage_cfg()
        return d

    def task(self, tid, paths, deps=(), prio='P1', branch='main', stream='a', **kw):
        return super().task(tid, paths, deps, prio, branch, stream, **kw)

    def origin(self):
        return self.instance / 'storage' / 'app.git'

    def origin_git(self, *args):
        return subprocess.check_output(['git', '-c', 'core.quotepath=false', '--git-dir', str(self.origin()), *args]).decode('utf-8')

    def origin_files(self, ref='main'):
        return sorted(x for x in self.origin_git('ls-tree', '-r', '--name-only', '-z', ref).split('\0') if x)

    def origin_show(self, path, ref='main'):
        return self.origin_git('show', f'{ref}:{path}')

    def events(self, name):
        return [r for r in read_events(self.instance / 'logs') if r.get('event') == name]

    def storage_questions(self, svc, status='open'):
        return [q for q in svc.questions.items(status) if q.get('storage')]

    def state(self):
        return read_json(self.instance / 'state' / 'storage' / 'app.json')

    def until_done(self, svc, limit=20):
        """Si ferma al giro dell'integrazione: la copia nella cartella avviene al giro dopo."""
        start = self.origin_git('rev-parse', 'main').strip()
        for _ in range(limit):
            svc.tick()
            if (svc.store.integration('app', 'main') or {}).get('head') not in (None, start):
                return
        self.fail(f"T1 non completato: {self.tstate(svc, 'T1')}")

    def answer(self, svc, qid, text):
        return self.control(svc, 'answer', question=qid, text=text)

    def restart(self, svc, approve=None):
        svc.release()
        new = Service(self.instance, clock=self.clock, inline=True, echo=False)
        new.storage.detector = svc.storage.detector
        new.start(approve)
        self.addCleanup(new.release)
        return new


class LocalMode(StorageEnv):
    def test_initial_import_and_update_without_git_in_folder(self):
        svc = self.service()
        # Il motore crea da sé il repository nudo nell'istanza e importa i file esistenti.
        self.assertTrue((self.origin() / 'HEAD').exists())
        self.assertEqual(self.origin_files(), sorted(['base.txt', 'src/keep.txt', ACCENTED, SPACED, DEEP]))
        self.assertEqual(self.origin_show(ACCENTED), 'relazione\n')
        self.assertEqual(svc.config.repo('app')['url'], str(self.origin()))
        self.assertTrue(self.events('storage_imported'))
        self.until_done(svc)
        self.assertFalse((self.pdir / 'src' / 'a.txt').exists())
        svc.tick()
        self.assertEqual(self.read('src/a.txt'), 'A')
        self.assertEqual(self.read(ACCENTED), 'relazione\n')
        self.assertEqual(self.read(DEEP), 'profondo\n')
        self.assertEqual(self.read('.env'), 'SECRET=1\n')  # mai copiato, mai toccato
        self.assertEqual(self.read('cert/server.pem'), 'pem\n')
        self.assertFalse([p for p in self.pdir.rglob('*') if p.name == '.git'])
        self.assertFalse((self.pdir / storage_mod.UPDATE_DIR).exists())
        self.assertFalse((self.pdir / storage_mod.BACKUP_DIR).exists())  # niente bundle in modo local
        self.assertEqual(self.storage_questions(svc), [])
        self.assertTrue(self.events('storage_updated'))
        self.assertEqual(self.state()['exported']['commit'], self.tstate(svc, 'T1')['integrated_sha'])
        self.assertEqual(self.origin_git('rev-parse', 'main').strip(), self.tstate(svc, 'T1')['integrated_sha'])

    def test_empty_or_missing_folder_is_created(self):
        cfg = self.project()
        cfg['storage']['project_dir'] = str(self.root / 'nuovo progetto')
        write_json(self.instance / 'project.json', cfg)
        svc = self.service()
        self.assertTrue((self.root / 'nuovo progetto').is_dir())
        self.assertEqual(self.origin_files(), [])
        self.assertEqual(svc.storage.project_dir, self.root / 'nuovo progetto')

    def test_instance_folder_is_never_the_project_folder(self):
        for target in (self.instance, self.instance / 'sub'):
            cfg = self.project()
            cfg['storage']['project_dir'] = str(target)
            write_json(self.instance / 'project.json', cfg)
            svc = Service(self.instance, clock=self.clock, inline=True, echo=False)
            with self.assertRaisesRegex(StartupRefused, 'instance folder'):
                svc.start('op')
            self.assertFalse(self.origin().exists())

    def test_files_deleted_by_new_version_are_removed_only_if_unchanged(self):
        self.set_scenario({'code': [{'write': {'src/a.txt': 'A'}, 'delete': ['src/keep.txt'], 'status': 'DONE'}],
                           'review': [{'verdict': 'APPROVED'}]})
        svc = self.service()
        self.until_done(svc)
        svc.tick()
        self.assertFalse((self.pdir / 'src' / 'keep.txt').exists())
        self.assertEqual(self.read('src/a.txt'), 'A')

    def test_manual_change_opens_question_and_nothing_is_overwritten(self):
        svc = self.service()
        self.write('base.txt', 'my edit\n')
        self.write('my notes.txt', 'notes\n')
        self.until_done(svc)
        for _ in range(3):
            svc.tick()
        self.assertEqual(self.read('base.txt'), 'my edit\n')
        self.assertEqual(self.read('my notes.txt'), 'notes\n')
        self.assertFalse((self.pdir / 'src' / 'a.txt').exists())  # nessun aggiornamento finché non risponde
        [q] = self.storage_questions(svc)
        self.assertEqual(len(q['alternatives']), 3)
        self.assertIn('base.txt', q['problem'])
        self.assertIn('my notes.txt', q['problem'])
        [event] = self.events('storage_changes')
        level, phrase = describe(event)
        self.assertEqual(level, 'QUESTION')
        self.assertIn(f"ork answer {q['id']}", phrase)
        bad = self.answer(svc, q['id'], 'maybe later')
        self.assertFalse(bad['ok'])
        self.assertIn('1', bad['error'])
        self.assertEqual(self.storage_questions(svc), [q])

    def test_reverting_by_hand_withdraws_the_question(self):
        svc = self.service()
        self.write('base.txt', 'my edit\n')
        svc.tick()
        [q] = self.storage_questions(svc)
        self.write('base.txt', 'base\n')
        svc.tick()
        self.assertEqual(self.storage_questions(svc), [])
        self.assertEqual(svc.questions.get(q['id'])['status'], 'withdrawn')

    def test_choice_import_keeps_changes_as_new_version(self):
        svc = self.service()
        self.write('base.txt', 'my edit\n')
        self.write('my notes.txt', 'notes\n')
        (self.pdir / SPACED).unlink()
        self.until_done(svc)
        svc.tick()
        [q] = self.storage_questions(svc)
        self.assertTrue(self.answer(svc, q['id'], '1')['ok'])
        svc.tick()  # importazione
        svc.tick()  # copia della versione unita
        self.assertEqual(self.origin_show('base.txt'), 'my edit\n')
        self.assertEqual(self.origin_show('my notes.txt'), 'notes\n')
        self.assertEqual(self.origin_show('src/a.txt'), 'A')
        self.assertNotIn(SPACED, self.origin_files())
        self.assertEqual(self.read('base.txt'), 'my edit\n')
        self.assertEqual(self.read('src/a.txt'), 'A')
        self.assertEqual(self.storage_questions(svc), [])
        head = self.origin_git('rev-parse', 'main').strip()
        self.assertEqual(svc.store.integration('app', 'main')['head'], head)
        self.assertEqual(svc.pipeline.integration_head('app', 'main'), head)  # nessuna quarantena
        self.assertEqual(self.state()['exported']['commit'], head)
        self.assertTrue(self.events('storage_import'))
        svc.tick()
        self.assertEqual(self.storage_questions(svc), [])

    def test_choice_import_conflict_asks_again_without_overwriting(self):
        svc = self.service()
        self.write('src/a.txt', 'mine\n')
        self.until_done(svc)
        svc.tick()
        [q] = self.storage_questions(svc)
        self.answer(svc, q['id'], 'import')
        svc.tick()
        [q2] = self.storage_questions(svc)
        self.assertNotEqual(q2['id'], q['id'])
        self.assertIn('could not be combined', q2['problem'])
        self.assertEqual(self.read('src/a.txt'), 'mine\n')
        self.assertEqual(self.origin_show('src/a.txt'), 'A')
        self.assertEqual(svc.store.integration('app', 'main')['head'], self.origin_git('rev-parse', 'main').strip())

    def test_choice_discard_sets_changes_aside_and_restores(self):
        svc = self.service()
        self.write('base.txt', 'my edit\n')
        self.write('my notes.txt', 'notes\n')
        (self.pdir / SPACED).unlink()
        self.until_done(svc)
        svc.tick()
        [q] = self.storage_questions(svc)
        self.assertTrue(self.answer(svc, q['id'], 'discard')['ok'])
        svc.tick()
        self.assertEqual(self.read('base.txt'), 'base\n')
        self.assertEqual(self.read(SPACED), 'nota\n')
        self.assertFalse((self.pdir / 'my notes.txt').exists())
        [aside] = list((self.pdir / storage_mod.BACKUP_DIR / 'discarded').iterdir())
        self.assertEqual((aside / 'base.txt').read_text(encoding='utf-8'), 'my edit\n')
        self.assertEqual((aside / 'my notes.txt').read_text(encoding='utf-8'), 'notes\n')  # mai cancellato
        svc.tick()
        self.assertEqual(self.read('src/a.txt'), 'A')
        self.assertEqual(self.origin_show('base.txt'), 'base\n')
        self.assertEqual(self.storage_questions(svc), [])
        self.assertTrue(self.events('storage_discard'))

    def test_choice_pause_leaves_everything_and_asks_again_after_resume(self):
        svc = self.service()
        self.write('base.txt', 'my edit\n')
        svc.tick()
        [q] = self.storage_questions(svc)
        self.assertTrue(self.answer(svc, q['id'], '3')['ok'])
        self.assertTrue(svc.svc['paused'])
        svc.tick()  # applica l'esito del passo già concluso prima della pausa
        before = self.tstate(svc, 'T1')
        for _ in range(3):
            svc.tick()
        self.assertEqual(self.read('base.txt'), 'my edit\n')
        self.assertEqual(self.tstate(svc, 'T1'), before)  # nessun lavoro durante la pausa
        self.assertEqual(svc.svc['status'], 'PAUSED')
        self.assertEqual(self.storage_questions(svc), [])
        self.assertTrue(self.events('storage_pause'))
        self.assertTrue(self.control(svc, 'resume')['ok'])
        svc.tick()
        [q2] = self.storage_questions(svc)
        self.assertNotEqual(q2['id'], q['id'])
        self.assertEqual(self.read('base.txt'), 'my edit\n')

    def test_answer_survives_restart_before_it_is_carried_out(self):
        svc = self.service()
        self.write('base.txt', 'my edit\n')
        svc.tick()
        [q] = self.storage_questions(svc)
        self.answer(svc, q['id'], 'discard')
        svc = self.restart(svc)
        svc.tick()
        self.assertEqual(self.read('base.txt'), 'base\n')
        self.assertEqual(self.storage_questions(svc), [])

    def test_edit_during_update_is_never_overwritten(self):
        svc = self.service()
        self.set_scenario({'code': [{'write': {'src/a.txt': 'A', 'src/keep.txt': 'new keep\n'}, 'status': 'DONE'}],
                           'review': [{'verdict': 'APPROVED'}]})
        self.until_done(svc)
        original = storage_mod.Storage.changes

        def edit_after_check(storage, st, target=None):
            result = original(storage, st, target)
            if target is not None:
                self.write('src/keep.txt', 'edited during the update\n')
            return result
        with patch.object(storage_mod.Storage, 'changes', edit_after_check):
            svc.tick()
        self.assertEqual(self.read('src/keep.txt'), 'edited during the update\n')
        self.assertEqual(self.read('src/a.txt'), 'A')
        svc.tick()
        [q] = self.storage_questions(svc)
        self.assertIn('src/keep.txt', q['problem'])

    def test_crash_in_the_middle_of_an_update_is_recovered(self):
        self.set_scenario({'code': [{'write': {'src/a.txt': 'A', 'src/b c.txt': 'B', 'src/è.txt': 'E',
                                               'src/keep.txt': 'new keep\n'}, 'status': 'DONE'}],
                           'review': [{'verdict': 'APPROVED'}]})
        svc = self.service()
        self.until_done(svc)
        real = storage_mod._replace
        calls = []

        def power_cut(src, dst):
            calls.append(dst)
            if len(calls) == 2:
                raise Crash()
            return real(src, dst)
        with patch.object(storage_mod, '_replace', power_cut), self.assertRaises(Crash):
            svc.tick()
        st = self.state()
        self.assertEqual(st['journal']['op'], 'export')
        written = [p for p in ('src/a.txt', 'src/b c.txt', 'src/è.txt', 'src/keep.txt') if (self.pdir / p).exists()
                   and self.read(p) in ('A', 'B', 'E', 'new keep\n')]
        self.assertEqual(len(written), 1)  # metà aggiornamento
        svc = self.restart(svc)
        svc.tick()
        self.assertEqual(self.read('src/a.txt'), 'A')
        self.assertEqual(self.read('src/b c.txt'), 'B')
        self.assertEqual(self.read('src/è.txt'), 'E')
        self.assertEqual(self.read('src/keep.txt'), 'new keep\n')
        self.assertEqual(self.read(ACCENTED), 'relazione\n')
        self.assertIsNone(self.state()['journal'])
        self.assertEqual(self.storage_questions(svc), [])  # nessuna falsa modifica a mano
        self.assertFalse((self.pdir / storage_mod.UPDATE_DIR).exists())
        self.assertTrue(self.events('storage_recovered'))

    def test_crash_during_import_is_recovered(self):
        svc = self.service()
        self.write('base.txt', 'my edit\n')
        self.until_done(svc)
        svc.tick()
        [q] = self.storage_questions(svc)
        self.answer(svc, q['id'], 'import')
        before = self.origin_git('rev-parse', 'main').strip()
        with patch.object(Git, 'push', side_effect=Crash()), self.assertRaises(Crash):
            svc.tick()
        self.assertEqual(self.origin_git('rev-parse', 'main').strip(), before)
        self.assertEqual(self.state()['journal']['op'], 'import')
        svc = self.restart(svc)
        head = self.origin_git('rev-parse', 'main').strip()
        self.assertNotEqual(head, before)
        self.assertEqual(self.origin_show('base.txt'), 'my edit\n')
        self.assertEqual(svc.store.integration('app', 'main')['head'], head)
        svc.tick()
        self.assertEqual(svc.pipeline.integration_head('app', 'main'), head)
        self.assertEqual(self.read('src/a.txt'), 'A')
        self.assertEqual(self.read('base.txt'), 'my edit\n')
        self.assertEqual(self.storage_questions(svc), [])

    def test_crash_during_first_import_loses_nothing(self):
        svc = Service(self.instance, clock=self.clock, inline=True, echo=False)
        real = storage_mod._replace

        def power_cut(src, dst):
            if dst == str(self.origin()):
                raise Crash()
            return real(src, dst)
        with patch.object(storage_mod, '_replace', power_cut), self.assertRaises(Crash):
            svc.start('op')
        svc.release()
        self.assertFalse(self.origin().exists())
        self.assertEqual(self.read('base.txt'), 'base\n')
        svc = self.restart(svc, 'op')
        self.assertEqual(self.origin_files(), sorted(['base.txt', 'src/keep.txt', ACCENTED, SPACED, DEEP]))
        self.assertFalse((self.instance / 'storage' / 'tmp').exists())
        self.until_done(svc)
        svc.tick()
        self.assertEqual(self.read('src/a.txt'), 'A')


class GoogleDriveMode(StorageEnv):
    mode = 'gdrive'

    def project_folder(self):
        self.drive = self.root / 'G' / 'My Drive'
        return self.drive / 'Progetto Libreria àè'

    def storage_cfg(self):
        return {'mode': 'gdrive', 'project_dir': str(self.pdir), 'scan_seconds': 0, 'backup_keep': 5}

    def service(self, approve=True, drive=True):
        svc = Service(self.instance, clock=self.clock, inline=True, echo=False)
        svc.storage.detector = (lambda: [str(self.drive)]) if drive else (lambda: [])
        svc.start('op' if approve else None)
        self.addCleanup(svc.release)
        return svc

    def bundles(self):
        d = self.pdir / storage_mod.BACKUP_DIR
        return sorted(p.name for p in d.glob('history-*.bundle')) if d.exists() else []

    def test_bundle_backup_after_each_update_with_rotation(self):
        svc = self.service()
        self.assertEqual(len(self.bundles()), 1)
        self.until_done(svc)
        self.clock.advance(60)
        svc.tick()
        self.assertEqual(self.read('src/a.txt'), 'A')
        names = self.bundles()
        self.assertEqual(len(names), 2)
        latest = self.pdir / storage_mod.BACKUP_DIR / names[-1]
        clone = self.root / 'restored'
        git(self.root, 'clone', '-q', '-b', 'main', str(latest), str(clone))
        git(clone, 'bundle', 'verify', str(latest))
        self.assertEqual((clone / 'src' / 'a.txt').read_text(encoding='utf-8'), 'A')
        self.assertFalse([p for p in self.pdir.rglob('*') if p.name == '.git'])
        for _ in range(6):
            self.clock.advance(60)
            svc.storage._backup()
        kept = self.bundles()
        self.assertEqual(len(kept), 5)
        self.assertEqual(kept[-1] > names[-1], True)
        self.assertNotIn(names[0], kept)
        self.assertFalse(list((self.pdir / storage_mod.BACKUP_DIR).glob('*.tmp')))

    def test_default_folder_inside_detected_drive(self):
        cfg = self.project()
        del cfg['storage']['project_dir']
        write_json(self.instance / 'project.json', cfg)
        svc = self.service()
        self.assertEqual(svc.storage.project_dir, self.drive / 'Demo generica')
        self.assertTrue((self.drive / 'Demo generica').is_dir())

    def test_missing_drive_refuses_start_with_clear_message(self):
        cfg = self.project()
        del cfg['storage']['project_dir']
        write_json(self.instance / 'project.json', cfg)
        with self.assertRaisesRegex(StartupRefused, 'Google Drive'):
            self.service(drive=False)
        self.assertFalse(self.origin().exists())

    def test_folder_outside_drive_is_reported(self):
        self.service(drive=False)
        self.assertTrue(self.events('storage_no_drive'))


class Detection(unittest.TestCase):
    def test_windows_drive_letters_and_profile(self):
        # V22 (X15): impersonal placeholder for the profile folder, no user name.
        dirs = {'G:\\My Drive', 'H:\\Il mio Drive', 'C:\\Profile\\Google Drive\\My Drive'}
        found = storage_mod.detect_google_drive(system='Windows', env={'USERPROFILE': 'C:\\Profile'},
                                                drive_letters='CGH', is_dir=dirs.__contains__)
        self.assertEqual(found, ['G:\\My Drive', 'H:\\Il mio Drive', 'C:\\Profile\\Google Drive\\My Drive'])

    def test_macos_cloud_storage(self):
        # V22 (X15): a temporary base instead of a user folder, a placeholder instead of an account address.
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = os.path.join(tmp.name, 'home')
        cloud = os.path.join(home, 'Library', 'CloudStorage')
        drive = os.path.join(cloud, 'GoogleDrive-account', 'My Drive')
        dirs = {cloud, drive}
        found = storage_mod.detect_google_drive(system='Darwin', home=home, is_dir=dirs.__contains__,
                                                listdir=lambda p: ['OneDrive', 'GoogleDrive-account'])
        self.assertEqual(found, [drive])

    def test_linux_has_no_official_client(self):
        self.assertEqual(storage_mod.detect_google_drive(system='Linux', is_dir=lambda p: True), [])
        self.assertIn('Linux', storage_mod.drive_note('Linux'))
        self.assertIn('local', storage_mod.drive_note('Linux'))

    def test_choices_and_exclusions(self):
        self.assertEqual(storage_mod.parse_choice('1'), 'import')
        self.assertEqual(storage_mod.parse_choice(' Discard please'), 'discard')
        self.assertEqual(storage_mod.parse_choice('3.'), 'pause')
        self.assertIsNone(storage_mod.parse_choice('yes'))
        for rel in ('.git/config', 'a/.GIT/x', '.env', 'conf/.env.local', 'k/server.KEY', 'c.pem',
                    '.orchestrator-backup/x', '.orchestrator-update/y'):
            self.assertTrue(storage_mod.is_excluded(rel), rel)
        for rel in ('src/env.py', 'docs/àè.txt', 'a b/c.txt'):
            self.assertFalse(storage_mod.is_excluded(rel), rel)
        self.assertEqual(storage_mod.folder_name('Library: notes/2026?', 'x'), 'Library_ notes_2026_')


class GithubAndCompat(Env):
    def test_without_storage_behaviour_is_unchanged(self):
        cfg = load_config(self.instance)
        self.assertNotIn('storage', cfg.data)
        self.assertEqual(cfg.repo('app')['url'], str(self.remote))
        svc = self.service()
        self.assertFalse(svc.storage.enabled)
        self.run_ticks(svc, 15)
        self.assertEqual(self.tstate(svc, 'T1')['status'], DONE)
        self.assertFalse((self.instance / 'storage').exists())
        self.assertFalse((self.instance / 'state' / 'storage').exists())
        self.assertFalse([r for r in read_events(self.instance / 'logs') if str(r.get('event', '')).startswith('storage_')])

    def test_github_mode_with_project_folder(self):
        pdir = self.root / 'Cartella progetto'
        write_json(self.instance / 'project.json',
                   self.project(storage={'mode': 'github', 'project_dir': str(pdir), 'scan_seconds': 0}))
        svc = self.service()
        self.assertEqual(svc.config.repo('app')['url'], str(self.remote))
        self.run_ticks(svc, 16)
        self.assertEqual(self.tstate(svc, 'T1')['status'], DONE)
        self.assertEqual((pdir / 'src' / 'a.txt').read_text(encoding='utf-8'), 'A')
        self.assertEqual((pdir / 'base.txt').read_text(encoding='utf-8'), 'base\n')
        self.assertFalse((self.instance / 'storage').exists())  # nessun repository locale in modo github
        self.assertFalse((pdir / storage_mod.BACKUP_DIR).exists())
        self.assertFalse((pdir / '.git').exists())

    def test_github_mode_without_folder_is_plain_3x(self):
        write_json(self.instance / 'project.json', self.project(storage={'mode': 'github'}))
        svc = self.service()
        self.assertFalse(svc.storage.enabled)
        self.run_ticks(svc, 15)
        self.assertEqual(self.tstate(svc, 'T1')['status'], DONE)

    def test_config_validation(self):
        def check(storage, pattern, repos=None):
            cfg = self.project(storage=storage)
            if repos is not None:
                cfg['repositories'] = repos
            write_json(self.instance / 'project.json', cfg)
            if pattern is None:
                return load_config(self.instance)
            with self.assertRaisesRegex(ConfigError, pattern):
                load_config(self.instance)
        check({'mode': 'ftp', 'project_dir': 'x'}, 'storage.mode')
        check({'mode': 'local'}, 'storage.project_dir')
        check({'mode': 'local', 'project_dir': 'x'}, 'url')  # url GitHub con modo local
        check({'mode': 'local', 'project_dir': 'x', 'backup_keep': 0}, 'backup_keep')
        check({'mode': 'local', 'project_dir': 'x', 'branch': 'nope'}, 'storage.branch',
              {'app': {'integration_branches': {'main': {}}}})
        check({'mode': 'local', 'project_dir': 'x', 'repository': 'other'}, 'storage.repository', {'app': {}})
        cfg = self.project(storage={'mode': 'local', 'project_dir': 'cartella progetto'})
        del cfg['repositories']
        write_json(self.instance / 'project.json', cfg)
        loaded = load_config(self.instance)
        repo = loaded.repo('app')
        self.assertEqual(repo['url'], str(self.instance.resolve() / 'storage' / 'app.git'))
        self.assertEqual(list(repo['integration_branches']), ['main'])
        self.assertNotIn('url', loaded.raw.get('repositories', {}).get('app', {}))

    def test_schema_documents_storage(self):
        schema = json.loads((ROOT / 'schemas' / 'project.schema.json').read_text(encoding='utf-8'))
        st = schema['properties']['storage']
        self.assertEqual(st['properties']['mode']['enum'], ['github', 'gdrive', 'local'])
        self.assertIn('project_dir', st['properties'])
        self.assertNotIn('url', schema['properties']['repositories']['additionalProperties'].get('required', []))
        self.assertEqual(schema['else'], {'required': ['repositories']})
        self.assertEqual(schema['if']['properties']['storage']['properties']['mode']['enum'], ['gdrive', 'local'])

    def test_activity_catalog_has_storage_events(self):
        level, phrase = describe({'event': 'storage_changes', 'data': {'question': 'Q-004'}})
        self.assertEqual(level, 'QUESTION')
        self.assertIn('ork answer Q-004', phrase)
        self.assertEqual(describe({'event': 'storage_updated'})[0], 'OK')


if __name__ == '__main__':
    unittest.main()
