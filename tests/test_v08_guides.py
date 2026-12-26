"""V08: what the beginner guides and the README say, checked against the code. Files are only read."""
import argparse
import re
import unittest
from unittest.mock import patch

from test_v07_support import ROOT, installer  # noqa: I001  (sets up the test environment first)
import test_v27_guides as v27
from test_v27_guides import EMAIL, GUIDES, HOME_PATH, INLINE, README, SECTOR, blocks, quoted_commands, read
from test_v27_setup_steps import guide_sections
from orchestrator import cli
from orchestrator.core import storage
from orchestrator.ui import commands, wizard

DOCUMENT = ROOT / 'docs' / 'V4-V08.md'
LATER = re.compile(r'--resume\b|\bork (progress|report)\b|(?i:\brc ?2\b)|coming in|in arrivo', re.I)


def flat(text):
    return ' '.join(text.split())


def parser_of(main, *args):
    """The argparse parser that ``main`` builds. It stops there: nothing is parsed and nothing runs."""
    found = []

    def keep(parser, *a, **kw):
        found.append(parser)
        raise SystemExit
    with patch.object(argparse.ArgumentParser, 'parse_args', keep):
        try:
            main(*args)
        except SystemExit:
            pass
    return found[0]


def options(parser):
    return {o for a in parser._actions for o in a.option_strings if o.startswith('--')} - {'--help'}


class Guides(unittest.TestCase):
    def setUp(self):
        self.found = guide_sections()
        self.text = {lang: read(path) for lang, path in GUIDES.items()}

    def assert_says(self, section, **words):
        for lang, wanted in words.items():
            body = flat(self.found[lang][section])
            for text in wanted:
                self.assertIn(text, body, f'{lang}/{section}')

    def test_new_sections(self):
        for lang, found in self.found.items():
            self.assertEqual(list(found)[-2:], ['update', 'earlier-version'], lang)

    def test_the_screens_are_not_called_approximate(self):
        for lang, text in self.text.items():
            self.assertNotRegex(flat(text), r'may differ slightly|leggermente divers', lang)

    def test_only_what_is_in_this_release(self):
        for name, text in {**self.text, 'readme': read(README)}.items():
            self.assertIsNone(LATER.search(text), name)

    def test_every_option_of_the_installer_is_explained_and_exists(self):
        accepted = options(parser_of(installer.main, [], None))
        self.assertIn('--uninstall', accepted)
        for lang, found in self.found.items():
            table = set(re.findall(r'^\| `(--[a-z-]+)', found['update'], re.M))
            self.assertEqual(table, accepted, lang)

    def test_the_commands_of_version_3_exist(self):
        [sub] = [a for a in parser_of(cli.main, [])._actions if isinstance(a, argparse._SubParsersAction)]
        for lang, found in self.found.items():
            typed = [x for kind, body in blocks(found['earlier-version']) if kind == 'sh' for x in body.splitlines()]
            old = [x for x in typed if x.startswith('python3 -m orchestrator --instance "FOLDER" ')]
            used = {x.split('"FOLDER" ')[1].split()[0] for x in old}
            self.assertEqual(used, {'stop', 'status', 'supervise', 'task', 'integration'}, lang)
            self.assertLessEqual(used, set(sub.choices), lang)

    def test_windows_and_macos_warnings(self):
        self.assert_says('install',
                         en=('**Extract All**', '"Windows protected your PC"', '**More info**', '**Run anyway**',
                             '**Terminal** can access files in your **Downloads** folder', 'Click **Allow**',
                             '`Operation not permitted`', 'It usually does not appear'),
                         it=('**Estrai tutto**', 'Windows protected your PC', '**Ulteriori informazioni**',
                             '**Esegui comunque**', '**Terminale** può accedere ai file nella cartella **Download**',
                             'Fai clic su **Consenti**', '`Operation not permitted`', 'Di solito non compare'))
        # The zip must be extracted before install.cmd starts, and install.cmd itself says so.
        self.assertIn('Extract All', read(ROOT / 'install.cmd'))
        for lang, found in self.found.items():
            body = flat(found['install'])
            self.assertLess(body.index('Extract All'), body.index('**Windows:** d'), lang)

    def test_with_github_there_is_no_folder_on_this_computer(self):
        self.assert_says('first-project', en=('there is **no project folder on this computer**', '**Download ZIP**'),
                         it=("**GitHub non c'è una cartella del progetto su questo computer**", '**Download ZIP**'))

    def test_the_menu_asks_nothing_before_start(self):
        self.assert_says('menu', en=('**Start (1) begins at once.**',), it=('**Start (1) parte subito.**',))

    def test_hand_changes_are_noticed_after_minutes(self):
        minutes = storage.DEFAULT_SCAN_SECONDS // 60
        self.assert_says('questions', en=(f'every {minutes} minutes',), it=(f'ogni {minutes} minuti',))

    def test_no_command_is_promised_for_the_choices_that_have_none(self):
        self.assert_says('problems', en=('this version has no command for them',),
                         it=("in questa versione non c'è un comando",))
        self.assert_says('first-project', en=('there is no command for that',), it=("non c'è un comando per farlo",))
        for name in ('settings', 'update'):
            self.assertIn(name, commands.COMMANDS)

    def test_the_email_of_git_can_be_any_word(self):
        self.assert_says('problems', en=('does not have to be a real email address',),
                         it=('non serve un indirizzo email vero',))

    def test_update_and_removal_say_what_is_kept(self):
        for lang, found in self.found.items():
            for text in (f'`{installer.KEPT}`', '`instances`', '`py install.py --uninstall`',
                         '`python3 install.py --uninstall`', '`install.cmd`', '`install.command`'):
                self.assertIn(text, flat(found['update']), lang)

    def test_version_3_has_backup_and_way_back(self):
        self.assert_says('earlier-version', en=('make a backup copy', 'Go back to version 3', 'at the same time', 'ORCH_INSTANCE'),
                         it=('fare una copia di sicurezza', 'Tornare alla versione 3', 'nello stesso momento',
                             'ORCH_INSTANCE'))

    def test_one_address_for_claude_code(self):
        found = {url for text in (*self.text.values(), read(README))
                 for url in re.findall(r'https://[^\s>)`]*claude[^\s>),`]*', text)}
        self.assertEqual(found, {wizard.AGENTS['claude']['install']})
        self.assertIn(found.pop(), commands.AGENT_FIX)


class Readme(unittest.TestCase):
    def setUp(self):
        self.text = read(README)

    def test_section_of_this_release(self):
        titles = re.findall(r'^## (.+)$', self.text, re.M)
        self.assertEqual(titles, ['Start here', 'Orkestrator 4.0', 'Technical documentation'])
        section = self.text[self.text.index('## Orkestrator 4.0'):self.text.index('## Technical documentation')]
        for wanted in ('release candidate', 'Windows 10 or 11', 'macOS', 'Linux', 'Python 3.10 or newer', 'git',
                       '`install.cmd`', '`install.command`', '`python3 install.py`', '\nork\n',
                       'https://github.com/DGPhoto/Orkestrator'):
            self.assertIn(wanted, section)
        self.assertNotIn('3.0.0-rc8', self.text)

    def test_warnings_of_windows_and_macos_are_next_to_the_installation(self):
        start, end = self.text.index('| Linux | type'), self.text.index('Then open a new terminal window')
        notes = flat(self.text[start:end])
        for wanted in ('"Windows protected your PC":** click **More info**, then **Run anyway**',
                       'right-click (or Control-click) it, choose **Open**, then **Open** again',
                       'macOS 15 or newer', '**System Settings → Privacy & Security**', '**Open Anyway**',
                       'Terminal can access your Downloads or Desktop folder:** click **Allow**',
                       'section 2 of the guide', 'docs/guide/QUICKSTART-EN.md', 'docs/guide/GUIDA-RAPIDA-IT.md'):
            self.assertIn(wanted, notes)
        self.assertIn('"Extract All"', self.text[:start])
        for lang, path in GUIDES.items():       # the section named by the README is the installation
            self.assertRegex(read(path), r'(?m)^## 2\. Install', lang)

    def test_links_and_files_exist(self):
        targets = [t for t in re.findall(r'\]\(([^)]+)\)', self.text) if not t.startswith('https://')]
        self.assertGreater(len(targets), 6)
        for target in targets + ['examples/generic', 'schemas', 'install.py', 'install.cmd', 'install.command']:
            self.assertTrue((ROOT / target).exists(), target)

    def test_commands_exist(self):
        parse = v27.CommandsExist('parse').parse     # not imported by name: its tests would run twice
        typed = [c for c in quoted_commands(self.text) if c.split(' ')[0] in ('ork', 'orkestrator')]
        self.assertGreater(len(typed), 5)
        for line in typed:
            parse(line)

    def test_python_is_called_by_a_name_that_exists(self):
        """On many Linux and macOS computers there is no ``python``: only the command of the tests names both."""
        for kind, body in blocks(self.text):
            self.assertNotRegex(body, r'(?m)^python ')
        named = [s for s in INLINE.findall(self.text) if s.startswith('python ')]
        self.assertEqual(named, ['python -m unittest discover -s tests -v'])


class TaskDocument(unittest.TestCase):
    def test_generic_and_without_personal_data(self):
        text = read(DOCUMENT)
        self.assertIsNone(SECTOR.search(text))
        self.assertIsNone(EMAIL.search(text))
        self.assertIsNone(HOME_PATH.search(text))
        for path in (ROOT / 'tests').glob('test_v08_*.py'):
            self.assertIsNone(SECTOR.search(read(path)), path.name)


if __name__ == '__main__':
    unittest.main()
