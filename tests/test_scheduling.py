"""Mandato §28.1: scheduling, dipendenze, priorità, conflitti, domande."""
from helpers import Env, git, unittest
from orchestrator.core.plan import validate_plan
from orchestrator.core.questions import Questions


STOP_TEXT = 'Serve una decisione.\nQUESTION: quale indice usare?\nCATEGORY: functional\nOPTIONS: A | B\nRECOMMENDATION: A\nSTATUS: STOP'


class Scheduling(Env):
    branches = ('dev', 'other')

    def plan(self):
        return {'schema_version': 1, 'priorities': ['P0', 'P1', 'P2', 'P3'],
                'tasks': [self.task('T1', ['src/*'], prio='P1', stream='tutor'),
                          self.task('T2', ['lib/*'], prio='P2', branch='other', stream='studio')]}

    def test_01_02_03_blocked_task_does_not_stop_independent_work_on_other_branch(self):
        self.set_scenario({'code': [{'write': {'src/a.txt': 'part'}, 'text': STOP_TEXT},
                                    {'write': {'lib/b.txt': 'B'}, 'status': 'DONE'}],
                           'review': [{'verdict': 'APPROVED'}]})
        svc = self.service()
        self.run_ticks(svc, 10)
        t1, t2 = self.tstate(svc, 'T1'), self.tstate(svc, 'T2')
        self.assertEqual(t1['status'], 'BLOCKED_HUMAN')
        self.assertEqual(t2['status'], 'DONE')
        self.assertEqual(self.remote_sha('other'), t2['integrated_sha'])
        self.assertEqual(self.remote_sha('dev'), self.base)
        q = svc.questions.items('open')
        self.assertEqual(len(q), 1)
        self.assertEqual(q[0]['recipient'], 'product_owner')
        self.assertEqual(q[0]['alternatives'], ['A', 'B'])
        self.assertEqual((svc.pipeline.repo_dir('T1') / 'src/a.txt').read_text(), 'part')  # lavoro parziale conservato
        self.assertEqual(svc.svc['status'], 'WAITING_HUMAN')

    def test_04_priorities_order(self):
        self.set_scenario({'code': [{'write': {'lib/b.txt': 'B'}, 'status': 'DONE'}, {'write': {'src/a.txt': 'A'}, 'status': 'DONE'}],
                           'review': [{'verdict': 'APPROVED'}]})
        plan = self.plan()
        plan['tasks'][0]['priority'] = 'P3'
        from orchestrator.core.util import write_json
        write_json(self.instance / 'plan.json', plan)
        svc = self.service()
        self.run_ticks(svc, 12)
        first = self.prompts('code')[0]
        self.assertIn('Task T2', first)
        self.assertEqual(self.tstate(svc, 'T1')['status'], 'DONE')

    def test_08_resume_after_answer_without_restart(self):
        self.set_scenario({'code': [{'write': {'src/a.txt': 'part'}, 'text': STOP_TEXT},
                                    {'write': {'lib/b.txt': 'B'}, 'status': 'DONE'},
                                    {'write': {'src/a.txt': 'full'}, 'status': 'DONE'}],
                           'review': [{'verdict': 'APPROVED'}]})
        svc = self.service()
        self.run_ticks(svc, 10)
        qid = svc.questions.items('open')[0]['id']
        r = self.control(svc, 'answer', who='guest', question=qid, text='usa A')
        self.assertFalse(r['ok'])  # non destinatario
        r = self.control(svc, 'answer', who='po', question=qid, text='usa A, già deciso nel documento X')
        self.assertTrue(r['ok'], r)
        self.run_ticks(svc, 10)
        t1 = self.tstate(svc, 'T1')
        self.assertEqual(t1['status'], 'DONE')
        last_prompt = self.prompts('code')[2]
        self.assertIn('usa A, già deciso', last_prompt)
        self.assertIn('RIPRESA', last_prompt)

    def test_09_no_duplicate_questions(self):
        q = Questions(self.instance, self.clock, 'demo')
        a, new1 = q.ask(task='T1', recipient='x', problem='Stesso problema su abc1234567890ab')
        b, new2 = q.ask(task='T1', recipient='x', problem='Stesso   problema su def1234567890cd')
        self.assertTrue(new1)
        self.assertFalse(new2)
        self.assertEqual(a['id'], b['id'])
        self.assertIn(a['id'], (self.instance / 'QUESTIONS.md').read_text())


class Dependencies(Env):
    def plan(self):
        return {'schema_version': 1, 'priorities': ['P1', 'P2'],
                'tasks': [self.task('T1', ['src/*']), self.task('T2', ['lib/*'], deps=['T1'], prio='P1')]}

    def test_05_dependency_code_in_base(self):
        self.set_scenario({'code': [{'write': {'src/a.txt': 'A'}, 'status': 'DONE'}, {'write': {'lib/b.txt': 'B'}, 'status': 'DONE'}],
                           'review': [{'verdict': 'APPROVED'}]})
        svc = self.service()
        svc.tick()
        states, disp = svc.display()
        self.assertEqual(disp['T2'][0], 'PENDING')
        self.run_ticks(svc, 12)
        t1, t2 = self.tstate(svc, 'T1'), self.tstate(svc, 'T2')
        self.assertEqual(t2['status'], 'DONE')
        self.assertEqual(t2['base'], t1['integrated_sha'])

    def test_06_cycles_and_unknown_dependencies(self):
        plan = self.plan()
        plan['tasks'][0]['depends_on'] = ['T2']
        errors, _ = validate_plan(plan)
        self.assertTrue(any('circular dependencies' in e for e in errors))
        plan['tasks'][0]['depends_on'] = ['T9']
        errors, _ = validate_plan(plan)
        self.assertTrue(any('does not exist' in e for e in errors))


class Conflicts(Env):
    def plan(self):
        return {'schema_version': 1, 'priorities': ['P1'],
                'tasks': [self.task('T1', ['src/*']), self.task('T2', ['src/lib/*'])]}

    def test_07_overlapping_scopes_never_active_together(self):
        self.set_scenario({'code': [{'write': {'src/a.txt': 'part'}, 'text': STOP_TEXT}], 'review': [{'verdict': 'APPROVED'}]})
        svc = self.service()
        _, warnings = validate_plan(self.plan(), svc.config)
        self.assertTrue(any('the same files are allowed to both' in w for w in warnings))
        self.run_ticks(svc, 6)
        self.assertEqual(self.tstate(svc, 'T1')['status'], 'BLOCKED_HUMAN')
        self.assertIsNone(self.tstate(svc, 'T2'))  # mai avviato mentre T1 possiede il perimetro
        self.assertEqual(len(self.prompts('code')), 1)


if __name__ == '__main__':
    unittest.main()
