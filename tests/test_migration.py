"""Mandato §29: migrazione non distruttiva dalla v2."""
import hashlib
import shutil

from helpers import Env, Service, git, read_json, unittest, write_json
from orchestrator.migrate_v2 import migrate


def tree_hash(root):
    h = hashlib.sha256()
    for p in sorted(root.rglob('*')):
        if p.is_file():
            h.update(str(p.relative_to(root)).encode())
            h.update(p.read_bytes())
    return h.hexdigest()


class Migration(Env):
    def plan(self):
        return {'schema_version': 1, 'priorities': ['P1'],
                'tasks': [self.task('T1', ['src/*']), self.task('T2', ['lib/*'], deps=['T1'])]}

    def make_v2(self):
        v2 = self.root / 'auto-v2'
        (v2 / 'orchestrator').mkdir(parents=True)
        # T1 integrato dalla v2 su dev
        w = self.root / 'w'
        git(self.root, 'clone', '-q', str(self.remote), str(w))
        git(w, 'switch', '-q', '-c', 'dev')
        (w / 'src').mkdir(exist_ok=True)
        (w / 'src' / 'a.txt').write_text('A')
        git(w, 'add', '.')
        git(w, 'commit', '-qm', 'T1')
        git(w, 'push', '-q', 'origin', 'dev')
        head = git(w, 'rev-parse', 'HEAD')
        write_json(v2 / 'orchestrator' / 'plan.json', {'version': 2, 'integration_branch': 'dev', 'review_branch': 'review/dev', 'tasks': [
            {'id': 'T1', 'lane': 1, 'deps': [], 'title': 'T1', 'paths': ['src/*'], 'work': 'x'},
            {'id': 'T2', 'lane': 1, 'deps': ['T1'], 'title': 'T2', 'paths': ['lib/*'], 'work': 'y'}]})
        write_json(v2 / 'state-v2.json', {'base': self.base, 'head': head, 'plan_sha256': 'x', 'workers': 1, 'model': 'configured'})
        write_json(v2 / 'tasks' / 'T1' / 'state.json', {'task': 'T1', 'phase': 'done', 'base': self.base, 'expected_head': head, 'candidate': head,
                                                         'last_review': head, 'verdict': 'APPROVED', 'task_status': 'DONE', 'validation': [{'exit': 0}], 'report': 'gate T1'})
        dev = v2 / 'tasks' / 'T2' / 'dev'
        git(self.root, 'clone', '-q', str(self.remote), str(dev))
        git(dev, 'switch', '-q', '-c', 'work/t2', head)
        (dev / 'lib').mkdir()
        (dev / 'lib' / 'b.txt').write_text('parziale v2')
        write_json(v2 / 'tasks' / 'T2' / 'state.json', {'task': 'T2', 'phase': 'blocked', 'blocked_from': 'develop', 'base': head, 'expected_head': head,
                                                         'error': 'Claude non può proseguire: log x', 'report': 'gate', 'validation': [], 'task_status': 'CANDIDATE'})
        return v2, head

    def test_migration_preserves_done_partial_work_and_v2(self):
        v2, head = self.make_v2()
        before = tree_hash(v2)
        self.assertEqual(migrate(self.instance, v2, None, False, False, None), 0)  # anteprima
        self.assertFalse((self.instance / 'state').exists())
        self.assertEqual(migrate(self.instance, v2, None, True, False, 'op'), 2)  # manca conferma
        (v2 / 'RUNNING.lock').write_text('1')
        self.assertEqual(migrate(self.instance, v2, None, True, True, 'op'), 2)  # v2 non ferma
        (v2 / 'RUNNING.lock').unlink()
        self.assertEqual(migrate(self.instance, v2, None, True, True, 'po'), 2)  # non autorizzato
        self.assertEqual(migrate(self.instance, v2, None, True, True, 'op'), 0)
        self.assertEqual(tree_hash(v2), before)  # la v2 non è stata modificata
        svc = Service(self.instance, clock=self.clock, inline=True, echo=False)
        svc.start()
        self.addCleanup(svc.release)
        t1, t2 = svc.store.task('T1'), svc.store.task('T2')
        self.assertEqual(t1['status'], 'DONE')
        self.assertEqual(t1['integrated_sha'], head)
        self.assertEqual(t2['status'], 'BLOCKED_HUMAN')
        self.assertEqual((svc.pipeline.repo_dir('T2') / 'lib' / 'b.txt').read_text(), 'parziale v2')
        q = svc.questions.items('open')[0]
        self.set_scenario({'code': [{'write': {'lib/c.txt': 'C'}, 'status': 'DONE'}], 'review': [{'verdict': 'APPROVED'}]})
        self.assertTrue(self.control(svc, 'answer', question=q['id'], text='riprendi')['ok'])
        self.run_ticks(svc, 10)
        t2 = svc.store.task('T2')
        self.assertEqual(t2['status'], 'DONE')
        self.assertEqual(git(svc.pipeline.repo_dir('T2'), 'show', 'HEAD:lib/b.txt'), 'parziale v2')
        self.assertEqual(len(self.prompts('code')), 1)  # T1 non ripetuto
        manifest = read_json(next((self.instance / 'migration').glob('*/MANIFEST.json')))
        self.assertEqual(manifest['tasks']['T2']['partial'], ['lib/b.txt'])
        self.assertEqual(migrate(self.instance, v2, None, True, True, 'op'), 2)  # non si migra due volte


if __name__ == '__main__':
    unittest.main()
