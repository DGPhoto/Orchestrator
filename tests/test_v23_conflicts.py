"""V23: a merge conflict goes back to the coder. Nobody has to use git.

Real temporary repositories and fake agents. T1 is approved while T2, merged first, changes the same line."""
import unittest
from unittest.mock import patch

from helpers import Env, git, write_json
from orchestrator.core.eventlog import read_events
from orchestrator.core.gitops import Git, StopRequested, conflict_marks
from orchestrator.core.questions import compose
from orchestrator.ui.activity import describe

SHARED = 'src/keep.txt'
ONE = {'write': {SHARED: 'one\n'}, 'status': 'DONE'}
TWO = {'write': {SHARED: 'two\n', 'lib/new.txt': 'lib\n'}, 'status': 'DONE'}
BOTH = {'write': {SHARED: 'one\ntwo\n'}, 'status': 'DONE', 'text': 'Unite le due modifiche.'}
IDLE = {'status': 'DONE'}
STOP = {'text': 'Rapporto\nQUESTION: Which text wins?\nSTATUS: STOP'}


class Conflict(Env):
    push = True

    def project(self, **over):
        data = super().project(**over)
        data['repositories']['app']['push'] = self.push
        return data

    def plan(self):
        return {'schema_version': 1, 'priorities': ['P0', 'P1'],
                'tasks': [self.task('T1', ['src/*'], prio='P0'),
                          self.task('T2', ['src/*', 'lib/*'], description='Second mandate: write two')]}

    def ready(self, *then, first=ONE, second=TWO, review=None):
        """Service with T1 approved on an old base and T2 merged."""
        self.set_scenario({'code': [first, second, *then], 'review': review or [{'verdict': 'APPROVED'}]})
        svc = self.service()
        self.until(svc, lambda: (self.tstate(svc, 'T1') or {}).get('step') == 'integrate')
        self.assertTrue(self.control(svc, 'task-suspend', task='T1', reason='x')['ok'])
        self.until(svc, lambda: (self.tstate(svc, 'T2') or {}).get('status') == 'DONE')
        self.approved = self.tstate(svc, 'T1')['candidate']
        self.assertTrue(self.control(svc, 'task-reactivate', task='T1', reason='x')['ok'])
        return svc

    def step(self, svc):
        """One step, completely finished."""
        svc.dispatch()
        svc.reap()

    def until(self, svc, condition, limit=25):
        for _ in range(limit):
            if condition():
                return
            self.step(svc)
        self.fail(f'not reached: {self.tstate(svc, "T1")}')

    def finish(self, svc, tid='T1'):
        self.until(svc, lambda: self.tstate(svc, tid)['status'] == 'DONE')

    def blocked(self, svc):
        self.until(svc, lambda: self.tstate(svc, 'T1')['status'].startswith('BLOCKED'))
        [q] = svc.questions.items('open')
        return q

    def restarted(self, svc):
        svc.release()
        return self.service(approve=False)

    def repo(self, svc):
        return svc.pipeline.repo_dir('T1')

    def dev(self, svc, path):
        clone = svc.pipeline.integration_dir('app', 'dev')
        return git(clone, 'show', f'dev:{path}')

    def events(self):
        return [r for r in read_events(self.instance / 'logs')]

    def lines(self, event):
        return [describe(r) for r in self.events() if r.get('event') == event]


class Resolved(Conflict):
    def test_coder_resolves_then_checks_and_new_review(self):
        svc = self.ready(BOTH)
        base = self.tstate(svc, 'T2')['integrated_sha']
        self.step(svc)
        t = self.tstate(svc, 'T1')
        self.assertEqual((t['step'], t['status'], t['verdict']), ('develop', 'READY', None))
        self.assertEqual(svc.questions.items('open'), [])
        self.assertIn('<<<<<<<', (self.repo(svc) / SHARED).read_text())
        self.step(svc)
        t = self.tstate(svc, 'T1')
        self.assertEqual((t['step'], t['base']), ('publish', base))
        self.assertNotIn('conflict_journal', t)
        merge = t['expected_head']
        coder = svc.config.agents['alpha']['git_identity']
        self.assertEqual(git(self.repo(svc), 'log', '-1', '--format=%P|%an|%ae', merge),
                         f"{self.approved} {base}|{coder['name']}|{coder['email']}")
        self.finish(svc)
        t = self.tstate(svc, 'T1')
        self.assertEqual((t['integrated_sha'], t['last_review']), (merge, merge))
        self.assertEqual((self.dev(svc, SHARED), self.dev(svc, 'lib/new.txt')), ('one\ntwo', 'lib'))
        self.assertEqual((len(self.prompts('code')), len(self.prompts('review'))), (3, 3))
        checks = [r for r in self.events() if r.get('event') == 'validation_ok' and r.get('task') == 'T1']
        self.assertEqual(len(checks), 2)
        self.assertFalse(self.lines('discarded'))  # files of the other task are not taken for the coder's

    def test_prompt_and_activity(self):
        svc = self.ready(BOTH)
        base = self.tstate(svc, 'T2')['integrated_sha']
        self.finish(svc)
        prompt = self.prompts('code')[2]
        for text in (base, self.approved, SHARED, 'T2 Task T2', 'Second mandate: write two', 'Preserva ENTRAMBE'):
            self.assertIn(text, prompt)
        self.assertNotIn('CONFLITTO DI INTEGRAZIONE', self.prompts('code')[1])
        self.assertNotIn('RIPRESA', prompt)
        self.assertEqual(self.lines('conflict_resolving'),
                         [('WARN', 'Task T1 changed the same lines as task T2; the AI is merging the two changes')])
        self.assertEqual([level for level, _ in self.lines('conflict_resolved')], ['OK'])

    def test_remaining_markers_are_refused(self):
        half = {'write': {SHARED: 'one\n=======\ntwo\n'}, 'status': 'DONE'}
        svc = self.ready(IDLE, half, BOTH)
        self.step(svc)
        self.step(svc)
        t = self.tstate(svc, 'T1')
        self.assertEqual((t['step'], t['expected_head'], t['counters']['conflict_rounds']), ('develop', self.approved, 1))
        self.step(svc)
        t = self.tstate(svc, 'T1')
        self.assertEqual((t['step'], t['expected_head'], t['counters']['conflict_rounds']), ('develop', self.approved, 0))
        self.assertIn('GIRO PRECEDENTE NON ACCETTATO', self.prompts('code')[3])
        self.finish(svc)
        self.assertEqual(self.dev(svc, SHARED), 'one\ntwo')

    def test_lines_like_markers_that_were_already_there(self):
        title = 'Title\n=======\n'
        svc = self.ready({'write': {SHARED: title + 'one\ntwo\n'}, 'status': 'DONE'},
                         first={'write': {SHARED: title + 'one\n'}, 'status': 'DONE'},
                         second={'write': {SHARED: title + 'two\n'}, 'status': 'DONE'})
        self.finish(svc)
        self.assertEqual(self.dev(svc, SHARED), title + 'one\ntwo')
        self.assertEqual(len(self.prompts('code')), 3)

    def test_file_deleted_by_one_side(self):
        svc = self.ready(IDLE, second={'delete': [SHARED], 'write': {'lib/new.txt': 'x'}, 'status': 'DONE'})
        self.finish(svc)
        self.assertIn('nessun marcatore', self.prompts('code')[2])
        self.assertEqual(self.dev(svc, SHARED), 'one')

    def test_changes_outside_the_task_files_are_undone(self):
        svc = self.ready({**BOTH, 'write': {**BOTH['write'], 'lib/new.txt': 'mine', 'other.txt': 'x'}})
        self.finish(svc)
        self.assertEqual(self.dev(svc, 'lib/new.txt'), 'lib')
        self.assertNotIn('other.txt', git(svc.pipeline.integration_dir('app', 'dev'), 'ls-tree', '-r', '--name-only', 'dev'))

    def test_without_conflict_nothing_changes(self):
        svc = self.ready(first={'write': {'src/a.txt': 'A'}, 'status': 'DONE'})
        self.step(svc)
        t = self.tstate(svc, 'T1')
        self.assertEqual((t['step'], t['regate']), ('publish', True))
        self.finish(svc)
        self.assertEqual((len(self.prompts('code')), len(self.prompts('review'))), (2, 3))
        self.assertEqual((len(self.lines('refresh')), self.lines('conflict_resolving')), (1, []))

    def test_a_merge_that_fails_without_conflict_is_not_given_to_the_coder(self):
        svc = self.ready()
        with patch.object(Git, 'store_conflict', return_value=None):
            q = self.blocked(svc)
        self.assertEqual(q['topic'], 'step_error')
        self.assertEqual(git(self.repo(svc), 'status', '--porcelain'), '')
        self.assertEqual(self.tstate(svc, 'T1')['expected_head'], self.approved)


class LocalOnly(Conflict):
    push = False

    def test_project_without_online_copy(self):
        svc = self.ready(STOP, BOTH)
        q = self.blocked(svc)
        self.assertTrue(self.control(svc, 'answer', question=q['id'], text='3')['ok'])
        self.finish(svc)
        self.assertEqual(self.dev(svc, SHARED), 'one\ntwo')


class Questions(Conflict):
    def test_stop_asks_with_simple_choices_and_try_again_works(self):
        svc = self.ready(STOP, BOTH)
        q = self.blocked(svc)
        self.assertEqual(q['actions'], ['retry', 'hold', 'restart'])
        self.assertIn('Which text wins?', q['context'])
        self.assertNotRegex(q['problem'] + ' '.join(q['alternatives']) + q['recommendation'], r'(?i)\bgit\b')
        self.assertTrue(self.control(svc, 'answer', question=q['id'], text='Keep both, one first')['ok'])
        self.finish(svc)
        self.assertIn('Keep both, one first', self.prompts('code')[3])
        self.assertIn('CONFLITTO DI INTEGRAZIONE', self.prompts('code')[3])
        self.assertEqual(self.dev(svc, SHARED), 'one\ntwo')

    def test_question_only_after_rounds_without_progress(self):
        svc = self.ready(IDLE)
        limit = svc.config.data['develop']['no_change_limit']
        q = self.blocked(svc)
        self.assertEqual(q['kind'], 'integration_conflict')
        self.assertEqual(len(self.prompts('code')), 2 + limit)
        self.assertEqual(self.remote_sha('dev'), self.tstate(svc, 'T2')['integrated_sha'])

    def test_hold_and_continue(self):
        svc = self.ready(STOP, BOTH)
        q = self.blocked(svc)
        self.assertTrue(self.control(svc, 'answer', question=q['id'], text='2')['ok'])
        self.assertFalse(svc.svc.get('paused'))
        svc = self.restarted(svc)
        self.step(svc)
        self.assertEqual((self.tstate(svc, 'T1')['status'], len(self.prompts('code'))), ('SUSPENDED', 3))
        [q] = svc.questions.items('open')
        self.assertEqual(q['topic'], 'task_on_hold')
        self.assertTrue(self.control(svc, 'answer', question=q['id'], text='1')['ok'])
        self.finish(svc)
        self.assertNotIn('suspended_reason', self.tstate(svc, 'T1'))

    def start_again(self, svc):
        q = self.blocked(svc)
        self.assertTrue(self.control(svc, 'answer', question=q['id'], text='3')['ok'])

    def check_started_again(self, svc):
        base = self.tstate(svc, 'T2')['integrated_sha']
        self.finish(svc)
        t = self.tstate(svc, 'T1')
        self.assertEqual(t['branch'], 'work/t1-restart1')
        self.assertEqual(git(self.repo(svc), 'rev-parse', 'HEAD^'), base)  # no trace of the old work in the history
        self.assertEqual(self.remote_sha('work/t1'), self.approved)
        prompt = self.prompts('code')[-1]
        self.assertIn('LAVORO PRECEDENTE', prompt)
        self.assertIn(self.approved, prompt)
        self.assertNotIn('CONFLITTO DI INTEGRAZIONE', prompt)
        self.assertEqual(self.dev(svc, SHARED), 'one\ntwo')

    def test_start_again_keeps_the_old_branch(self):
        svc = self.ready({**STOP, 'write': {SHARED: 'half\n'}}, BOTH)
        self.start_again(svc)
        self.check_started_again(svc)
        saved = [p.read_text() for p in (self.instance / 'discarded').rglob('keep.txt')]
        self.assertIn('half\n', saved)

    def test_start_again_interrupted_at_every_point(self):
        real = Git.restart_branch
        for point in ('before', 'after'):
            with self.subTest(point=point):
                self.setUp()
                svc = self.ready(STOP, BOTH)
                self.start_again(svc)

                def stop(g, *args):
                    if point == 'after':
                        real(g, *args)
                    raise StopRequested('x')
                with patch.object(Git, 'restart_branch', stop):
                    self.step(svc)
                self.assertIn('restart_pending', self.tstate(svc, 'T1'))
                svc = self.restarted(svc)
                self.check_started_again(svc)


class Interruptions(Conflict):
    def test_restart_between_the_conflict_and_the_coder(self):
        svc = self.ready(BOTH)
        self.step(svc)
        svc = self.restarted(svc)
        self.assertIn('conflict_journal', self.tstate(svc, 'T1'))
        self.finish(svc)
        self.assertEqual(self.dev(svc, SHARED), 'one\ntwo')
        self.assertEqual(len(self.lines('conflict_resolving')), 1)

    def test_partial_work_survives_a_restart(self):
        partial = {'write': {SHARED: 'partial\n<<<<<<< x\n'}, 'exit': 1, 'stderr': 'boom'}
        svc = self.ready(partial, BOTH)
        self.step(svc)
        self.step(svc)
        svc = self.restarted(svc)
        self.assertEqual((self.repo(svc) / SHARED).read_text(), 'partial\n<<<<<<< x\n')
        self.finish(svc)
        self.assertIn('RIPRESA', self.prompts('code')[3])

    def test_stop_during_the_merge_is_repeated(self):
        svc = self.ready(BOTH)
        with patch.object(Git, 'store_conflict', side_effect=StopRequested('x')):
            self.step(svc)
        self.assertIn('refresh_journal', self.tstate(svc, 'T1'))
        self.assertTrue((self.repo(svc) / '.git' / 'MERGE_HEAD').exists())
        (self.repo(svc) / '.git' / 'index.lock').write_text('')  # left by a git command that was killed
        svc = self.restarted(svc)
        self.finish(svc)
        self.assertEqual(self.dev(svc, SHARED), 'one\ntwo')
        self.assertEqual(svc.questions.items(), [])

    def test_merge_commit_made_before_the_stop_is_adopted(self):
        real = Git.run

        def run(g, cwd, *args, **kw):
            if args[0] == 'update-ref':
                raise StopRequested('x')
            return real(g, cwd, *args, **kw)
        svc = self.ready(BOTH, STOP)
        self.step(svc)
        with patch.object(Git, 'run', run):
            self.step(svc)
        commit = self.tstate(svc, 'T1')['conflict_journal']['commit']
        svc = self.restarted(svc)
        self.finish(svc)
        self.assertEqual(self.tstate(svc, 'T1')['integrated_sha'], commit)
        self.assertEqual(len(self.prompts('code')), 3)  # the work of the AI is not repeated

    def test_index_changed_by_the_agent(self):
        svc = self.ready(BOTH)
        self.step(svc)
        git(self.repo(svc), 'reset', '-q')
        self.finish(svc)
        self.assertEqual((self.dev(svc, SHARED), self.dev(svc, 'lib/new.txt')), ('one\ntwo', 'lib'))


class Redevelop(Conflict):
    def request(self, svc):
        return self.control(svc, 'task-redevelop', task='T1', reason='Keep both texts')

    def earlier_block(self, svc):
        """State saved by the previous version: blocked while merging, merge undone."""
        t = self.tstate(svc, 'T1')
        svc.block(t, 'technical', 'Conflitto di integrazione con dev (abc): log x', {'kind': 'integration_conflict'})
        self.assertEqual((t['step'], t['blocked']['resume_step']), ('integrate', 'integrate'))
        return svc.questions.items('open')[0]

    def test_task_held_while_merging(self):
        svc = self.ready(BOTH)
        q = self.earlier_block(svc)
        self.assertTrue(self.request(svc)['ok'])
        self.assertEqual(svc.questions.get(q['id'])['status'], 'withdrawn')
        svc = self.restarted(svc)
        self.finish(svc)
        self.assertEqual(len(self.prompts('code')), 3)
        self.assertIn('Keep both texts', self.prompts('code')[2])
        self.assertIn('CONFLITTO DI INTEGRAZIONE', self.prompts('code')[2])
        self.assertEqual(self.dev(svc, SHARED), 'one\ntwo')

    def test_request_is_kept_while_the_conflict_is_open(self):
        svc = self.ready(STOP, IDLE, BOTH)
        self.blocked(svc)
        self.assertTrue(self.request(svc)['ok'])
        self.finish(svc)
        for prompt in self.prompts('code')[3:5]:
            self.assertIn('Keep both texts', prompt)

    def test_other_tasks_being_merged_are_still_refused(self):
        svc = self.ready()
        self.assertFalse(self.request(svc)['ok'])
        t = self.tstate(svc, 'T1')
        svc.block(t, 'technical', 'x', {'topic': 'gate_invalid'})
        self.assertFalse(self.request(svc)['ok'])

    def test_answer_to_a_question_of_the_earlier_version(self):
        svc = self.ready(BOTH)
        q = self.earlier_block(svc)
        path = self.instance / 'questions' / 'questions.json'
        q = {**q, 'alternatives': ['The conflict is solved: try to merge again.', 'Pause'], 'actions': ['retry', 'pause']}
        write_json(path, {'next': 2, 'items': [q]})
        svc = self.restarted(svc)
        self.assertTrue(self.control(svc, 'answer', question=q['id'], text='1')['ok'])
        self.finish(svc)
        self.assertEqual(self.dev(svc, SHARED), 'one\ntwo')


class Units(Conflict):
    def test_marks(self):
        path = self.root / 'x'
        path.write_bytes(b'a\r\n<<<<<<< HEAD\r\nb\r\n=======\r\nc\r\n>>>>>>> abc\r\n========\n>>>>>>> other\n')
        self.assertEqual(conflict_marks(path, 'abc'), [1, 1, 2, 1])
        self.assertEqual(conflict_marks(self.root / 'missing', 'abc'), [0, 0, 0, 0])

    def test_activity_names_several_tasks(self):
        text = describe({'event': 'conflict_resolving', 'task': 'A', 'data': {'others': ['B', 'C', 'D']}})[1]
        self.assertEqual(text, 'Task A changed the same lines as tasks B, C and D; the AI is merging the changes')

    def test_no_question_tells_the_person_to_solve_a_conflict(self):
        q = compose('integration_conflict', 'x', topic='integration_conflict')
        self.assertNotRegex(' '.join([q['problem'], q['recommendation'], *q['alternatives']]), r'(?i)\bgit\b|solve the conflict')


if __name__ == '__main__':
    unittest.main()
