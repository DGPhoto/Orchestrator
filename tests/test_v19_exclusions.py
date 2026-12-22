"""V19 (V4RC1.2 X05): nomi riservati `.orchestrator-*`, `.gitignore` delle sottocartelle (della cartella e
della storia) valutati rispetto alla loro posizione, predefiniti in una risorsa del pacchetto.

Git reale in cartelle temporanee, agenti e orologio simulati, nessuna rete.
"""
import unittest
from pathlib import Path

from helpers import ROOT
from test_v05_storage import StorageEnv
from orchestrator.core import storage as storage_mod


class ReservedNames(StorageEnv):
    def test_any_orchestrator_name_at_the_top_is_left_alone(self):
        self.write('.orchestrator-custom', 'state\n')
        self.write('.orchestrator-notes/a.txt', 'a\n')
        svc = self.service()
        self.assertNotIn('.orchestrator-custom', self.origin_files())
        self.assertNotIn('.orchestrator-notes/a.txt', self.origin_files())
        self.write('.orchestrator-custom', 'changed\n')
        self.write('.orchestrator-later', 'new\n')
        self.write('my notes.txt', 'notes\n')
        svc.tick()
        [q] = self.storage_questions(svc)
        self.assertNotIn('.orchestrator', q['problem'])
        self.assertTrue(self.answer(svc, q['id'], '1')['ok'])
        svc.tick()
        files = self.origin_files()
        self.assertIn('my notes.txt', files)
        self.assertFalse([f for f in files if f.startswith('.orchestrator')])
        self.assertEqual(self.read('.orchestrator-custom'), 'changed\n')

    def test_reserved_only_at_the_top(self):
        ex = storage_mod.Exclusions()
        for rel in ('.orchestrator-x', '.orchestrator-backup/a', '.Orchestrator-Update-1/new/a'):
            self.assertTrue(ex.excluded(rel), rel)
        for rel in ('docs/.orchestrator-x', 'orchestrator-x', '.orchestratorx'):
            self.assertFalse(ex.excluded(rel), rel)


class NestedGitignore(StorageEnv):
    def plan(self):
        return {'schema_version': 1, 'priorities': ['P0', 'P1', 'P2', 'P3'],
                'tasks': [self.task('T1', ['src/*', 'gen/*'])]}

    def test_folder_gitignore_in_a_subfolder_applies_to_that_subfolder(self):
        svc = self.service()
        self.write('sub/.gitignore', '*.dat\n/only-here.txt\nbuild/\n!keep.dat\n')
        for rel in ('sub/x.dat', 'sub/deep/y.dat', 'sub/only-here.txt', 'sub/build/out.bin', 'sub/keep.dat',
                    'sub/deep/only-here.txt', 'other/z.dat', 'other/only-here.txt'):
            self.write(rel, rel + '\n')
        svc.tick()
        [q] = self.storage_questions(svc)
        shown = svc.storage.load()['changes']['paths']
        self.assertEqual(sorted(shown), ['other/only-here.txt', 'other/z.dat', 'sub/.gitignore',
                                         'sub/deep/only-here.txt', 'sub/keep.dat'])
        self.assertTrue(self.answer(svc, q['id'], '1')['ok'])
        svc.tick()
        files = self.origin_files()
        for rel in ('sub/x.dat', 'sub/deep/y.dat', 'sub/only-here.txt', 'sub/build/out.bin'):
            self.assertNotIn(rel, files)
            self.assertEqual(self.read(rel), rel + '\n')
        for rel in ('sub/.gitignore', 'sub/keep.dat', 'sub/deep/only-here.txt', 'other/z.dat'):
            self.assertIn(rel, files)

    def test_history_gitignore_in_a_subfolder_applies_before_the_folder_is_updated(self):
        self.set_scenario({'code': [{'write': {'src/a.txt': 'A', 'gen/.gitignore': '*.out\n'}, 'status': 'DONE'}],
                           'review': [{'verdict': 'APPROVED'}]})
        svc = self.service()
        self.until_done(svc)
        head = svc.store.integration('app', 'main')['head']
        self.assertTrue(svc.storage.exclusions(head).excluded('gen/report.out'))
        self.assertFalse(svc.storage.exclusions(head).excluded('report.out'))
        self.write('gen/report.out', 'mine\n')
        svc.tick()
        svc.tick()
        self.assertEqual(self.read('src/a.txt'), 'A')
        self.assertEqual(self.read('gen/.gitignore'), '*.out\n')
        self.assertEqual(self.read('gen/report.out'), 'mine\n')
        self.assertEqual(self.storage_questions(svc), [])

    def test_rules_are_relative_to_their_folder(self):
        ex = storage_mod.Exclusions(['*.log'], sources=[('', ['*.tmp', 'top/']), ('a', ['*.bin', '/x.txt', '!*.tmp']),
                                                        ('a/b/', ['!keep.bin'])])
        yes = ['n.tmp', 'c/n.tmp', 'a/z.bin', 'a/c/z.bin', 'a/x.txt', 'top/f', 'a/top/f', 'q.log', 'a/q.log']
        no = ['z.bin', 'b/z.bin', 'x.txt', 'a/c/x.txt', 'a/n.tmp', 'a/c/n.tmp', 'a/b/keep.bin', 'ab/z.bin']
        for rel in yes:
            self.assertTrue(ex.excluded(rel), rel)
        for rel in no:
            self.assertFalse(ex.excluded(rel), rel)


class PackageResource(unittest.TestCase):
    def test_defaults_are_read_from_a_package_file(self):
        res = Path(storage_mod.__file__).with_name('storage_ignore.txt')
        self.assertTrue(res.is_file())
        self.assertEqual(storage_mod.DEFAULT_IGNORE, res.read_text(encoding='utf-8'))
        source = Path(storage_mod.__file__).read_text(encoding='utf-8')
        for line in res.read_text(encoding='utf-8').splitlines():
            if line and not line.startswith('#'):
                self.assertTrue(storage_mod.is_excluded(line.rstrip('/') + ('/x' if line.endswith('/') else '')
                                                        if '*' not in line else line.replace('*', 'q')), line)
        for pattern in ('.Spotlight-V100/', 'ehthumbs.db', '.tmp.driveupload/', '$RECYCLE.BIN/'):
            self.assertNotIn(pattern, source)  # non più incorporati nel modulo

    def test_missing_resource_stops_with_a_clear_message(self):
        with self.assertRaisesRegex(ImportError, 'Install it again'):
            storage_mod._load_default_ignore(Path(storage_mod.__file__).with_name('missing.txt'))

    def test_installation_copies_the_resource(self):
        import install
        self.assertIn('orchestrator', install.ENGINE_ITEMS)
        self.assertFalse(install.IGNORE(str(ROOT / 'orchestrator' / 'core'), ['storage_ignore.txt']))


if __name__ == '__main__':
    unittest.main()
