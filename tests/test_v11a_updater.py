"""V11A: update journal — waiting between steps, trial period, rollback, retry later, recovery."""
import datetime
import errno
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from supervisor_runtime import updates
from supervisor_runtime.local import Lock, read, write
from supervisor_runtime.projects import ActivityGate, ProjectActivity
from supervisor_runtime.updates import Updater, engine_directory, pointer_record

UTC = datetime.timezone.utc
NOW = 1_800_000_000  # 2027-01-15 08:00:00 UTC


class FakeSource:
    """In-memory tag repository: tags() and stage() like ReleaseChannel, no Git, no network."""

    def __init__(self, root):
        self.engines = root / 'engines'
        self.records = []
        self.error = None
        self.staged = []

    def tag(self, version, n):
        self.records.append({'tag': 'engine/' + version, 'sha': '%040x' % n})

    def tags(self):
        if self.error:
            raise self.error
        return list(self.records)

    def stage(self, record):
        self.staged.append(record['tag'])
        dest = self.engines / (record['tag'].split('/')[1] + '-' + record['sha'])
        (dest / 'orchestrator').mkdir(parents=True, exist_ok=True)
        (dest / 'orchestrator' / '__init__.py').write_text('', encoding='utf-8')
        return {**record, 'path': str(dest)}


class Project:
    def __init__(self, name):
        self.name = name
        self.busy = False

    def __call__(self):
        return ProjectActivity(self.name, self.busy)


class Base(unittest.TestCase):
    channel = 'stable'

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / 'runtime'
        self.root.mkdir()
        self.now = NOW
        self.source = FakeSource(self.root)
        self.p1, self.p2 = Project('alpha'), Project('beta')
        self.gate = ActivityGate([self.p1, self.p2])
        self.verdict = True
        self.switches = []
        self.updater = self.make()

    def make(self, **kw):
        options = dict(current='4.0.0-rc1', channel=self.channel, gate=self.gate,
                       health=lambda r: self.verdict, on_switch=lambda r: self.switches.append(r['tag']),
                       clock=lambda: self.now, tz=UTC)
        options.update(kw)
        return Updater(self.root, self.source, **options)

    def kinds(self, results):
        return [r.kind for r in results]

    def step(self):
        return self.kinds(self.updater.step())


class Flow(Base):
    def test_waits_for_all_projects_then_installs_and_confirms(self):
        self.source.tag('4.0.0-rc2', 1)
        self.source.tag('4.0.0', 2)
        self.source.tag('4.0.1-rc1', 3)   # preview only
        self.p2.busy = True
        results = self.updater.step()
        self.assertEqual(self.kinds(results), ['available', 'waiting'])
        self.assertEqual(results[0].message,
                         'A new version 4.0.0 is available, it will be installed after the current task.')
        self.assertEqual(results[1].busy, ('beta',))
        self.assertIsNone(pointer_record(self.root))
        self.now += 60
        self.assertEqual(self.step(), ['waiting'])     # not due again: no new download
        self.assertEqual(self.source.staged, ['engine/4.0.0'])
        self.p2.busy = None                              # unknown is still a no
        self.assertEqual(self.step(), ['waiting'])
        self.p2.busy = False
        results = self.updater.step()
        self.assertEqual(self.kinds(results), ['installing'])
        self.assertEqual(pointer_record(self.root)['tag'], 'engine/4.0.0')
        self.assertEqual(self.switches, ['engine/4.0.0'])
        results = self.updater.step()
        self.assertEqual(self.kinds(results), ['updated'])
        self.assertEqual(results[0].message, 'Updated to 4.0.0.')
        self.assertEqual(results[0].level, 'OK')
        base = Path(self.root.parent / 'base')
        self.assertEqual(engine_directory(self.root, base), Path(pointer_record(self.root)['path']))
        self.now = self.updater.s['next_check']
        self.assertEqual(self.step(), ['up_to_date'])

    def test_failed_trial_goes_back_and_tag_is_not_offered_again(self):
        self.source.tag('4.0.0', 2)
        self.verdict = False
        self.assertEqual(self.step(), ['available', 'installing'])
        results = self.updater.step()
        self.assertEqual(self.kinds(results), ['rolled_back'])
        self.assertEqual(results[0].level, 'ERROR')
        self.assertIn('The update to 4.0.0 did not work', results[0].message)
        self.assertIn('Went back to version 4.0.0-rc1', results[0].message)
        self.assertIsNone(pointer_record(self.root), 'back to the base installation')
        self.assertEqual(self.switches, ['engine/4.0.0', 'engine/4.0.0-rc1'])
        self.now = self.updater.s['next_check']
        self.assertEqual(self.step(), ['up_to_date'])
        self.source.tag('4.0.1', 4)
        self.verdict = True
        self.now = self.updater.s['next_check']
        self.assertEqual(self.step(), ['available', 'installing'])
        self.assertEqual(self.step(), ['updated'])

    def test_rollback_to_previous_version_folder(self):
        self.source.tag('4.0.0', 2)
        self.updater.step(), self.updater.step()
        self.source.tag('4.0.1', 3)
        self.verdict = False
        self.now = self.updater.s['next_check']
        self.assertEqual(self.step(), ['available', 'installing'])
        self.assertEqual(self.step(), ['rolled_back'])
        self.assertEqual(pointer_record(self.root)['tag'], 'engine/4.0.0')

    def test_trial_unknown_until_deadline_then_rollback(self):
        self.source.tag('4.0.0', 2)
        self.verdict = None
        self.updater.step()
        self.now += updates.TRIAL_SECONDS - 1
        self.assertEqual(self.step(), ['trial'])
        self.now += 1
        results = self.updater.step()
        self.assertEqual(self.kinds(results), ['rolled_back'])
        self.assertIn('did not become ready in time', results[0].message)

    def test_health_crash_is_unknown_not_success(self):
        def boom(_):
            raise RuntimeError('x')
        self.updater = self.make(health=boom)
        self.source.tag('4.0.0', 2)
        self.updater.step()
        self.assertEqual(self.step(), ['trial'])

    def test_default_health_uses_staged_folder(self):
        self.updater = self.make(health=None)
        self.source.tag('4.0.0', 2)
        self.updater.step()
        self.assertEqual(self.step(), ['updated'])

    def test_newer_tag_while_pending_replaces_pending(self):
        self.source.tag('4.0.0', 2)
        self.p1.busy = True
        self.updater.step()
        self.source.tag('4.0.1', 3)
        self.now = self.updater.s['next_check']
        results = self.updater.step()
        self.assertEqual(self.kinds(results), ['available', 'waiting'])
        self.assertIn('4.0.1', results[0].message)
        self.p1.busy = False
        self.updater.step()
        self.assertEqual(pointer_record(self.root)['tag'], 'engine/4.0.1')

    def test_no_projects_means_no_wait(self):
        self.updater = self.make(gate=None)
        self.source.tag('4.0.0', 2)
        self.assertEqual(self.step(), ['available', 'installing'])

    def test_older_or_same_version_never_installed(self):
        self.source.tag('3.0.0', 1)
        self.source.tag('4.0.0-rc1', 2)
        self.updater = self.make(channel='preview')
        self.assertEqual(self.step(), ['up_to_date'])


class PreviewChannel(Base):
    channel = 'preview'

    def test_preview_installs_release_candidate(self):
        self.source.tag('4.0.0-rc2', 1)
        self.source.tag('4.0.0', 2)
        self.source.tag('4.0.1-rc1', 3)
        self.updater.step()
        self.assertEqual(pointer_record(self.root)['tag'], 'engine/4.0.1-rc1')

    def test_switching_back_to_stable_drops_pending_rc(self):
        self.source.tag('4.0.0-rc2', 1)
        self.p1.busy = True
        self.updater.step()
        self.updater = self.make(channel='stable')
        self.p1.busy = False
        self.now += 1
        self.assertEqual(self.step(), ['up_to_date'])
        self.assertIsNone(pointer_record(self.root))


class RetryLater(Base):
    def test_no_network_never_blocks_and_says_when(self):
        self.source.error = OSError('unreachable')
        results = self.updater.step()
        self.assertEqual(self.kinds(results), ['retry_later'])
        self.assertEqual(results[0].next_check, NOW + updates.RETRY_SECONDS)
        self.assertEqual(results[0].message, 'Could not check for updates (no internet connection or the '
                                             'update server did not answer). Will try again at 08:15.')
        self.assertEqual(results[0].level, 'WARN')
        self.now += 60
        self.assertEqual(self.step(), [])           # quiet until the announced time
        self.source.error = None
        self.source.tag('4.0.0', 2)
        self.now = NOW + updates.RETRY_SECONDS
        self.assertEqual(self.step(), ['available', 'installing'])

    def test_no_permission(self):
        self.source.error = PermissionError('denied')
        results = self.updater.step()
        self.assertIn('no permission', results[0].message)
        self.assertEqual(self.updater.status()['last_error'], 'permission')

    def test_git_failure_and_timeout(self):
        import subprocess
        for error in (subprocess.CalledProcessError(128, ['git']), subprocess.TimeoutExpired(['git'], 60)):
            self.source.error = error
            self.now = self.updater.s['next_check']
            self.assertEqual(self.step(), ['retry_later'])

    def test_next_day_shows_date(self):
        text = updates.message_retry_later('network', NOW + 86400, NOW, UTC)
        self.assertTrue(text.endswith('at 2027-01-16 08:00.'), text)

    def test_pointer_cannot_be_replaced_keeps_pending(self):
        self.source.tag('4.0.0', 2)
        with patch.object(updates, '_write_pointer', side_effect=PermissionError('in use')):
            self.assertEqual(self.step(), ['available', 'retry_later'])
        self.assertEqual(self.updater.s['phase'], 'PENDING')
        self.assertIsNone(pointer_record(self.root))
        self.now = self.updater.s['next_check']
        self.assertIn('installing', self.step())

    def test_unwritable_runtime_folder(self):
        with patch.object(updates.Lock, 'acquire', side_effect=PermissionError('denied')):
            self.assertEqual(self.step(), ['retry_later'])


class Recovery(Base):
    def test_crash_after_journal_before_pointer_is_finished(self):
        self.source.tag('4.0.0', 2)
        with patch.object(updates, '_write_pointer', side_effect=[None]):
            self.updater.step()
        (self.root / updates.POINTER_FILE).unlink(missing_ok=True)   # as if the switch never happened
        self.updater = self.make()
        self.assertEqual(self.step(), ['updated'])
        self.assertEqual(pointer_record(self.root)['tag'], 'engine/4.0.0')

    def test_crash_during_rollback_is_finished(self):
        self.source.tag('4.0.0', 2)
        self.updater.step()
        state = read(self.root / updates.STATE_FILE)
        state.update(phase='ROLLBACK', rollback_reason='it did not start correctly', failed=['engine/4.0.0'])
        write(self.root / updates.STATE_FILE, state)
        self.updater = self.make()
        self.assertEqual(self.step()[0], 'rolled_back')
        self.assertIsNone(pointer_record(self.root))
        self.assertEqual(self.updater.s['phase'], 'IDLE')

    def test_second_updater_does_not_act(self):
        lock = Lock(self.root / updates.LOCK_FILE)
        self.assertTrue(lock.acquire())
        self.addCleanup(lock.release)
        self.source.tag('4.0.0', 2)
        self.assertEqual(self.step(), ['locked'])
        self.assertEqual(self.source.staged, [])

    def test_crash_before_restart_request_repeats_it_and_restarts_the_trial(self):
        self.source.tag('4.0.0', 2)
        with patch.object(updates, '_write_pointer', side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.updater.step()
        self.assertEqual(self.switches, [])
        self.now += 10 * updates.TRIAL_SECONDS    # the computer was off for a while
        self.verdict = None
        self.updater = self.make()
        self.assertEqual(self.step(), ['trial'])
        self.assertEqual(self.switches, ['engine/4.0.0'])
        self.assertEqual(self.step(), ['trial'])
        self.assertEqual(self.switches, ['engine/4.0.0'], 'asked once')

    def test_crash_after_rollback_before_restart_request(self):
        self.source.tag('4.0.0', 2)
        self.updater.step()
        self.verdict = False
        with patch.object(Updater, '_switched', side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.updater.step()
        self.updater = self.make()
        self.updater.step()
        self.assertEqual(self.switches, ['engine/4.0.0', 'engine/4.0.0-rc1'])

    def test_version_not_selected_is_never_confirmed(self):
        self.source.tag('4.0.0', 2)
        self.updater.step()
        (self.root / updates.POINTER_FILE).unlink()
        with patch.object(updates, '_write_pointer', side_effect=PermissionError('in use')):
            results = self.updater.step()
            self.assertEqual(self.kinds(results), ['retry_later'])
            self.assertIn('no permission', results[0].message)
            self.assertEqual(self.updater.step()[0].message, '', 'announced once')
        self.assertEqual(self.step(), ['updated'])
        self.assertEqual(pointer_record(self.root)['tag'], 'engine/4.0.0')

    def test_rollback_pointer_in_use_is_tried_again(self):
        self.source.tag('4.0.0', 2)
        self.updater.step()
        self.verdict = False
        with patch.object(updates, '_write_pointer', side_effect=PermissionError('in use')):
            self.assertEqual(self.step(), ['retry_later'])
        self.assertEqual(self.step(), ['rolled_back'])
        self.assertIsNone(pointer_record(self.root))


class JournalNotAccessible(Base):
    def test_journal_not_writable_does_not_switch_or_raise(self):
        self.source.tag('4.0.0', 2)
        self.p1.busy = True
        self.updater.step()
        self.p1.busy = False
        with patch.object(updates, 'write', side_effect=OSError(errno.ENOSPC, 'disk full')):
            results = self.updater.step()
        self.assertEqual(self.kinds(results), ['retry_later'])
        self.assertIn('could not be read or written', results[0].message)
        self.assertIsNone(pointer_record(self.root))
        self.assertEqual(self.switches, [])
        self.assertEqual(self.step(), ['installing'])

    def test_journal_not_readable_is_not_replaced(self):
        self.source.tag('4.0.0', 2)
        self.updater.step()
        before = (self.root / updates.STATE_FILE).read_bytes()
        with patch.object(updates, 'read', side_effect=PermissionError('denied')):
            self.updater = self.make()
            self.assertEqual(self.step(), ['retry_later'])
        self.assertEqual((self.root / updates.STATE_FILE).read_bytes(), before)
        self.assertEqual(self.step(), ['updated'])


class Compatibility(Base):
    def test_journal_replaced_by_a_newer_one_while_running(self):
        newer = {'schema': 2, 'phase': 'SOMETHING'}
        write(self.root / updates.STATE_FILE, newer)      # after self.updater was created
        self.source.tag('4.0.0', 2)
        self.assertEqual(self.step(), ['unsupported'])
        self.assertEqual(read(self.root / updates.STATE_FILE), newer)

    def test_incomplete_records_do_not_stop_updates(self):
        for phase in ('TRIAL', 'PENDING', 'ROLLBACK'):
            write(self.root / updates.STATE_FILE, {'schema': 1, 'phase': phase, 'current': 'x', 'pending': {}})
            self.step()
            self.assertEqual(self.updater.s['phase'], 'IDLE', phase)

    def test_old_journal_with_missing_keys(self):
        write(self.root / updates.STATE_FILE, {'schema': 1, 'phase': 'IDLE'})
        self.source.tag('4.0.0', 2)
        self.updater = self.make()
        self.assertEqual(self.step(), ['available', 'installing'])

    def test_damaged_journal_is_set_aside(self):
        (self.root / updates.STATE_FILE).write_text('{broken', encoding='utf-8')
        self.updater = self.make()
        self.assertEqual(self.updater.s['phase'], 'IDLE')
        self.assertTrue(list(self.root.glob(updates.STATE_FILE + '.damaged-*')))

    def test_newer_journal_is_never_overwritten(self):
        newer = {'schema': 2, 'phase': 'SOMETHING'}
        write(self.root / updates.STATE_FILE, newer)
        self.updater = self.make()
        self.assertEqual(self.step(), ['unsupported'])
        self.assertEqual(json.loads((self.root / updates.STATE_FILE).read_text()), newer)

    def test_no_pointer_or_bad_pointer_uses_base(self):
        base = self.root.parent / 'base'
        self.assertEqual(engine_directory(self.root, base), base)
        write(self.root / updates.POINTER_FILE, {'tag': 'engine/4.0.0', 'path': str(self.root / 'missing')})
        self.assertEqual(engine_directory(self.root, base), base)
        (self.root / updates.POINTER_FILE).write_text('nonsense', encoding='utf-8')
        self.assertEqual(engine_directory(self.root, base), base)


class Prune(Base):
    def test_removes_unused_versions_and_leaves_folders_in_use(self):
        for i, v in enumerate(('4.0.0', '4.0.1', '4.0.2'), 1):
            self.source.tag(v, i)
            self.now = self.updater.s['next_check']
            self.updater.step(), self.updater.step()
        self.assertEqual(pointer_record(self.root)['tag'], 'engine/4.0.2')
        other = self.source.engines / 'notes'
        other.mkdir()
        real_rename = Path.rename

        def rename(path, target):
            if path.name.startswith('4.0.0-'):
                raise PermissionError('in use')   # as on Windows while a program runs from it
            return real_rename(path, target)
        with patch.object(Path, 'rename', rename):
            removed = self.updater.prune()
        self.assertEqual(removed, [])               # 4.0.0 in use; 4.0.1 kept as the last version
        names = sorted(p.name.split('-')[0] for p in self.source.engines.iterdir())
        self.assertEqual(names, ['4.0.0', '4.0.1', '4.0.2', 'notes'])
        self.assertEqual([n.split('-')[0] for n in self.updater.prune()], ['4.0.0'])

    def test_no_prune_during_trial(self):
        self.source.tag('4.0.0', 2)
        self.verdict = None
        self.updater.step()
        self.assertEqual(self.updater.prune(), [])


class Messages(unittest.TestCase):
    def test_texts(self):
        self.assertEqual(updates.message_available('engine/4.0.1'),
                         'A new version 4.0.1 is available, it will be installed after the current task.')
        self.assertEqual(updates.message_updated({'tag': 'engine/4.0.1'}), 'Updated to 4.0.1.')
        self.assertEqual(updates.message_rolled_back('engine/4.0.1', 'engine/4.0.0'),
                         'The update to 4.0.1 did not work. Went back to version 4.0.0. '
                         'Your projects were not changed.')
        for text in (updates.message_waiting('4.0.1', ('a',)), updates.message_installing('4.0.1')):
            for jargon in ('SHA', 'tag', 'gate', 'worktree', 'engine/'):
                self.assertNotIn(jargon, text)


if __name__ == '__main__':
    unittest.main()
