"""V40: help of each command, planned commands, spelling mistakes, start from a closed job, doctor.

Every program, window and folder is simulated (``commands.System``)."""
import io
import subprocess
from pathlib import Path

from test_v03_support import FakeProc, V03Case  # noqa: I001
from test_v07_support import installer
from orchestrator.core.util import INSTALL_MANIFEST
from orchestrator.ui import commands, doctor, updates
from orchestrator.ui.platform_open import open_log_window


class Help(V03Case):
    def test_each_command_explains_itself(self):
        expected = {'start': ('--no-log-window', '--approve-plan'), 'stop': ('--now', '--wait SECONDS'),
                    'log': ('--lines N', '--no-follow'), 'answer': ('Q-007', '--file'), 'update': ('--check',),
                    'settings': ('--auto-update', '--update-channel'),
                    'new-project': ('--name', '--storage', '--github-url', '--coder', '--autonomy', '--yes')}
        for name in commands.COMMANDS:
            for flag in ('--help', '-h'):
                with self.subTest(command=name, flag=flag):
                    self.assertEqual(self.orch_default(name, flag), 0)
                    self.assertTrue(self.text.startswith(f'usage: ork {name}'), self.text)
                    self.assertIn(commands.ABOUT[name].split()[0], self.text)
                    for part in expected.get(name, ()):
                        self.assertIn(part, self.text)
        self.assertEqual(self.popen_calls, [], 'help never starts anything')

    def test_every_option_has_an_explanation(self):
        parser = commands.parser()
        sub = next(a for a in parser._actions if hasattr(a, 'choices') and isinstance(a.choices, dict))
        self.assertEqual(set(sub.choices), set(commands.COMMANDS))
        for name, sp in sub.choices.items():
            for action in sp._actions:
                self.assertTrue(action.help, f'ork {name}: {action.option_strings or action.dest}')

    def test_help_works_without_the_required_words(self):
        self.assertEqual(self.orch_default('answer', '--help'), 0)  # the question number is missing on purpose
        self.assertEqual(self.orch_default('--help'), 0)
        self.assertIn('ork COMMAND --help', self.text)
        self.assertIn('(ork is the short name of orkestrator: type either one, they work the same)', self.text)

    def test_version(self):
        self.assertEqual(self.orch_default('--version'), 0)
        self.assertRegex(self.text, r'^Orkestrator \d')
        same = self.text
        self.orch_default('version')
        self.assertEqual(self.text, same)


class NotHereYet(V03Case):
    def test_planned_commands_say_when(self):
        for words in (('progress',), ('report', '--open'), ('progress', '--help'), ('start', '--resume'),
                      ('start', '--resume', 'S-001'), ('--resume',)):
            with self.subTest(words=words):
                self.assertEqual(self.ork(*words), 2)
                self.assertIn('it will be available in 4.0 rc2', self.text)
                self.assertNotIn('usage:', self.text)
        self.assertEqual(self.popen_calls, [])

    def test_an_answer_can_contain_these_words(self):
        (self.instance / 'questions').mkdir()
        self.assertNotEqual(self.ork('answer', 'Q-001', 'progress'), 2)
        self.assertNotIn('rc2', self.text)

    def test_unknown_command(self):
        self.assertEqual(self.ork('strat'), 2)
        self.assertIn('"strat" is not an Orkestrator command. Did you mean: ork start? See: ork help', self.text)
        self.assertEqual(self.ork('zzzz'), 2)
        self.assertIn('"zzzz" is not an Orkestrator command. See: ork help', self.text)


class StartFromAClosedJob(V03Case):
    """Some Windows terminals end everything they started when they close."""
    platform = 'win32'

    def start(self, leaves):
        def popen(argv, **kw):
            if kw['creationflags'] & commands.CREATE_BREAKAWAY_FROM_JOB and not leaves:
                raise PermissionError(5, 'Access is denied')
            return FakeProc()
        self.out.seek(0)
        self.out.truncate()
        with open(self.root / 'console.log', 'ab') as log:
            commands.spawn_engine(self.system(popen=popen), ['python'], log)
        return self.text

    def test_warning_only_when_the_window_must_stay_open(self):
        self.assertEqual(self.start(leaves=True), '')
        self.assertIn('Keep this window open, or start Orkestrator from a normal Command Prompt', self.start(leaves=False))

    def test_no_warning_if_nothing_started(self):
        def popen(argv, **kw):
            raise FileNotFoundError(2, 'missing')
        with open(self.root / 'console.log', 'ab') as log, self.assertRaises(FileNotFoundError):
            commands.spawn_engine(self.system(popen=popen), ['python'], log)
        self.assertEqual(self.text, '')


class Doctor(V03Case):
    def checks(self, **over):
        return list(commands.doctor_checks(self.system(**over)))

    def test_linux_names_the_program_of_this_computer(self):
        self.assertEqual(doctor.LINUX_GIT, installer.LINUX_GIT, 'same table as the installation')
        for manager, command in installer.LINUX_GIT:
            self.which_map = {manager: '/usr/bin/' + manager}
            fix = next(f for level, text, f in self.checks() if text.startswith('git is missing'))
            self.assertEqual(fix, f'Install it with: {command}')
        self.which_map = {}
        fix = next(f for level, text, f in self.checks() if text.startswith('git is missing'))
        self.assertIn('https://git-scm.com/downloads', fix)

    def mac(self, git, tools):
        ran = []

        def run(argv, **kw):
            ran.append(argv[0])
            return subprocess.CompletedProcess(argv, 0 if tools or argv[0] != 'xcode-select' else 2, '', '')
        self.which_map = {'git': git} if git else {}
        found = [(level, text, fix) for level, text, fix in self.checks(platform='darwin', run=run)
                 if 'git' in text and level != 'WARN']
        return found, ran

    def test_macos_without_the_tools_of_apple(self):
        found, ran = self.mac('/usr/bin/git', tools=False)
        self.assertEqual(len(found), 1)
        level, text, fix = found[0]
        self.assertEqual(level, 'ERROR')
        self.assertIn("Apple's developer tools are missing", text)
        self.assertIn('xcode-select --install', fix)
        self.assertNotIn('/usr/bin/git', ran, 'it would only open an installation window')

    def test_macos_with_a_working_git(self):
        self.assertEqual([x[:2] for x in self.mac('/usr/bin/git', tools=True)[0]], [('OK', 'git is installed')])
        found, ran = self.mac('/opt/homebrew/bin/git', tools=False)     # it does not need the tools of Apple
        self.assertEqual([x[:2] for x in found], [('OK', 'git is installed')])
        self.assertNotIn('xcode-select', ran)

    def make_installation(self, folder):
        folder.mkdir(parents=True)
        (folder / INSTALL_MANIFEST).write_text('{}', encoding='utf-8')
        return folder

    def test_an_installation_in_the_earlier_folder_is_named_and_keeps_working(self):
        old = self.make_installation(self.home / 'Orchestrator')
        inside = [t for level, t, fix in self.checks(engine=old) if 'nothing has to be moved' in t]
        self.assertEqual(len(inside), 1)
        self.assertIn(str(old), inside[0])
        beside = [(level, t) for level, t, fix in self.checks() if 'An earlier installation' in t]
        self.assertEqual([level for level, _ in beside], ['OK'])
        self.assertIn(str(old), beside[0][1])

    def test_nothing_is_said_without_an_earlier_installation(self):
        (self.home / 'Orchestrator').mkdir()        # a folder with that name is not an installation
        self.make_installation(self.root / 'engine')
        self.assertFalse([t for _, t, _ in self.checks() if 'earlier' in t])


class LogWindow(V03Case):
    def test_the_reason_is_in_plain_words(self):
        for error, words in ((FileNotFoundError(2, 'x'), 'a program it needs was not found'),
                             (PermissionError(13, 'x'), 'this computer did not allow it'),
                             (ValueError('x'), 'the program for it did not start')):
            def popen(argv, **kw):
                raise error
            opened, text = open_log_window(self.instance, platform='win32', which=lambda n: None, popen=popen, env={},
                                           python='python', engine=Path(self.root), sleep=lambda s: None)
            self.assertFalse(opened)
            self.assertIn(words, text)
            self.assertNotIn(type(error).__name__, text)


class UpdateAddress(V03Case):
    NEW = 'https://github.com/DGPhoto/Orkestrator.git'
    OLD = 'https://github.com/DGPhoto/Orchestrator.git'

    def test_new_and_earlier_address(self):
        self.assertEqual(updates.new_settings(self.root)['repository'], self.NEW)
        kept = updates.new_settings(self.root, previous={'repository': self.OLD, 'auto_update': False})
        self.assertEqual((kept['repository'], kept['auto_update']), (self.NEW, False))
        updates.write_json(updates.settings_file(self.root), kept | {'repository': self.OLD})
        self.assertEqual(updates.read_policy(self.root).repository, self.NEW)

    def test_an_address_chosen_by_the_person_stays(self):
        mine = 'https://example.invalid/mine.git'
        self.assertEqual(updates.new_settings(self.root, previous={'repository': mine})['repository'], mine)
        updates.write_json(updates.settings_file(self.root), updates.new_settings(self.root, previous={'repository': mine}))
        self.assertEqual(updates.read_policy(self.root).repository, mine)


if __name__ == '__main__':
    import unittest
    unittest.main()
