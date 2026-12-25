"""V27 (after V31 and V32): the macOS installation steps and the GitHub setup in the beginner guides.

The screens of the guides are compared with what the real installer and the real wizard print, driven
with fake programs (no AI tool, no gh, no network, no browser, nothing outside a temporary folder):

- macOS: the "Open Anyway" step of macOS 15 or newer is in both guides, and the download-mark screen is
  what ``install.allow_double_click`` prints on a simulated Mac;
- GitHub (the recommended choice): the screens for a new, empty repository (browser path and gh path),
  the question about the files of the first version and the confirmation before files go online are the
  wizard's own output; answering n to that confirmation creates and publishes nothing.
"""
import io
import re
import tempfile
import unittest
from pathlib import Path

from test_v06_wizard import Result, WizardCase  # noqa: I001  (sets up the test environment first)
from test_v04_menu import Keys
from test_v07_support import installer
from test_v27_guides import GUIDES, blocks, read, sections

URL = 'https://github.com/your-name/my-second-project'
NAME = 'My second project'
# What the reader types, shown after the question on the same line (the terminal shows it there).
TYPED = ('y', URL, '~/MyApp')


def guide_sections():
    return {lang: dict((s[0], s[2]) for s in sections(read(path))) for lang, path in GUIDES.items()}


def screen(body, marker_line):
    """The lines of the one text block of ``body`` that holds ``marker_line``."""
    found = [text for kind, text in blocks(body) if kind == 'text' and marker_line in text.splitlines()]
    if len(found) != 1:
        raise AssertionError(f'expected one screen with "{marker_line}", found {len(found)}')
    return found[0].splitlines()


def printed(line):
    """The line as the program prints it: without what the reader typed after the question."""
    for answer in TYPED:
        if line.endswith(': ' + answer) or line.endswith('] ' + answer):
            return line[:-len(answer)].rstrip()
    return line.rstrip()


class MacOSInstallation(unittest.TestCase):
    """docs/V4-V07.md, "macOS: install.command cannot be opened": before any Orchestrator code runs."""

    STEPS = {'en': ('right-click (or Control-click) `install.command` and choose **Open**',
                    'choose **Open** again',
                    'On macOS 15 or newer', 'click **Done**',
                    '**System Settings → Privacy & Security**', '**Open Anyway**',
                    'Then double-click `install.command` again'),
             'it': ('clic destro (o Ctrl-clic) su `install.command` e scegli **Apri**',
                    'scegli di nuovo **Apri**',
                    'Su macOS 15 o successivi', 'fai clic su **Fine**',
                    '**Impostazioni di Sistema → Privacy e sicurezza**', '**Apri comunque**',
                    'fai di nuovo doppio clic su `install.command`')}

    def test_both_guides_have_the_open_anyway_step_in_the_installation(self):
        for lang, found in guide_sections().items():
            body = ' '.join(found['install'].split())  # lines are wrapped
            for step in self.STEPS[lang]:
                self.assertIn(step, body, lang)
            # In this order: right-click and Open first, Open Anyway only when that is not offered.
            positions = [body.index(step) for step in self.STEPS[lang]]
            self.assertEqual(positions, sorted(positions), lang)

    def test_the_installer_text_is_quoted_exactly(self):
        for lang, found in guide_sections().items():
            self.assertIn(installer.MAC_OPEN_STEPS, found['install'], lang)

    def mark_screen(self, answer):
        """What the installer prints on a simulated Mac whose Orchestrator files carry the download mark."""
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            target = home / 'Orchestrator'
            (target / 'launchers').mkdir(parents=True)
            (target / 'launchers' / 'Orchestrator.command').write_text('x', encoding='utf-8')
            (target / 'ork').write_text('x', encoding='utf-8')
            marks = {'on': True}
            calls = []

            class Executor:
                def capture(self, argv):
                    return (0, 'download mark\n') if marks['on'] else (1, '')

                def run(self, argv, env=None, cwd=None):
                    calls.append(argv)
                    marks['on'] = False
                    return 0

            out = io.StringIO()

            def ask(prompt):
                out.write(prompt + answer + '\n')
                return answer

            c = installer.Computer(platform='darwin', env={'NO_COLOR': '1'}, home=home, which=lambda name: None,
                                   executor=Executor(), ask=ask, out=out, version_info=(3, 12, 1),
                                   python='/usr/bin/python3', now=lambda: 0)
            s = installer.Session(c, type('Opts', (), {'yes': False})())
            installer.allow_double_click(s, target)
            return out.getvalue().replace(str(home), '~'), calls

    def test_the_download_mark_screen_is_the_real_one(self):
        shown, calls = self.mark_screen('y')
        self.assertEqual(len(calls), 1, 'the mark is removed after the yes')
        for lang, found in guide_sections().items():
            lines = screen(found['install'], '== Opening Orchestrator with a double-click (macOS)')
            self.assertIn('\n'.join(lines), shown, lang)
            self.assertIn('Remove this mark from the Orchestrator files in ~/Orchestrator? [y/n] y', lines, lang)

    def test_after_a_no_the_installer_shows_the_steps_quoted_in_the_guides(self):
        shown, calls = self.mark_screen('n')
        self.assertEqual(calls, [], 'nothing is changed after a no')
        self.assertIn(installer.MAC_OPEN_STEPS, shown)
        self.assertIn('Open Anyway', installer.MAC_OPEN_STEPS)


class GitHubSetup(WizardCase):
    """The recommended setup, on a new and empty repository."""

    def setUp(self):
        super().setUp()
        self.remotes[URL] = Result(0, '')  # a new repository made on the GitHub page: empty
        self.folder = self.home / 'MyApp'
        self.folder.mkdir()
        (self.folder / 'app.py').write_text('print("hello")\n', encoding='utf-8')
        (self.folder / 'notes.txt').write_text('ideas\n', encoding='utf-8')
        (self.folder / 'notes.txt.swp').write_text('x', encoding='utf-8')  # left out (section 9)
        (self.folder / '.~lock.plan.ods#').write_text('x', encoding='utf-8')

    def fake_run(self, argv, **kw):
        if Path(argv[0]).name == 'gh' and argv[1:3] == ['repo', 'create']:
            self.run_calls.append((list(argv), kw))
            url = f'https://github.com/your-name/{argv[3]}'
            self.remotes[url + '.git'] = Result(0, '')
            return Result(0, url + '\n')
        return super().fake_run(argv, **kw)

    def wizard(self, *keys):
        code = self.orch_default('new-project', stdin=Keys(*keys))
        return code, self.text.replace(str(self.home), '~')

    def assert_screen(self, output, marker_line):
        for lang, found in guide_sections().items():
            for line in screen(found['first-project'], marker_line):
                with self.subTest(lang=lang, line=line):
                    self.assertIn(printed(line), output)

    def with_gh(self, publish):
        self.which_map['gh'] = '/bin/gh'
        return self.wizard(NAME, '', '',     # GitHub, no repository yet
                           '', 'y',          # private (default), create it at the end
                           '~/MyApp',        # the first version: my files
                           '', '', '', '', '',  # agents, coders, autonomy, check
                           publish, 'y')     # put the files online, create the project

    def test_browser_path_with_an_empty_repository(self):
        code, output = self.wizard(NAME, '', '', URL, '', '', '', '', '', '', 'n')
        self.assertEqual(code, 0, output)
        self.assert_screen(output, 'Create the repository on the GitHub page. Fill it in like this:')
        self.assertIn('Nothing was created.', output)

    def test_gh_path_and_the_confirmation_before_files_go_online(self):
        code, output = self.with_gh('y')
        self.assertEqual(code, 0, output)
        self.assert_screen(output, 'Who can see the new repository?')
        self.assert_screen(output, 'These files of yours will be put online:')
        self.assertIn(['/bin/gh', 'repo', 'create', 'my-second-project', '--private'], self.calls('gh'))
        self.assertEqual(len([argv for argv in self.calls('git') if 'push' in argv]), 1)

    def test_no_to_the_publish_question_creates_and_publishes_nothing(self):
        code, output = self.with_gh('n')
        self.assertEqual(code, 0, output)
        self.assertIn('Nothing was created.', output)
        self.assertNotIn(['/bin/gh', 'repo', 'create', 'my-second-project', '--private'], self.calls('gh'))
        self.assertEqual([argv for argv in self.calls('git') if 'push' in argv], [])
        self.assertFalse((self.engine_instances / 'my-second-project').exists())
        for lang, found in guide_sections().items():
            body = ' '.join(found['first-project'].split())
            self.assertIn('`Nothing was created.`', body, lang)

    def test_the_public_warning_quoted_in_the_guides_is_the_real_one(self):
        source = read(Path(__file__).resolve().parents[1] / 'orchestrator' / 'ui' / 'wizard.py')
        quoted = 'Everybody on the Internet will be able to read them.'
        self.assertIn(f"'  {quoted}'", source)
        for lang, found in guide_sections().items():
            self.assertIn(f'`{quoted}`', ' '.join(found['first-project'].split()), lang)

    def test_the_guides_show_the_questions_the_wizard_asks(self):
        # Each of these is a step where the reader must answer: the guide shows it and says what to answer.
        needed = ('The repository can be used. It is empty: Orchestrator will put a first version in it.',
                  'If you already have files for this project, type their folder; press Enter to start with '
                  'a short description file (README):',
                  '(It is created at the end, when you confirm the whole project.)',
                  'Put these 2 files online? Type y for yes, n for no [y/N]: y')
        for lang, found in guide_sections().items():
            for line in needed:
                self.assertIn(line, found['first-project'], lang)
        self.assertNotRegex(guide_sections()['en']['first-project'], re.compile(r'^The repository can be used\.$', re.M))


if __name__ == '__main__':
    unittest.main()
