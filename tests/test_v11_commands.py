"""V11: ork update, ork settings, the menu, the project wizard, and which version runs the commands."""
import contextlib
import io
import json
import os
import unittest
from pathlib import Path
from unittest.mock import patch

from test_v03_support import FakeProc, V03Case  # noqa: I001  (sets up the test environment first)
from test_v04_menu import Keys
from test_v06_wizard import WizardCase
from test_v11a_updater import FakeSource
from orchestrator import cli
from orchestrator.core.multiproject import RUNNING, STOPPED, UNKNOWN, ProjectStatus
from orchestrator.ui import commands, home, updates
from orchestrator.ui.home import installation_folder
from supervisor_runtime import updates as engine_updates
from supervisor_runtime.local import Lock, read, write


def make_engine(folder, version='4.0.0-rc1'):
    (folder / 'orchestrator').mkdir(parents=True, exist_ok=True)
    (folder / 'orchestrator' / '__init__.py').write_text(f"__version__ = '{version}'\n", encoding='utf-8')
    return folder


class Installed:
    """Adds an installation with settings of the updates and published versions in memory."""

    def set_up_engine(self, **settings):
        self.engine = make_engine(self.root / 'engine')
        write(self.engine / '.orchestrator-install.json', {'version': '4.0.0-rc1'})
        write(self.engine / 'supervisor.json', {**updates.new_settings(self.engine), **settings})
        self.source = FakeSource(updates.runtime(self.engine))
        channel = patch('supervisor_runtime.releases.ReleaseChannel', lambda *a, **kw: self.source)
        channel.start()
        self.addCleanup(channel.stop)

    def settings(self):
        return read(self.engine / 'supervisor.json')

    def journal(self):
        return read(updates.runtime(self.engine) / engine_updates.STATE_FILE)

    def selected(self):
        record = engine_updates.pointer_record(updates.runtime(self.engine))
        return record and record['tag']


class Update(Installed, V03Case):
    def setUp(self):
        super().setUp()
        self.set_up_engine()

    def busy(self, jobs):
        """The project is running (this process holds its lock)."""
        lock = Lock(self.instance / 'instance.lock')
        self.assertTrue(lock.acquire())
        self.addCleanup(lock.release)
        self.write_state('heartbeat.json', {'epoch': self.clock.now(), 'jobs': jobs, 'pid': None})
        home_settings = self.system().settings
        home_settings.parent.mkdir(parents=True, exist_ok=True)
        home_settings.write_text(json.dumps({'default_instance': str(self.instance)}), encoding='utf-8')

    def test_installs_now(self):
        self.source.tag('4.0.0', 1)
        self.assertEqual(self.orch_default('update'), 0, self.text)
        self.assertIn('A new version 4.0.0 is available', self.text)
        self.assertIn('Version 4.0.0 is installed and will be tried as soon as a project works with it.', self.text)
        self.assertIn('goes back to version 4.0.0-rc1 by itself', self.text)
        self.assertNotIn('Updated to', self.text)          # nothing has worked with it yet
        self.assertEqual(self.selected(), 'engine/4.0.0')
        self.assertEqual(self.journal()['phase'], 'TRIAL')
        self.assertEqual(self.orch_default('update'), 0)
        self.assertIn('will be tried as soon as a project works with it', self.text)

    def test_check_only_looks(self):
        self.source.tag('4.0.0', 1)
        self.assertEqual(self.orch_default('update', '--check'), 0, self.text)
        self.assertIn('Version 4.0.0 is available. This is version 4.0.0-rc1.', self.text)
        self.assertEqual(self.source.staged, [])
        self.assertIsNone(self.journal())
        self.assertIsNone(self.selected())
        self.source.records.clear()
        self.assertEqual(self.orch_default('update', '--check'), 0)
        self.assertIn('You have the latest version', self.text)

    def test_not_during_a_step(self):
        self.source.tag('4.0.0', 1)
        self.busy(['T1'])
        self.assertEqual(self.orch_default('update'), 3, self.text)
        self.assertIn('a piece of work is in progress', self.text)
        self.assertIsNone(self.selected())

    def test_not_when_the_project_does_not_say_what_it_does(self):
        self.source.tag('4.0.0', 1)
        self.busy(None)
        self.assertEqual(self.orch_default('update'), 3, self.text)
        self.assertIsNone(self.selected())

    def test_running_project_reads_the_result_in_its_log(self):
        self.source.tag('4.0.0', 1)
        self.busy([])
        self.assertEqual(self.orch_default('update'), 0, self.text)
        log = (self.instance / 'logs' / 'activity.log').read_text(encoding='utf-8')
        self.assertIn('INFO      A new version 4.0.0 is available, it will be installed after the current task.', log)
        self.assertIn('INFO      Installing version 4.0.0.', log)
        self.assertNotIn('Updated to', log)     # this engine still runs the version before

    def test_trial_that_fails(self):
        self.source.tag('4.0.0', 1)
        with patch.object(engine_updates.Updater, 'default_health', lambda self, record: False):
            self.assertEqual(self.orch_default('update'), 1)
        self.assertIn('Went back to version 4.0.0-rc1', self.text)
        self.assertIsNone(self.selected())

    def test_no_network(self):
        self.source.error = OSError('no route')
        for args in (['update'], ['update', '--check']):
            self.assertEqual(self.orch_default(*args), 1)
            self.assertIn('no internet connection', self.text)
            self.assertNotIn('Traceback', self.text)

    def test_works_with_the_automatic_updates_off_and_follows_the_channel(self):
        updates.change_settings(self.engine, auto=False)
        self.source.tag('4.0.1-rc1', 1)
        self.assertEqual(self.orch_default('update'), 0)
        self.assertIn('You have the latest version', self.text)
        updates.change_settings(self.engine, channel='preview')
        self.assertEqual(self.orch_default('update'), 0)
        self.assertEqual(self.selected(), 'engine/4.0.1-rc1')

    def test_a_copy_that_is_not_an_installation(self):
        (self.engine / 'supervisor.json').unlink()
        for args in (['update'], ['settings'], ['settings', '--auto-update', 'on']):
            self.assertEqual(self.orch_default(*args), 1)
            self.assertIn('does not update itself', self.text)

    def test_help_names_the_commands(self):
        self.assertEqual(self.orch_default('help'), 0)
        self.assertIn('ork update', self.text)
        self.assertIn('--auto-update on|off --update-channel stable|preview', self.text)


class Settings(Installed, V03Case):
    def setUp(self):
        super().setUp()
        self.set_up_engine()

    def test_defaults_and_changes(self):
        self.assertEqual(self.orch_default('settings'), 0)
        self.assertIn('Automatic updates: on, stable (finished versions only)', self.text)
        self.assertEqual(self.orch_default('settings', '--auto-update', 'off'), 0)
        self.assertIn('Automatic updates: off', self.text)
        self.assertEqual(self.orch_default('settings', '--auto-update', 'on', '--update-channel', 'preview'), 0)
        policy = updates.read_policy(self.engine)
        self.assertEqual((policy.auto, policy.channel, policy.check_seconds), (True, 'preview', 3600))
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.orch_default('settings', '--update-channel', 'nightly')

    def test_interval(self):
        for value, seconds in ((7200, 7200), (5, updates.MIN_CHECK_SECONDS)):
            write(self.engine / 'supervisor.json', {**self.settings(), 'release_poll_seconds': value})
            self.assertEqual(updates.read_policy(self.engine).check_seconds, seconds)

    def test_damaged_settings_switch_the_updates_off(self):
        path = self.engine / 'supervisor.json'
        for text in ('{', '[]', '{"auto_update": "yes"}', '{"update_channel": "nightly"}',
                     '{"release_poll_seconds": "1h"}', '{"repository": 5}'):
            with self.subTest(text=text):
                path.write_text(text, encoding='utf-8')
                self.assertFalse(updates.read_policy(self.engine).auto)
                self.assertEqual(self.orch_default('settings'), 0)
                self.assertIn('could not be read', self.text)
                self.assertEqual(self.orch_default('settings', '--update-channel', 'stable'), 0)
                self.assertFalse(updates.read_policy(self.engine).auto, 'turned on without being asked')
                self.assertFalse(updates.read_policy(self.engine).damaged)
                self.assertEqual(path.with_name('supervisor.json.damaged').read_text(encoding='utf-8'), text)

    def test_the_file_of_rc7_with_only_the_old_names_is_understood(self):
        write(self.engine / 'supervisor.json', {'repository': 'https://example.invalid/x.git',
                                                'release_poll_seconds': 3600, 'health_seconds': 30})
        policy = updates.read_policy(self.engine)
        self.assertEqual((policy.auto, policy.channel, policy.repository),
                         (True, 'stable', 'https://example.invalid/x.git'))

    def test_menu(self):
        self.assertEqual(self.ork('menu', stdin=Keys('7', '2', '3', '0')), 0)
        self.assertIn('Automatic updates of Orchestrator (all projects): on, stable', self.text)
        self.assertIs(self.settings()['auto_update'], False)
        self.assertEqual(self.ork('menu', stdin=Keys('7', '2', '2', '0')), 0)
        self.assertEqual((self.settings()['auto_update'], self.settings()['update_channel']), (True, 'preview'))
        self.assertEqual(self.ork('menu', stdin=Keys('7', '2', '', '0')), 0)
        self.assertIn('Nothing was changed', self.text)
        (self.engine / 'supervisor.json').unlink()
        self.assertEqual(self.ork('menu', stdin=Keys('7', '2', '', '0')), 0)
        self.assertIn('is not a choice here', self.text)


class Wizard(Installed, WizardCase):
    def new_project(self, *args):
        return self.new('--name', 'My app', '--storage', 'local', '--yes', *args)

    def test_options(self):
        self.set_up_engine()
        self.assertEqual(self.new_project('--auto-update', 'off'), 0, self.text)
        self.assertIs(self.settings()['auto_update'], False)
        self.assertEqual(self.settings()['update_channel'], 'stable')

    def test_creates_the_missing_settings_with_the_paths_of_this_computer(self):
        self.set_up_engine()
        (self.engine / 'supervisor.json').unlink()
        self.assertEqual(self.new_project('--update-channel', 'preview'), 0, self.text)
        data = self.settings()
        self.assertEqual((data['auto_update'], data['update_channel']), (True, 'preview'))
        self.assertEqual(data['runtime'], str(self.engine / 'updates'))
        self.assertEqual(data['python'], '/usr/bin/python3')
        self.assertEqual(data['git'], '/bin/git')

    def test_a_copy_that_is_not_installed_gets_no_settings(self):
        self.assertEqual(self.new_project('--auto-update', 'on'), 0, self.text)
        self.assertIn('does not update itself', self.text)
        self.assertFalse((self.root / 'engine' / 'supervisor.json').exists())

    def test_asked_once_for_all_the_projects(self):
        self.set_up_engine()
        answers = ('2', '', 'y', '', '', '', '', '')      # folder, assistants, coders, autonomy, check
        self.assertEqual(self.orch_default('new-project', stdin=Keys('One', *answers, '3', '')), 0, self.text)
        self.assertEqual(self.text.count('install its new versions by itself'), 1)
        self.assertIs(self.settings()['auto_update'], False)
        self.assertEqual(self.orch_default('new-project', stdin=Keys('Two', *answers, '', 'n', '')), 0, self.text)
        self.assertNotIn('install its new versions by itself', self.text)
        self.assertIs(self.settings()['auto_update'], False)

    def test_nothing_is_saved_without_the_final_yes(self):
        self.set_up_engine()
        before = self.settings()
        keys = Keys('One', '2', '', 'y', '', '', '', '', '', '3', 'n')
        self.assertEqual(self.orch_default('new-project', stdin=keys), 0, self.text)
        self.assertIn('Nothing was created', self.text)
        self.assertEqual(self.settings(), before)


class WhichVersion(Installed, V03Case):
    """After an update the commands of the person are those of the new version."""

    def setUp(self):
        super().setUp()
        self.set_up_engine()
        self.source.tag('4.0.0', 1)
        self.record = self.source.stage(self.source.records[0])
        self.root_updates = updates.runtime(self.engine)
        self.calls = []

    def run_ork(self, *argv, interrupt=0):
        calls, left = self.calls, [interrupt]

        class Proc:
            def __init__(self, command, env):
                calls.append((command, env))

            def wait(self):
                if left[0]:
                    left[0] -= 1
                    raise KeyboardInterrupt
                return 7
        return updates.run_selected_version(self.engine, ['ork', *argv], popen=Proc)

    def select(self, **journal):
        write(self.root_updates / engine_updates.POINTER_FILE, self.record)
        write(self.root_updates / engine_updates.STATE_FILE, {'schema': 1, 'current': self.record, **journal})

    def test_base_version_until_an_update(self):
        self.assertIsNone(self.run_ork('status'))
        self.assertEqual(self.calls, [])

    def test_new_version_with_its_own_code_first(self):
        self.select()
        self.assertEqual(self.run_ork('status', '--instance', 'x', interrupt=2), 7)
        command, env = self.calls[0]
        self.assertEqual(command[-5:], ['orchestrator', 'ork', 'status', '--instance', 'x'])
        self.assertEqual(env['PYTHONPATH'].split(os.pathsep)[0], self.record['path'])
        self.assertIsNone(self.run_ork('update'), 'an update never depends on the version it installed')

    def test_not_a_version_on_trial(self):
        self.select(phase='TRIAL', previous={'tag': 'engine/4.0.0-rc1', 'path': None})
        self.assertIsNone(self.run_ork('status'))

    def test_a_version_that_is_gone(self):
        self.select()
        (Path(self.record['path']) / 'orchestrator' / '__init__.py').unlink()
        self.assertIsNone(self.run_ork('status'))

    def test_a_source_copy_never_looks(self):
        (self.engine / 'supervisor.json').unlink()
        self.select()
        self.assertIsNone(self.run_ork('status'))

    def test_a_downloaded_version_knows_its_installation(self):
        self.assertEqual(installation_folder(self.record['path']), self.engine)
        self.assertEqual(installation_folder(self.engine), self.engine)
        elsewhere = make_engine(self.root / 'updates' / 'engines' / '4.0.0-x')
        self.assertEqual(installation_folder(elsewhere), elsewhere)

    def test_supervise_without_settings_is_the_one_of_version_3(self):
        (self.engine / 'supervisor.json').unlink()
        self.assertIsNone(updates.supervise_managed(self.engine, self.instance))

    def test_supervise_never_starts_a_second_engine(self):
        for name in ('supervisor.lock', 'instance.lock'):
            lock = Lock(self.instance / name)
            self.assertTrue(lock.acquire())
            with patch('builtins.print'):
                self.assertEqual(updates.supervise_managed(self.engine, self.instance), 3)
            lock.release()

    def test_the_rc7_program_explains_the_shared_file(self):
        from supervisor_runtime.manager import main
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit):
            main(['--config', str(self.engine / 'supervisor.json')])
        self.assertIn('ork start', err.getvalue())

    def test_command_line_entry(self):
        with patch.object(updates, 'run_selected_version', return_value=5) as run:
            self.assertEqual(cli.main(['ork', 'status']), 5)
        self.assertEqual(run.call_args[0][1], ['ork', 'status'])


class LookAtProjects(V03Case):
    """Which projects count, and when one is certainly not in the middle of a step."""

    def setUp(self):
        super().setUp()
        self.base = make_engine(self.root / 'engine')
        self.settings = self.root / 'none.json'

    def look(self, engine=STOPPED, busy=False, problems=(), alive=False):
        status = ProjectStatus('Demo', self.instance, engine, busy, detail='x', problems=problems)
        with patch.object(updates, 'project_status', return_value=status):
            return updates.look(self.instance, clock=self.clock.now, pid_alive=lambda pid: alive)

    def test_running(self):
        self.write_state('heartbeat.json', {'jobs': []})
        self.assertIs(self.look(RUNNING).busy, False)
        self.assertIs(self.look(RUNNING, True).busy, True)
        self.write_state('heartbeat.json', {})
        self.assertIsNone(self.look(RUNNING).busy)
        self.assertTrue(self.look(RUNNING).running)

    def test_a_computer_that_was_turned_off_does_not_block_the_updates(self):
        self.write_state('service.json', {'pid': 5, 'status': 'RUNNING'})
        self.assertIs(self.look(UNKNOWN, None).busy, False)
        self.assertIsNone(self.look(UNKNOWN, None, alive=True).busy)
        self.assertIsNone(self.look(UNKNOWN, None, problems=('damaged',)).busy)

    def test_a_program_of_a_step_that_may_still_run(self):
        self.write_state('processes/p.json', {'unexpected': True})
        self.assertIsNone(self.look(UNKNOWN, None).busy)

    def test_a_lock_that_is_held(self):
        lock = Lock(self.instance / 'instance.lock')
        self.assertTrue(lock.acquire())
        self.addCleanup(lock.release)
        self.assertIsNone(self.look(UNKNOWN, None).busy)

    def folders(self, alive=False, **env):
        return updates.project_folders(self.base, env, self.settings, lambda pid: alive)

    def test_folders(self):
        inside = self.base / 'instances' / 'one'
        inside.mkdir(parents=True)
        (inside / 'project.json').write_text('{}', encoding='utf-8')
        (self.base / 'instances' / 'notes').mkdir()
        users = self.base / '.orchestrator-users'
        users.mkdir()
        elsewhere = self.root / 'elsewhere'
        elsewhere.mkdir()
        gone = self.root / 'gone'
        for n, user in enumerate(({'instance': str(elsewhere), 'pid': 1}, {'instance': str(gone), 'pid': 2},
                                  {'instance': 5}, [])):
            (users / f'{n}.json').write_text(json.dumps(user), encoding='utf-8')
        (users / 'bad.json').write_text('{', encoding='utf-8')
        self.assertEqual(self.folders(ORCH_INSTANCE=str(self.instance)), [self.instance, inside, elsewhere])
        self.assertIn(gone, self.folders(alive=True))
        self.settings.write_text(json.dumps({'default_instance': str(inside)}), encoding='utf-8')
        self.assertEqual(self.folders(), [inside, elsewhere])

    def test_projects_with_the_same_name_are_told_apart(self):
        projects = updates.Projects(self.base, env={}, settings=self.settings)
        same = [updates.Shared(self.root / n, 'Demo', True, '', True, True) for n in 'ab']
        with patch.object(projects, 'states', return_value=same):
            self.assertEqual([p.name for p in projects()], ['Demo', 'Demo (2)'])


class StartWithDamagedState(V03Case):
    """The parent ends because state/service.json is damaged: ``ork start`` says what to do."""

    def test_the_reason_and_the_action_are_said(self):
        for text in ('{', '[]'):
            with self.subTest(text=text):
                path = self.instance / 'state' / 'service.json'
                path.parent.mkdir(exist_ok=True)
                path.write_text(text, encoding='utf-8')
                self.proc = FakeProc(code=2)
                self.assertEqual(self.ork('start', '--no-log-window'), 1)
                self.assertIn('Orchestrator could not start.', self.text)
                self.assertIn('state/service.json) is damaged', self.text)
                self.assertIn('then run: ork start', self.text)

    def test_a_good_state_is_not_blamed(self):
        self.proc = FakeProc(code=2)
        self.assertEqual(self.ork('start', '--no-log-window'), 1)
        self.assertNotIn('damaged', self.text)


class Texts(unittest.TestCase):
    def test_new_commands_are_known(self):
        self.assertIn('update', commands.COMMANDS)
        self.assertIn('settings', commands.COMMANDS)
        self.assertEqual(home.UPDATE_SETTINGS, 'supervisor.json')


if __name__ == '__main__':
    unittest.main()
