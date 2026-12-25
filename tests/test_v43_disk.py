"""V43: pause and return with a disk almost full; a full disk (simulated ENOSPC) never damages the state."""
import builtins
import errno
import io
import os
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from helpers import Env, read_json, write_json
from orchestrator.core import controlauth, diskspace, util
from orchestrator.core.gitops import Git, GitError
from orchestrator.core.pipeline import BranchQuarantine, Interrupted, Pipeline, TaskBlocked
from orchestrator import supervisor
from orchestrator.core.recovery import recovery_denial
from orchestrator.core.service import Service, StartupRefused
from test_v03_support import V03Case
from orchestrator.ui import doctor
from supervisor_runtime.manager import Manager

GB = 1024 ** 3


class FullDisk:
    """While on, writing to a file below ``root`` fails after half of the text, as on a full disk."""

    def __init__(self, root, match=lambda path: True):
        self.root = str(root)
        self.match = match
        self.on = False
        self.refused = 0
        self.real = builtins.open

    def open(self, path, mode='r', *args, **kw):
        f = self.real(path, mode, *args, **kw)
        if self.on and any(c in mode for c in 'wax') and str(path).startswith(self.root) and self.match(Path(path)):
            real_write = f.write

            def write(data):
                self.refused += 1
                real_write(data[:len(data) // 2])
                f.flush()
                raise OSError(errno.ENOSPC, 'No space left on device')
            if isinstance(f, io.TextIOWrapper):
                f.write = write
        return f


class DiskCase(Env):
    def service(self, approve=True, **kw):
        self.free = getattr(self, 'free', 50 * GB)
        svc = Service(self.instance, clock=self.clock, inline=True, echo=False)
        svc.disk_free = lambda path: self.free
        svc.start('op' if approve else None)
        self.addCleanup(svc.release)
        return svc

    def full(self, match=lambda path: True):
        disk = FullDisk(self.instance, match)
        for p in (patch.object(util, 'open', disk.open, create=True), patch.object(util.time, 'sleep', lambda s: None)):
            p.start()
            self.addCleanup(p.stop)
        return disk

    def request(self, name, cmd, by='op', **args):
        """A signed request left in the folder, as `ork` does: the engine reads it at its next turn."""
        path = self.instance / 'control' / 'inbox' / f'{name}.json'
        write_json(path, controlauth.sign(self.instance, {'id': name, 'cmd': cmd, 'by': by, 'args': args}))
        return path

    def log_text(self):
        return (self.instance / 'logs' / 'orchestrator.log').read_text(encoding='utf-8')


class PauseAndResume(DiskCase):
    def test_pause_with_message_and_automatic_return(self):
        svc = self.service()
        self.free = 300 * 1024 ** 2
        self.run_ticks(svc, 5)
        self.assertIsNone(self.tstate(svc, 'T1'))
        saved = read_json(self.instance / 'state' / 'service.json')
        self.assertEqual(saved['status'], 'PAUSED')
        self.assertIn('Disk almost full: 0.3 GB free', saved['status_reason'])
        self.assertIn('Free some space, then Orkestrator continues by itself.', saved['status_reason'])
        self.assertFalse(saved['paused'])
        self.assertEqual(self.log_text().count('Disk almost full'), 1)
        self.free = 50 * GB
        self.run_ticks(svc, 8)
        self.assertEqual(self.tstate(svc, 'T1')['status'], 'DONE')
        self.assertNotIn('disk_low', svc.svc)
        self.assertIn('Disk space is available again', self.log_text())

    def test_no_stop_and_go_near_the_threshold(self):
        svc = self.service()
        self.free = GB - 1
        svc.tick()
        self.free = GB + 1
        svc.tick()
        self.assertEqual(svc.svc['status'], 'PAUSED')
        self.assertIsNone(self.tstate(svc, 'T1'))

    def test_step_in_progress_ends_and_the_next_one_waits(self):
        svc = self.service()
        real = Pipeline.develop

        def develop(pipeline, *args):
            self.free = 0
            return real(pipeline, *args)
        with patch.object(Pipeline, 'develop', develop):
            self.run_ticks(svc, 4)
        t = self.tstate(svc, 'T1')
        self.assertEqual((t['status'], t['step'], t['job']), ('READY', 'publish', None))

    def test_pause_of_the_person_stays_in_force(self):
        svc = self.service()
        self.free = 0
        svc.tick()
        self.assertTrue(self.control(svc, 'pause')['ok'])
        self.free = 50 * GB
        self.run_ticks(svc, 3)
        self.assertEqual(svc.svc['status'], 'PAUSED')
        self.assertIn('op', svc.svc['status_reason'])
        self.assertIsNone(self.tstate(svc, 'T1'))
        self.control(svc, 'resume')
        self.run_ticks(svc, 8)
        self.assertEqual(self.tstate(svc, 'T1')['status'], 'DONE')

    def reasons_in_activity(self):
        text = (self.instance / 'logs' / 'activity.log').read_text(encoding='utf-8')
        return [line for line in text.splitlines() if 'Work is paused. Disk almost full: ' in line]

    def test_activity_log_gives_the_reason_once(self):
        svc = self.service()
        self.free = 300 * 1024 ** 2
        self.run_ticks(svc, 3)
        self.free -= 100 * 1024 ** 2                    # another number is not news
        self.run_ticks(svc, 3)
        [line] = self.reasons_in_activity()
        self.assertIn('  WARN      Work is paused. Disk almost full: 0.3 GB free, 1.1 GB needed. '
                      'Free some space, then Orkestrator continues by itself.', line)

    def test_reason_is_told_again_when_the_person_ends_their_pause(self):
        svc = self.service()
        self.free = 0
        svc.tick()
        self.control(svc, 'pause')
        self.run_ticks(svc, 2)
        self.assertEqual(len(self.reasons_in_activity()), 1)
        self.control(svc, 'resume')
        self.run_ticks(svc, 2)
        self.assertEqual(len(self.reasons_in_activity()), 2)
        self.assertIsNone(self.tstate(svc, 'T1'))

    def test_restart_during_the_pause(self):
        svc = self.service()
        self.free = 0
        svc.tick()
        svc.release()
        self.free = 50 * GB
        svc = self.service(approve=False)
        self.run_ticks(svc, 8)
        self.assertEqual(self.tstate(svc, 'T1')['status'], 'DONE')

    def test_threshold_setting_and_unknown_space(self):
        data = self.project()
        data['monitoring']['min_free_disk_bytes'] = 0
        write_json(self.instance / 'project.json', data)
        svc = self.service()
        self.free = 0
        svc.tick()
        self.assertNotIn('disk_low', svc.svc)
        self.free = None
        self.run_ticks(svc, 8)
        self.assertEqual(self.tstate(svc, 'T1')['status'], 'DONE')


class NoSpace(DiskCase):
    def test_a_file_is_never_half_written(self):
        path = self.instance / 'state' / 'x.json'
        write_json(path, {'old': 'x' * 1000})
        disk = self.full()
        disk.on = True
        with self.assertRaises(OSError) as raised:
            util.write_json(path, {'new': 'y' * 5000})
        self.assertTrue(diskspace.is_disk_full(raised.exception))
        self.assertGreater(disk.refused, 0)
        self.assertEqual(read_json(path), {'old': 'x' * 1000})
        self.assertEqual([p.name for p in path.parent.glob('x.json*')], ['x.json'])

    def test_every_state_file_is_valid_and_work_continues(self):
        """The disk fills at each step in turn; the space reported by the system is always plenty."""
        svc = self.service()
        disk = self.full()
        for _ in range(12):
            disk.on = True
            svc.tick()
            svc.tick()
            if (self.tstate(svc, 'T1') or {}).get('status') == 'DONE':
                break                                   # nothing is left to save
            for p in (self.instance / 'state').rglob('*.json'):
                read_json(p)
            self.assertEqual(svc.svc['status'], 'PAUSED')
            self.assertIn('Disk full: a file could not be saved', svc.svc['status_reason'])
            disk.on = False
            self.clock.advance(61)
            svc.tick()
        self.assertGreater(disk.refused, 0)
        self.assertEqual(self.tstate(svc, 'T1')['status'], 'DONE')
        self.assertEqual(svc.questions.items(), [])
        self.assertIsNone(svc.svc.get('safe_mode'))
        self.assertEqual(len(self.prompts('code')), 1)

    def test_result_of_a_step_is_not_lost(self):
        svc = self.service()
        svc.tick()                                      # develop has run, its result is still in memory
        disk = self.full()
        disk.on = True
        svc.tick()
        disk.on = False
        self.clock.advance(61)
        self.run_ticks(svc, 8)
        self.assertEqual(self.tstate(svc, 'T1')['status'], 'DONE')
        self.assertEqual(len(self.prompts('code')), 1)  # the AI did not have to work twice

    def test_full_disk_inside_a_step_is_not_a_fault_of_the_task(self):
        svc = self.service()
        failures = [OSError(errno.ENOSPC, 'No space left on device'),
                    GitError('git commit: exit 128; log x\nfatal: write error: No space left on device'),
                    TaskBlocked('technical', "Switch: stderr='No space left on device'")]
        real = Pipeline.develop

        def develop(pipeline, *args):
            if failures:
                raise failures.pop(0)
            return real(pipeline, *args)
        with patch.object(Pipeline, 'develop', develop):
            for _ in range(3):
                self.run_ticks(svc, 3)                  # one attempt, then it waits
                self.assertEqual(svc.svc['status'], 'PAUSED')
                self.clock.advance(61)
            self.assertEqual(failures, [])
            self.run_ticks(svc, 8)
        t = self.tstate(svc, 'T1')
        self.assertEqual((t['status'], t['counters'].get('errors')), ('DONE', 0))
        self.assertEqual(svc.questions.items(), [])

    def test_words_of_an_agent_do_not_count(self):
        ex = TaskBlocked('human', 'What should the program say when there is no space left on device?')
        self.assertFalse(Service._disk_error(ex))
        self.assertFalse(Service._disk_error(OSError(errno.EACCES, 'denied')))
        wrapped = RuntimeError('x')
        wrapped.__cause__ = OSError(errno.ENOSPC, 'full')
        self.assertTrue(Service._disk_error(wrapped))

    def test_request_given_while_the_disk_is_full_is_carried_out_later(self):
        svc = self.service()
        self.free = 0
        disk = self.full(lambda p: 'inbox' not in p.parts)
        disk.on = True
        self.run_ticks(svc, 2)
        inbox = self.instance / 'control' / 'inbox'
        inbox.mkdir(parents=True, exist_ok=True)
        from orchestrator.core import controlauth
        write_json(inbox / 'r1.json', controlauth.sign(self.instance, {'id': 'r1', 'cmd': 'priority-set', 'by': 'op',
                                                                        'args': {'task': 'T1', 'priority': 'P0', 'reason': 'x'}}))
        self.run_ticks(svc, 3)
        self.assertTrue((inbox / 'r1.json').exists())
        disk.on, self.free = False, 50 * GB
        self.clock.advance(61)
        self.run_ticks(svc, 9)
        self.assertTrue(read_json(self.instance / 'control' / 'processed' / 'r1.json')['result']['ok'])
        self.assertEqual(svc.task('T1')['priority'], 'P0')
        self.assertEqual(self.tstate(svc, 'T1')['status'], 'DONE')

    def test_plan_change_interrupted_halfway_is_completed(self):
        svc = self.service()
        self.control(svc, 'pause')
        disk = self.full(lambda p: p.name.startswith('current.json'))
        disk.on = True
        inbox = self.instance / 'control' / 'inbox'
        from orchestrator.core import controlauth
        write_json(inbox / 'r1.json', controlauth.sign(self.instance, {'id': 'r1', 'cmd': 'priority-set', 'by': 'op',
                                                                        'args': {'task': 'T1', 'priority': 'P0', 'reason': 'x'}}))
        svc.tick()
        self.assertTrue((self.instance / 'state' / 'plan' / 'journal.json').exists())
        disk.on = False
        self.clock.advance(61)
        self.run_ticks(svc, 2)
        self.control(svc, 'resume')
        self.run_ticks(svc, 8)
        self.assertEqual(svc.task('T1')['priority'], 'P0')
        self.assertIsNone(svc.svc.get('safe_mode'))
        self.assertEqual(self.tstate(svc, 'T1')['status'], 'DONE')

    def test_answer_during_a_full_disk_is_not_lost(self):
        self.set_scenario({'code': [{'status': 'STOP', 'question': 'Which one?'},
                                    {'write': {'src/a.txt': 'A'}, 'status': 'DONE'}], 'review': [{'verdict': 'APPROVED'}]})
        svc = self.service()
        self.run_ticks(svc, 3)
        [q] = svc.questions.items('open')
        disk = self.full(lambda p: p.name.startswith(('questions.json', 'T1.json')))
        disk.on = True
        inbox = self.instance / 'control' / 'inbox'
        inbox.mkdir(parents=True, exist_ok=True)
        from orchestrator.core import controlauth
        write_json(inbox / 'a.json', controlauth.sign(self.instance, {'id': 'a', 'cmd': 'answer', 'by': 'op',
                                                                       'args': {'question': q['id'], 'text': 'the first'}}))
        self.run_ticks(svc, 2)
        self.assertIsNone(svc.svc.get('answer_journal_error'))
        disk.on = False
        self.clock.advance(61)
        self.run_ticks(svc, 10)
        saved = read_json(self.instance / 'questions' / 'questions.json')['items'][0]
        self.assertEqual((saved['status'], saved['answer']), ('answered', 'the first'))
        self.assertEqual(self.tstate(svc, 'T1')['status'], 'DONE')
        self.assertIsNone(svc.svc.get('safe_mode'))

    def test_stop_works_on_a_full_disk(self):
        svc = self.service()
        disk = self.full(lambda p: 'inbox' not in p.parts)
        disk.on = True
        svc.tick()
        inbox = self.instance / 'control' / 'inbox'
        inbox.mkdir(parents=True, exist_ok=True)
        from orchestrator.core import controlauth
        write_json(inbox / 's.json', controlauth.sign(self.instance, {'id': 's', 'cmd': 'stop', 'by': 'op', 'args': {}}))
        self.assertEqual(svc.run_forever(), 0)
        self.assertFalse(util.is_locked(self.instance / 'instance.lock'))

    def test_stop_on_a_full_disk_is_not_applied_again_at_the_next_start(self):
        svc = self.service()
        disk = self.full(lambda p: 'inbox' not in p.parts)
        disk.on = True
        request = self.request('s', 'stop')
        self.assertEqual(svc.run_forever(), 0)
        self.assertFalse(request.exists())
        disk.on = False
        svc = self.service(approve=False)
        self.run_ticks(svc, 8)
        self.assertFalse(svc.stopping)
        self.assertEqual(self.tstate(svc, 'T1')['status'], 'DONE')

    def stopped_on_a_full_disk(self):
        """The engine has ended after a stop that no state file records; then the person frees some space."""
        svc = self.service()
        disk = self.full(lambda p: 'inbox' not in p.parts)
        disk.on = True
        self.request('s', 'stop')
        self.assertEqual(svc.run_forever(), 0)
        disk.on = False
        saved = read_json(self.instance / 'state' / 'service.json')
        self.assertFalse(saved.get('stop_requested') or saved.get('stopped_by_operator'))

    def test_no_automatic_restart_after_a_stop_that_is_not_saved(self):
        self.stopped_on_a_full_disk()
        self.assertIn('pending operator request', recovery_denial(self.instance))
        svc = Service(self.instance, clock=self.clock, inline=True, echo=False)
        self.addCleanup(svc.release)
        with self.assertRaises(StartupRefused):
            svc.start(recover_only=True)
        self.assertIsNotNone(recovery_denial(self.instance))        # refused every time, not only once

    def test_supervisor_does_not_restart_after_a_stop_that_is_not_saved(self):
        svc = self.service()
        disk = self.full(lambda p: 'inbox' not in p.parts)
        starts = []

        def engine(cmd):
            starts.append(cmd)
            if len(starts) > 1:
                return 3            # ends the supervisor: the test must not wait for ever if it fails
            disk.on = True
            self.request('s', 'stop')
            return svc.run_forever()

        def space_returns(seconds):
            if seconds >= supervisor.BACKOFF[0]:        # not the short retries of a refused write
                disk.on = False
        with patch.object(supervisor.subprocess, 'call', engine), patch('builtins.print'), \
                patch.object(supervisor.time, 'sleep', space_returns):
            self.assertEqual(supervisor._supervise(self.instance, None, False), 0)
        self.assertEqual(len(starts), 1)

    def test_explicit_start_keeps_a_stop_sent_while_it_was_starting(self):
        self.stopped_on_a_full_disk()
        self.request('t', 'stop')
        svc = self.service(approve=False)
        self.assertEqual([p.name for p in (self.instance / 'control' / 'inbox').iterdir()], ['t.json'])
        svc.tick()
        self.assertTrue(svc.stopping)

    def test_managed_restart_records_the_stop_and_does_not_work(self):
        self.stopped_on_a_full_disk()
        manager = self.instance / 'manager' / 'state.json'
        write_json(manager, {'schema': 1, 'desired': 'RUN', 'phase': 'PROBATION', 'nonce': 'n'})
        svc = Service(self.instance, clock=self.clock, inline=True, echo=False)
        self.addCleanup(svc.release)
        with self.assertRaises(StartupRefused):
            svc.start(managed_token='n')
        self.assertEqual(self.prompts('code'), [])
        self.assertEqual(list((self.instance / 'control' / 'inbox').iterdir()), [])
        parent = Manager(self.instance, None, 'python')
        with patch('builtins.print'):
            parent.observe_stop()
        self.assertEqual(parent.s['desired'], 'STOPPED')

    def test_request_of_a_saved_stop_is_removed(self):
        svc = self.service()
        disk = self.full(lambda p: 'processed' in p.parts)          # only the record of the request is refused
        disk.on = True
        self.request('s', 'stop')
        self.assertEqual(svc.run_forever(), 0)
        self.assertEqual(list((self.instance / 'control' / 'inbox').iterdir()), [])
        self.assertEqual(recovery_denial(self.instance), 'operator STOP')

    def test_stop_now_on_a_full_disk_interrupts_the_running_step(self):
        entered = threading.Event()

        def develop(pipeline, task, state, cancel, *args):
            entered.set()
            cancel.wait(30)
            raise Interrupted('interrupted by the test')
        svc = Service(self.instance, clock=self.clock, echo=False)      # steps run in real threads
        svc.disk_free = lambda path: 50 * GB
        svc.start('op')
        self.addCleanup(svc.release)
        with patch.object(Pipeline, 'develop', develop):
            svc.tick()
            job = svc.jobs['T1']
            self.addCleanup(job.thread.join)
            self.addCleanup(job.cancel.set)
            self.assertTrue(entered.wait(30))
            disk = self.full(lambda p: 'inbox' not in p.parts)
            disk.on = True
            denied = self.request('0', 'stop', by='guest', now=True)
            plain = self.request('1', 'stop')
            svc.tick()
            svc.tick()
            self.assertTrue(svc.stopping)
            self.assertFalse(job.cancel.is_set())       # a plain stop waits for the step
            self.assertTrue(plain.exists())             # not saved yet: after a crash it is still valid
            now = self.request('2', 'stop', now=True)
            svc.tick()
            self.assertTrue(job.cancel.is_set())
            self.assertEqual(svc.run_forever(), 0)
        self.assertEqual([p.exists() for p in (denied, plain, now)], [False] * 3)
        self.assertEqual(self.log_text().count('STOP richiesto da op'), 2)      # each one carried out once
        disk.on = False
        svc = self.service(approve=False)
        self.run_ticks(svc, 8)
        self.assertEqual(self.tstate(svc, 'T1')['status'], 'DONE')

    def refused_result(self, *names):
        """A step has ended; the disk refuses these files while its result is recorded; then space returns."""
        svc = self.service()
        svc.tick()
        disk = self.full(lambda p: p.name.startswith(names))
        disk.on = True
        self.run_ticks(svc, 3)
        self.assertGreater(disk.refused, 0)
        self.assertEqual(svc.svc['status'], 'PAUSED')
        disk.on = False
        self.clock.advance(61)
        self.run_ticks(svc, 3)
        self.assertEqual(svc.questions.data, read_json(self.instance / 'questions' / 'questions.json'))
        self.assertEqual(svc.services.data, read_json(self.instance / 'state' / 'services.json'))
        self.assertEqual(self.log_text().count('Disk space is available again'), 1)
        return svc

    def test_question_of_an_agent_is_not_lost(self):
        self.set_scenario({'code': [{'status': 'STOP', 'question': 'Which one?'},
                                    {'write': {'src/a.txt': 'A'}, 'status': 'DONE'}], 'review': [{'verdict': 'APPROVED'}]})
        svc = self.refused_result('questions.json')
        self.assertEqual(len(self.prompts('code')), 1)
        [q] = svc.questions.items()
        t = self.tstate(svc, 'T1')
        self.assertEqual((t['status'], t['blocked']['question'], t['job']), ('BLOCKED_HUMAN', q['id'], None))
        self.assertEqual(t['counters']['interrupted'], 0)
        self.assertTrue(self.control(svc, 'answer', question=q['id'], text='the first')['ok'])
        self.run_ticks(svc, 8)
        t = self.tstate(svc, 'T1')
        self.assertEqual((t['status'], [d['answer'] for d in t['decisions']]), ('DONE', ['the first']))
        self.assertEqual(len(self.prompts('code')), 2)

    def test_service_that_needs_a_person_is_not_lost(self):
        self.set_scenario({'code': [{'exit': 1, 'stderr': 'not logged in'}]})
        svc = self.refused_result('questions.json', 'services.json')
        [q] = svc.questions.items()
        self.assertEqual((q['kind'], q['service'], q['blocked_tasks']), ('service', 'alpha', ['T1']))
        self.assertEqual(svc.services.get('alpha')['status'], 'REQUIRES_HUMAN')
        self.assertEqual(self.tstate(svc, 'T1')['status'], 'WAITING_SERVICE')
        self.assertEqual(len(self.prompts('code')), 1)

    def test_quota_wait_is_counted_once(self):
        self.set_scenario({'code': [{'exit': 1, 'stderr': 'usage limit'}]})
        svc = self.refused_result('services.json')
        self.assertEqual((svc.services.get('alpha')['status'], svc.services.get('alpha')['attempts']), ('WAITING_QUOTA', 1))
        self.assertEqual(self.tstate(svc, 'T1')['status'], 'WAITING_SERVICE')
        self.assertEqual(len(self.prompts('code')), 1)

    def test_quarantine_is_not_lost(self):
        with patch.object(Pipeline, 'develop', side_effect=BranchQuarantine('app', 'dev', 'moved')) as develop:
            svc = self.refused_result('questions.json')
        [q] = svc.questions.items()
        self.assertEqual(q['quarantine'], 'app:dev')
        self.assertIn('app:dev', svc.svc['quarantined'])
        self.assertEqual(develop.call_count, 1)


class Doctor(V03Case):
    def setUp(self):
        super().setUp()
        self.folder = self.instance / 'logs' / 'git' / '_integration'
        self.folder.mkdir(parents=True)
        self.old = [self.folder / f'20200101T00000000000{n}Z-0000000{n}-git.log' for n in range(3)]
        for p in self.old:
            p.write_bytes(b'x' * 1024 * 1024)
        self.recent = self.folder / f'{util.stamp(self.clock.now() - 60)}-00000009-git.log'
        self.recent.write_bytes(b'')

    def checks(self, free, config=None):
        return list(doctor.disk_checks(self.system(disk_free=lambda path: free), self.instance, config))

    def test_space_used_by_the_logs(self):
        disk, logs = self.checks(5 * GB)
        self.assertEqual(disk, ('OK', 'Disk space: 5.0 GB free', None))
        self.assertIn('Logs of this project use 3.0 MB (4 files)', logs[1])

    def test_low_space_has_a_fix(self):
        level, message, fix = self.checks(GB // 2)[0]
        self.assertEqual(level, 'WARN')
        self.assertIn('Disk almost full: 0.5 GB free', message)
        self.assertTrue(fix)
        self.assertEqual(self.checks(GB // 2, {'monitoring': {'min_free_disk_bytes': 1}})[0][0], 'OK')

    def clean(self, answer, tty=True):
        stdin = io.StringIO(answer)
        stdin.isatty = self.out.isatty = lambda: tty
        return doctor.offer_cleanup(self.system(stdin=stdin), self.instance)

    def test_cleanup_only_after_a_yes(self):
        for answer in ('\n', 'n\n', ''):
            self.assertFalse(self.clean(answer))
        self.assertFalse(self.clean('y\n', tty=False))
        self.assertTrue(all(p.exists() for p in self.old))

    def test_cleanup_keeps_recent_and_cited_logs(self):
        write_json(self.instance / 'questions' / 'questions.json',
                   {'next': 2, 'items': [{'id': 'Q-001', 'status': 'open', 'problem': f'log {self.old[1]}'}]})
        self.assertTrue(self.clean('y\n'))
        self.assertEqual([p.exists() for p in self.old], [False, True, False])
        self.assertTrue(self.recent.exists())
        self.assertIn('Removed 2 files: 2.0 MB freed.', self.text)

    def doctor_command(self, answer, tty=True, free=GB // 2):
        stdin = io.StringIO(answer)
        stdin.isatty = self.out.isatty = lambda: tty
        self.ork('doctor', stdin=stdin, disk_free=lambda path: free)
        return self.text

    def test_command_shows_the_space_and_cleans_after_a_yes(self):
        text = self.doctor_command('y\n')
        self.assertIn('Disk almost full: 0.5 GB free', text)
        self.assertIn('Fix: Free some space, then Orkestrator continues by itself.', text)
        self.assertIn('Logs of this project use 3.0 MB (4 files)', text)
        self.assertIn('Removed 3 files: 3.0 MB freed.', text)
        self.assertEqual([p.exists() for p in self.old], [False] * 3)
        self.assertTrue(self.recent.exists())

    def test_command_in_a_script_asks_nothing(self):
        text = self.doctor_command('y\n', tty=False)
        self.assertIn('Logs of this project use 3.0 MB (4 files)', text)
        self.assertNotIn('Clean the old logs', text)
        self.assertTrue(all(p.exists() for p in self.old))

    def test_command_with_wrong_settings_still_shows_the_space(self):
        (self.instance / 'project.json').write_text('{broken', encoding='utf-8')
        text = self.doctor_command('n\n')
        self.assertIn('The project settings have a problem', text)
        self.assertIn('Disk almost full: 0.5 GB free', text)

    def status(self, **state):
        self.write_state('service.json', state)
        with patch('orchestrator.ui.commands.engine_state', return_value='running'):
            self.assertEqual(self.ork('status'), 0)
        return self.text.splitlines()[0]

    def test_status_gives_the_reason_of_the_pause(self):
        low = {'since': 'x', 'message': 'Disk almost full: 0.5 GB free, 1.1 GB needed.'}
        self.assertEqual(self.status(disk_low=low), 'Orchestrator: running, work is paused. ' + low['message'])
        self.assertEqual(self.status(disk_low=low, paused=True),
                         'Orchestrator: running, work is paused (continue with: ork resume). ' + low['message'])
        self.assertEqual(self.status(), 'Orchestrator: running')
        self.assertEqual(self.status(disk_low='?'), 'Orchestrator: running')


if __name__ == '__main__':
    unittest.main()
