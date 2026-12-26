"""V11: the findings of the reviews on the base module of the updates (X07-X17, M6, M7).

Each test fails with the module as it was before (docs/V4-V11.md has the list)."""
import errno
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

import helpers  # noqa: F401  (audit guard: no real AI tools, no real home)
from test_v11a_channels import LocalTagRepository
from test_v11a_updater import NOW, Base, FakeSource
from supervisor_runtime import updates
from supervisor_runtime.local import Lock, read, write
from supervisor_runtime.projects import ActivityGate, InstanceActivity, ProjectActivity
from supervisor_runtime.updates import message_retry_later, pointer_record

NO_NETWORK = 'no internet connection'


class Case(Base):
    def install(self, version, n):
        """Bring the updater to a confirmed version."""
        self.source.tag(version, n)
        self.now += 10_000
        self.assertEqual(self.step(), ['available', 'installing'])
        self.assertEqual(self.step(), ['updated'])

    def folder(self, version, n):
        return self.source.engines / ('%s-%040x' % (version, n))

    def journal(self):
        return read(self.root / updates.STATE_FILE)


class RecoveryWaitsForTheStep(Case):
    """X07: a change stopped halfway (computer turned off) was completed at the restart also during a step."""

    def interrupted(self):
        self.source.tag('4.0.0', 1)
        record = self.source.stage(self.source.records[0])
        write(self.root / updates.STATE_FILE, {
            'schema': 1, 'phase': 'TRIAL', 'current': record, 'previous': {'tag': 'engine/4.0.0-rc1'},
            'trial_started': NOW, 'trial_deadline': NOW + 180, 'next_check': NOW + 3600, 'notify': True})
        self.updater = self.make()

    def test_a_step_in_progress_holds_the_change(self):
        self.interrupted()
        for busy in (True, None):
            self.p2.busy = busy
            results = self.updater.step()
            self.assertIsNone(pointer_record(self.root), 'changed during a step')
            self.assertEqual(self.switches, [])
            self.assertNotIn('updated', self.kinds(results))
        self.now += 10_000                  # however long the step is, the version is not blamed
        self.updater.step()
        self.p2.busy = False
        self.updater.step()
        self.assertEqual(pointer_record(self.root)['tag'], 'engine/4.0.0')
        self.assertEqual(self.switches, ['engine/4.0.0'])
        self.assertEqual(self.updater.s['failed'], [])


class UnknownIsNotIdle(unittest.TestCase):
    """X08: a running engine whose heartbeat does not list its steps was taken as idle."""

    def setUp(self):
        import tempfile
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.instance = Path(tmp.name)
        self.lock = Lock(self.instance / 'instance.lock')
        self.assertTrue(self.lock.acquire())
        self.addCleanup(self.lock.release)
        self.source = InstanceActivity(self.instance, clock=lambda: NOW)

    def busy(self, **beat):
        write(self.instance / 'state' / 'heartbeat.json', {'epoch': NOW, **beat})
        return self.source().busy

    def test_jobs_must_be_a_list(self):
        self.assertIs(self.busy(jobs=[]), False)
        self.assertIsNone(self.busy(), 'no list of steps')
        for wrong in (None, {}, 0, '', False, 'T1'):
            self.assertIsNone(self.busy(jobs=wrong), repr(wrong))
        self.assertIs(self.busy(jobs=['T1']), True)

    def test_a_saved_task_with_a_step_contradicts_an_empty_list(self):
        write(self.instance / 'state' / 'tasks' / 'T1.json', {'id': 'T1', 'job': {'step': 'develop'}})
        self.assertIsNone(self.busy(jobs=[]))
        write(self.instance / 'state' / 'tasks' / 'T1.json', {'id': 'T1', 'job': None})
        self.assertIs(self.busy(jobs=[]), False)


class PointerThatCannotBeRead(Case):
    """X09: an unreadable current.json was taken as "base installation": versions removed, older one started."""

    def setUp(self):
        super().setUp()
        self.install('4.0.0', 1)
        self.pointer = self.root / updates.POINTER_FILE

    def unreadable(self):
        real = updates.read

        def fake(path, default=None):
            if Path(path).name == updates.POINTER_FILE:
                raise PermissionError(errno.EACCES, 'in use')
            return real(path, default)
        return patch.object(updates, 'read', fake)

    def test_read_error_stops_version_change_and_cleanup(self):
        before = self.pointer.read_bytes()
        self.source.tag('4.0.1', 2)
        self.now += 10_000
        write(self.root / updates.STATE_FILE, {**self.journal(), 'current': None, 'previous': None})
        with self.unreadable():
            self.assertEqual(self.updater.prune(), [])
            self.assertEqual(self.step(), ['retry_later'])
        self.assertTrue(self.folder('4.0.0', 1).is_dir())
        self.assertEqual(self.pointer.read_bytes(), before)
        self.assertEqual(self.switches, ['engine/4.0.0'])

    def test_read_error_never_starts_an_older_engine(self):
        base = self.root.parent / 'base'
        with self.unreadable():
            self.assertEqual(updates.engine_directory(self.root, base), self.folder('4.0.0', 1))

    def test_damaged_pointer_is_repaired_from_the_journal(self):
        self.pointer.write_text('{"tag": ', encoding='utf-8')
        self.assertEqual(self.updater.prune(), [])
        self.assertTrue(self.folder('4.0.0', 1).is_dir())
        self.updater.step()
        self.assertEqual(pointer_record(self.root)['tag'], 'engine/4.0.0')


class CleanupLeavesVersionsInUse(Case):
    """X10: prune removed versions still in use, or prepared meanwhile by another program."""

    def setUp(self):
        super().setUp()
        for version, n in (('4.0.0', 1), ('4.0.1', 2), ('4.0.2', 3)):
            self.install(version, n)
        self.old = self.folder('4.0.0', 1)

    def test_a_program_that_uses_the_version(self):
        use = Lock(self.root / 'uses' / self.old.name / '1-a.lock')
        self.assertTrue(use.acquire())
        self.assertEqual(self.updater.prune(), [])
        self.assertTrue(self.old.is_dir())
        use.release()
        self.assertEqual(self.updater.prune(), [self.old.name])

    def test_another_updater_is_working(self):
        lock = Lock(self.root / updates.LOCK_FILE)
        self.assertTrue(lock.acquire())
        self.addCleanup(lock.release)
        self.assertEqual(self.updater.prune(), [])
        self.assertTrue(self.old.is_dir())

    def test_the_journal_is_read_again(self):
        other = self.make()
        self.p1.busy = True
        self.source.tag('4.0.3', 4)
        self.now += 10_000
        self.assertEqual(self.kinds(other.step()), ['available', 'waiting'])
        self.updater.prune()                     # its own copy of the journal does not know 4.0.3
        self.assertTrue(self.folder('4.0.3', 4).is_dir())

    def test_register_and_release(self):
        from supervisor_runtime.inuse import EngineUse
        use = EngineUse(self.root, self.old)
        self.assertTrue(use.acquire())
        self.assertEqual(self.updater.prune(), [])
        use.release()
        self.assertEqual(self.updater.prune(), [self.old.name])
        self.assertFalse(EngineUse(self.root, self.old).acquire(), 'removed: it cannot be started')


class WithdrawnRelease(Case):
    """X11: a version withdrawn while it waited for a step was installed all the same."""

    def test_withdrawn_or_moved_tag_is_not_installed(self):
        self.p1.busy = True
        self.source.tag('4.0.1', 1)
        self.assertEqual(self.step(), ['available', 'waiting'])
        self.source.records.clear()
        self.p1.busy = False
        self.now += 10_000
        results = self.updater.step()
        self.assertNotIn('installing', self.kinds(results))
        self.assertIsNone(pointer_record(self.root))
        self.assertIsNone(self.updater.s['pending'])
        self.assertIn('withdrawn', ' '.join(r.message for r in results))

    def test_moved_tag_installs_the_new_commit(self):
        self.p1.busy = True
        self.source.tag('4.0.1', 1)
        self.step()
        self.source.records[0]['sha'] = '%040x' % 9
        self.p1.busy = False
        self.now += 10_000
        self.assertIn('installing', self.step())
        self.assertEqual(pointer_record(self.root)['sha'], '%040x' % 9)


@unittest.skipUnless(shutil.which('git'), 'git required')
class PublishedTags(LocalTagRepository):
    """X11 and X16 with a real local repository."""

    # The tests of the base class are run by its own module.
    test_stable_ignores_rc_preview_takes_it_branches_and_untagged_ignored = None

    def names(self, channel):
        return sorted(r['tag'] for r in channel.tags())

    def test_a_tag_removed_from_the_repository_disappears(self):
        self.commit('4.0.0')
        self.commit('4.0.1')
        channel = self.channel('stable')
        self.assertEqual(channel.poll()['tag'], 'engine/4.0.1')
        self.git('tag', '-d', 'engine/4.0.1')
        self.assertEqual(self.names(channel), ['engine/4.0.0'])
        self.assertEqual(channel.poll()['tag'], 'engine/4.0.0')

    def test_a_wrong_preview_tag_does_not_block_stable(self):
        self.commit('4.0.0')
        blob = self.git('hash-object', '-w', 'orchestrator/__init__.py')
        self.git('tag', 'engine/9.0.0-rc1', blob)            # does not point to a commit
        self.assertEqual(self.names(self.channel('stable')), ['engine/4.0.0'])
        self.assertEqual(self.channel('stable').poll()['tag'], 'engine/4.0.0')
        self.assertEqual(self.channel('preview').poll()['tag'], 'engine/4.0.0')


# Inherited tests of LocalTagRepository are not repeated here.
for _name in dir(LocalTagRepository):
    if _name.startswith('test_'):
        setattr(PublishedTags, _name, None)
del LocalTagRepository


class WrongTypes(Case):
    """X12: a state file with a value of another type stopped the updates for ever."""

    def test_journal(self):
        self.source.tag('4.0.0', 1)
        for wrong in ({'next_check': 'later'}, {'next_check': None}, {'next_check': [1]}, {'failed': 5},
                      {'phase': 'PENDING', 'pending': 'engine/4.0.0'}, {'phase': 'TRIAL', 'current': [1]},
                      {'phase': 7}, {'phase': 'PENDING', 'pending': {'tag': 1, 'path': 1}}):
            with self.subTest(wrong=wrong):
                (self.root / updates.POINTER_FILE).unlink(missing_ok=True)
                write(self.root / updates.STATE_FILE, {'schema': 1, **wrong})
                self.updater = self.make()
                self.assertEqual(self.step(), ['available', 'installing'])

    def test_a_check_far_in_the_future_is_done_now(self):
        self.source.tag('4.0.0', 1)
        write(self.root / updates.STATE_FILE, {'schema': 1, 'next_check': NOW + 10 ** 9})
        self.updater = self.make()
        self.assertIn('available', self.step())

    def test_pointer(self):
        for wrong in ({'tag': 'engine/4.0.0', 'path': 1}, {'tag': 1, 'path': str(self.root)}, [1], 'x'):
            with self.subTest(wrong=wrong):
                write(self.root / updates.POINTER_FILE, wrong)
                self.assertIsNone(pointer_record(self.root))
                self.updater = self.make()
                self.now += 10_000
                self.assertEqual(self.step(), ['up_to_date'])


class LazySource(unittest.TestCase):
    """X13: a list of projects that fails halfway stopped the updater, or left out the projects not listed."""

    def test_error_while_listing_is_an_unknown_project(self):
        def lazy():
            yield ProjectActivity('alpha', False)
            raise OSError('gone')
        report = ActivityGate([lazy]).report()
        self.assertFalse(report.idle)
        self.assertEqual([p.busy for p in report.projects], [False, None])


class RollbackToAVersionThatIsGone(Case):
    """X14: the message named a version whose folder had been removed; another one started."""

    def test_message_and_engine_are_the_same(self):
        self.install('4.0.0', 1)
        self.verdict = False
        self.source.tag('4.0.1', 2)
        self.now += 10_000
        self.assertEqual(self.step(), ['available', 'installing'])
        shutil.rmtree(self.folder('4.0.0', 1))
        result = self.updater.step()[-1]
        self.assertEqual(result.kind, 'rolled_back')
        self.assertIn('Went back to version 4.0.0-rc1.', result.message)
        self.assertIsNone(pointer_record(self.root))


class InstallationRetryAfterARestart(Case):
    """X15: every restart tried again at once the installation that had just failed, with a new warning."""

    def test_the_wait_is_kept(self):
        self.source.tag('4.0.0', 1)
        with patch.object(updates, '_write_pointer', side_effect=PermissionError(errno.EACCES, 'in use')) as tried:
            self.assertEqual(self.step(), ['available', 'retry_later'])
            self.assertEqual(tried.call_count, 1)
            for _ in range(3):
                self.now += 60
                self.updater = self.make()       # a restart
                self.assertEqual(self.step(), [])
            self.assertEqual(tried.call_count, 1)
        self.now += 900
        self.assertEqual(self.step()[-1:], ['installing'])


class RestartThatFails(Case):
    """X17: the version was confirmed although the restart asked with on_switch had failed."""

    def test_not_confirmed_until_the_restart_is_asked(self):
        calls = []

        def switch(record):
            calls.append(record['tag'])
            if len(calls) < 3:
                raise OSError('not now')
        self.source.tag('4.0.0', 1)
        self.updater = self.make(on_switch=switch)
        self.step()
        self.assertNotIn('updated', self.step())
        self.assertNotIn('updated', self.step()[:-1])
        self.assertEqual(len(calls), 3)
        self.assertEqual(self.updater.s['phase'], 'IDLE')

    def test_it_goes_back_if_the_restart_never_works(self):
        def switch(record):
            if record['tag'] == 'engine/4.0.0':
                raise OSError('never')
        self.source.tag('4.0.0', 1)
        self.updater = self.make(on_switch=switch)
        kinds = self.step()
        for _ in range(10):
            self.now += 60
            kinds += self.step()
        self.assertIn('rolled_back', kinds)
        self.assertNotIn('updated', kinds)


class HonestReasons(Case):
    """M6: git writes "No space left on device" and the person read "no internet connection"."""

    def git_error(self, text):
        return subprocess.CalledProcessError(128, ['git', 'fetch'], stderr=text)

    def message(self, error):
        self.source.error = error
        self.now += 10_000
        result = self.updater.step()[-1]
        self.assertEqual((result.kind, result.level), ('retry_later', 'WARN'))
        self.assertIn('Will try again at', result.message)
        return result.message

    def test_disk_full(self):
        for error in (self.git_error('fatal: write error: No space left on device'),
                      self.git_error(b'error: unable to write file: Disk quota exceeded'),
                      OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))):
            text = self.message(error)
            self.assertIn('disk is full', text)
            self.assertNotIn(NO_NETWORK, text)

    def test_other_reasons(self):
        self.assertIn('no permission', self.message(self.git_error('error: cannot open: Permission denied')))
        self.assertIn('refused', self.message(self.git_error('fatal: Authentication failed for x')))
        self.assertIn(NO_NETWORK, self.message(self.git_error('fatal: Could not resolve host: example.invalid')))

    def test_every_reason_has_a_text(self):
        for reason in ('network', 'refused', 'git', 'permission', 'disk', 'invalid'):
            self.assertNotIn(reason if reason in ('git', 'refused') else '(%s)' % reason,
                             message_retry_later('network', NOW), reason)


class WrongRelease(Case):
    """M7: a tag whose content has another version was downloaded and announced every 15 minutes for ever."""

    def setUp(self):
        super().setUp()
        self.wrong = {'%040x' % 1}
        real = FakeSource.stage
        self.tried = []

        def stage(record):
            self.tried.append(record['sha'])
            if record['sha'] in self.wrong:
                raise ValueError('tag/version mismatch')
            return real(self.source, record)
        self.source.stage = stage
        self.source.tag('4.0.1', 1)

    def test_said_once_and_not_tried_until_the_tag_changes(self):
        messages = []
        for _ in range(8):
            messages += [r.message for r in self.updater.step() if r.message]
            self.now += 3600
            self.updater = self.make()                       # also after a restart
        self.assertEqual(len(self.tried), 1)
        self.assertEqual(len(messages), 1)
        self.assertIn('4.0.1 was not published correctly', messages[0])
        self.source.records[0]['sha'] = '%040x' % 2          # published again
        self.assertEqual(self.step(), ['available', 'installing'])

    def test_a_good_version_before_it_is_installed(self):
        self.source.tag('4.0.0', 5)
        self.assertEqual(self.step(), ['rejected', 'available', 'installing'])
        self.assertEqual(pointer_record(self.root)['tag'], 'engine/4.0.0')


class OldJournal(Case):
    """State written by the module before V11 goes on working."""

    def test_pending_version_of_the_old_journal_is_installed(self):
        self.source.tag('4.0.0', 1)
        record = self.source.stage(self.source.records[0])
        write(self.root / updates.STATE_FILE, {
            'schema': 1, 'phase': 'PENDING', 'current': None, 'previous': None, 'pending': record,
            'trial_started': None, 'trial_deadline': None, 'failed': ['engine/3.9.9'], 'next_check': NOW + 60,
            'last_check': NOW, 'last_error': None, 'rollback_reason': None, 'announced': 'engine/4.0.0',
            'notify': False})
        self.updater = self.make()
        self.assertEqual(self.step(), ['installing'])
        self.assertEqual(self.step(), ['updated'])
        self.assertEqual(self.updater.s['failed'], ['engine/3.9.9'])


if __name__ == '__main__':
    unittest.main()
