"""V27: beginner guides (first part of V08), English and Italian, and the "Start here" README section.

The guides are only read: no command is run, nothing is written, no real home folder is read.
Each command quoted in the guides is parsed with the real ``ork`` parser; the product texts that the
guides show (help, menu, wizard choices) are compared with the strings in the code.
"""
import contextlib
import getpass
import io
import re
import shlex
import unittest

import helpers  # noqa: F401  (audit guard: no real AI tools, no real home)
from test_v03_support import ROOT
from test_v22_identifiers import findings as identifier_findings
from orchestrator.ui import commands, menu, wizard

GUIDES = {'en': ROOT / 'docs' / 'guide' / 'QUICKSTART-EN.md', 'it': ROOT / 'docs' / 'guide' / 'GUIDA-RAPIDA-IT.md'}
README = ROOT / 'README.md'
# Sections required by the V27 mandate, by their language-independent marker.
REQUIRED = ('install', 'start-stop', 'log-window', 'menu', 'first-project', 'first-task', 'questions',
            'excluded-files', 'problems', 'privacy', 'glossary', 'coming')
COMING = 'coming'
SECTION = re.compile(r'^<!-- section: ([a-z-]+) -->\n## (.+)$', re.M)
FENCE = re.compile(r'^```(\w*)\n(.*?)^```$', re.M | re.S)
INLINE = re.compile(r'`([^`\n]+)`')
EMAIL = re.compile(r'[\w.+-]+@[\w-]+(\.[\w-]+)+')
# Home and temporary folders of a real computer (written in pieces so this file holds none of them).
HOME_PATH = re.compile('(?i)(' + '|'.join(('/' + 'home/\\w', '/' + 'Users/\\w', '[a-z]:\\\\' + 'Users\\\\',
                                           '/' + 'tmp/', '/' + 'var/folders/', '/' + 'private/')) + ')')
COMMAND_NAMES = ('ork', 'orchestrator')
# The only git commands in the guides: the "Author identity unknown" entry of "Common problems" (docs/V4-V27.md,
# finding 1). To be removed with that entry when the product gives the AI assistants an identity by itself.
GIT_ENTRY = {'en': '**git does not know your name', 'it': '**git non conosce il tuo nome'}
GIT_COMMANDS = ['git config --global user.name',
                'git config --global user.name "My Name"',
                'git config --global user.email "my-computer"',
                'git -C ~/Orchestrator/instances/my-first-project/worktrees/T01/repo reset',
                'git -C C:\\Orchestrator\\instances\\my-first-project\\worktrees\\T01\\repo reset']
# Orchestrator is generic software: no words of the health sector (in pieces: this file holds none either).
SECTOR = re.compile('(?i)' + '|'.join(('pat' + 'ient', 'paz' + 'ient', 'med' + 'ic', 'cli' + 'nic', 'sani' + 'tar',
                                       'health' + ' data', 'gd' + 'pr')))
# The wizard screen is real output: its example project name is the only text not checked.
WIZARD_EXAMPLE = re.compile(r'A short name you will recognise, for example "[^"\n]*"\.')


def read(path):
    return path.read_text(encoding='utf-8')


def sections(text):
    """[(marker, heading, body)] in order; body runs until the next marker."""
    found = list(SECTION.finditer(text))
    out = []
    for i, match in enumerate(found):
        end = found[i + 1].start() if i + 1 < len(found) else len(text)
        out.append((match.group(1), match.group(2), text[match.end():end]))
    return out


def blocks(text):
    return [(m.group(1), m.group(2)) for m in FENCE.finditer(text)]


def without_blocks(text):
    return FENCE.sub('', text)


def quoted_commands(text):
    """Commands the reader is told to type: lines of ``sh`` blocks and inline code starting with ork."""
    found = []
    for lang, body in blocks(text):
        if lang == 'sh':
            found += [line.strip() for line in body.splitlines() if line.strip()]
    for span in INLINE.findall(without_blocks(text)):
        if span.split(' ', 1)[0] in COMMAND_NAMES:
            found.append(span.strip())
    return found


def git_entry(lang, text):
    """The "Author identity unknown" entry: from its bold title to the next bold title of the section."""
    start = text.index(GIT_ENTRY[lang])
    return text[start:text.index('\n\n**', start)]


class GuideCase(unittest.TestCase):
    def setUp(self):
        self.text = {lang: read(path) for lang, path in GUIDES.items()}
        self.sections = {lang: sections(text) for lang, text in self.text.items()}


class SameSections(GuideCase):
    def test_both_guides_have_the_required_sections_in_the_same_order(self):
        ids = {lang: [s[0] for s in found] for lang, found in self.sections.items()}
        self.assertEqual(ids['en'], ids['it'])
        for marker in REQUIRED:
            self.assertIn(marker, ids['en'])
        self.assertEqual(ids['en'][-1], COMING, 'the "Coming in this release" section comes last')
        self.assertEqual(len(ids['en']), len(set(ids['en'])), 'each section once')

    def test_every_section_has_the_same_steps_and_the_same_screens(self):
        en, it = (dict((s[0], s[2]) for s in self.sections[lang]) for lang in ('en', 'it'))
        for marker, body in en.items():
            with self.subTest(section=marker):
                self.assertEqual(len(re.findall(r'^### ', body, re.M)), len(re.findall(r'^### ', it[marker], re.M)))
                # Commands to type and the screens shown are the same in both languages (the product speaks English).
                self.assertEqual(blocks(body), blocks(it[marker]))

    def test_headings_are_numbered_in_order(self):
        for lang, found in self.sections.items():
            numbers = [int(re.match(r'(\d+)\.', heading).group(1)) for _, heading, _ in found]
            self.assertEqual(numbers, list(range(1, len(found) + 1)), lang)

    def test_coming_section_lists_the_later_features_without_instructions(self):
        for lang, found in self.sections.items():
            heading, body = found[-1][1], found[-1][2]
            with self.subTest(lang=lang):
                self.assertIn('Coming in this release', heading)
                self.assertEqual(blocks(body), [], 'no commands to type yet')
                for item in ('--resume', 'ork progress', 'ork report'):
                    self.assertIn(item, body)


class CommandsExist(GuideCase):
    def parse(self, line):
        tokens = shlex.split(line)
        self.assertIn(tokens[0], COMMAND_NAMES, line)
        with contextlib.redirect_stderr(io.StringIO()) as err, contextlib.redirect_stdout(io.StringIO()):
            try:
                a = commands.parser().parse_args(tokens[1:])
            except SystemExit:
                self.fail(f'"{line}" is not accepted by the ork parser: {err.getvalue().strip()}')
        if a.cmd is not None:
            self.assertIn(a.cmd, commands.COMMANDS, line)
        return a

    def test_every_ork_command_quoted_in_the_guides_exists(self):
        for lang, found in self.sections.items():
            usable = ''.join(body for marker, _, body in found if marker != COMING)
            quoted = [c for c in quoted_commands(usable) if c.split(' ', 1)[0] in COMMAND_NAMES]
            self.assertGreater(len(quoted), 10, lang)
            names = set()
            for line in quoted:
                with self.subTest(lang=lang, command=line):
                    names.add(self.parse(line).cmd)
            for needed in ('start', 'stop', 'status', 'log', 'menu', 'new-project', 'questions', 'answer',
                           'doctor', 'help', 'pause', 'resume'):
                self.assertIn(needed, names, f'{lang}: the guide explains "ork {needed}"')

    def test_the_later_commands_are_not_offered_yet(self):
        # They appear only in the last section, as a list: the parser does not have them yet.
        for name in ('progress', 'report'):
            self.assertNotIn(name, commands.COMMANDS)
        for lang, found in self.sections.items():
            for marker, _, body in found:
                if marker != COMING:
                    self.assertNotRegex(body, r'\bork (progress|report)\b', f'{lang}/{marker}')
                    self.assertNotIn('--resume', body, f'{lang}/{marker}')

    def test_the_guides_never_ask_to_use_git_outside_the_identity_entry(self):
        for lang, text in self.text.items():
            text = text.replace(git_entry(lang, text), '')
            for line in quoted_commands(text):
                self.assertFalse(line.startswith('git '), f'{lang}: {line}')
            for span in INLINE.findall(without_blocks(text)):
                self.assertFalse(span.startswith('git '), f'{lang}: {span}')


class MissingGitIdentity(GuideCase):
    """On a computer where git has no name the first task stops: the guides say how to avoid it and how to go on."""

    def test_common_problems_has_the_entry_with_the_exact_commands(self):
        for lang, found in self.sections.items():
            with self.subTest(lang=lang):
                entry = git_entry(lang, dict((s[0], s[2]) for s in found)['problems'])
                typed = [c for c in quoted_commands(entry) if c.startswith('git ')]
                self.assertEqual(typed, GIT_COMMANDS)
                shown = ''.join(body for kind, body in blocks(entry) if kind == 'text')
                self.assertIn('Author identity unknown', shown, 'how to recognise the question')

    def test_the_files_are_released_before_the_answer(self):
        # Answering first opens another question ("Index non pulito"): the order matters.
        for lang, text in self.text.items():
            entry = git_entry(lang, text)
            answer = entry.index('ork answer Q-001 "Try again"')
            for command in GIT_COMMANDS[1:]:
                self.assertLess(entry.index(command), answer, f'{lang}: {command}')
            self.assertIn('Index non pulito', entry[answer:], lang)

    def test_the_first_task_section_points_to_the_entry_before_the_first_command(self):
        for lang, found in self.sections.items():
            body = dict((s[0], s[2]) for s in found)['first-task']
            before = ' '.join(body[:body.index('```')].split())
            self.assertIn(GIT_ENTRY[lang].strip('*'), before, lang)
            self.assertRegex(before, r'(section|sezione) 10\b', lang)

    def test_the_working_copy_folder_is_the_real_one(self):
        from orchestrator.core.pipeline import Pipeline
        fake = type('P', (), {'root': ROOT, 'task_dir': Pipeline.task_dir, 'repo_dir': Pipeline.repo_dir})()
        real = Pipeline.repo_dir(fake, 'T01').relative_to(ROOT).as_posix()
        self.assertIn(f'/{real} reset', GIT_COMMANDS[3])


class RealScreens(GuideCase):
    """The screens in the guides are the product's own texts, not invented ones."""

    def test_help_screen_is_the_real_one(self):
        for lang, text in self.text.items():
            self.assertIn(commands.HELP, text, lang)

    def test_menu_screen_is_the_real_one(self):
        lines = [f'  {key}) {title}' for key, title, *_ in menu.ITEMS]
        for lang, text in self.text.items():
            self.assertIn('\n'.join(lines), text, lang)

    def test_wizard_choices_are_the_real_ones(self):
        for lang, text in self.text.items():
            for mode, label in wizard.STORAGE_TEXT.items():
                self.assertIn(label, text, f'{lang}: storage {mode}')
            for level, line in wizard.AUTONOMY_TEXT.items():
                self.assertIn(f'{level}: {line}', text, f'{lang}: autonomy {level}')
            self.assertIn(wizard.GITHUB_NEW, text, lang)


class NothingPersonal(GuideCase):
    def test_no_email_home_path_or_personal_name(self):
        login = ''
        try:
            login = getpass.getuser()
        except Exception:  # no user name available: nothing more to check
            pass
        generic = {'root', 'runner', 'user', 'admin', 'human', 'test', 'build', 'demo', 'guest'}
        for lang, text in list(self.text.items()) + [('readme', read(README))]:
            with self.subTest(file=lang):
                self.assertIsNone(EMAIL.search(text), 'no email address')
                self.assertIsNone(HOME_PATH.search(text), 'no real home or temporary folder path')
                path = GUIDES.get(lang, README)
                self.assertEqual(identifier_findings(path, text), [], 'the V22 scan finds nothing either')
                if len(login) >= 4 and login.lower() not in generic:
                    self.assertNotRegex(text, r'(?i)(?<![\w-])' + re.escape(login) + r'(?![\w-])',
                                        'no user name of the computer that wrote or checks the guide')

    def test_privacy_section_warns_about_personal_and_customer_data(self):
        words = {'en': ('personal data', 'passwords', 'customer data', 'AI services'),
                 'it': ('dati personali', 'password', 'dati di clienti', 'servizi AI')}
        for lang, found in self.sections.items():
            body = ' '.join(dict((s[0], s[2]) for s in found)['privacy'].split())  # lines are wrapped
            for word in words[lang]:
                self.assertIn(word, body, lang)

    def test_the_local_folder_is_not_described_as_fully_offline(self):
        # Project files and task text always go to the AI services, whatever the storage.
        absolute = {'en': r'(?i)nothing (goes|is sent|leaves)[^.]*(online|computer)|never leaves? (this|your) computer',
                    'it': r'(?i)(nulla|niente) (va|viene inviato|esce)[^.]*(online|computer)'}
        warning = {'en': 'still send project files and task text to their online services: see section 11',
                   'it': 'inviano comunque i file del progetto e il testo dei task ai loro servizi online: vedi la sezione 11'}
        for lang, found in self.sections.items():
            text = ' '.join(self.text[lang].split())
            self.assertNotRegex(text, absolute[lang], lang)
            self.assertIn(warning[lang], ' '.join(dict((s[0], s[2]) for s in found)['first-project'].split()), lang)


class GenericSoftware(GuideCase):
    def test_no_reference_to_the_health_sector(self):
        texts = {lang: WIZARD_EXAMPLE.sub('', text) for lang, text in self.text.items()}
        texts['readme'] = read(README)
        texts['task document'] = read(ROOT / 'docs' / 'V4-V27.md')
        texts['this test'] = read(ROOT / 'tests' / 'test_v27_guides.py')
        for name, text in texts.items():
            with self.subTest(file=name):
                found = [f'{n}: {line}' for n, line in enumerate(text.splitlines(), 1) if SECTOR.search(line)]
                self.assertEqual(found, [])

    def test_the_wizard_example_is_the_real_one(self):
        source = read(ROOT / 'orchestrator' / 'ui' / 'wizard.py')
        for lang, text in self.text.items():
            shown = WIZARD_EXAMPLE.findall(text)
            self.assertEqual(len(shown), 1, lang)
            self.assertIn(shown[0], source, f'{lang}: update the wizard screen in the guide')


class StartHere(unittest.TestCase):
    def test_readme_starts_with_start_here_and_keeps_the_technical_part(self):
        text = read(README)
        lines = text.splitlines()
        self.assertEqual(lines[0], '# Orchestrator')
        first_section = next(line for line in lines[1:] if line.startswith('## '))
        self.assertEqual(first_section, '## Start here')
        start = text.index('## Start here')
        for path in GUIDES.values():
            rel = path.relative_to(ROOT).as_posix()
            self.assertIn(f']({rel})', text[start:start + 800])
            self.assertTrue(path.is_file())
        for kept in ('Generic, persistent and configurable AI-assisted software development orchestrator.',
                     'python -m unittest discover -s tests -v', 'docs/ADAPTERS.md', 'docs/RC8-VALIDATION.md'):
            self.assertIn(kept, text)


if __name__ == '__main__':
    unittest.main()
