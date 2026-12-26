"""V40: the product is called Orkestrator in everything a person reads; the command is ``ork`` or ``orkestrator``.

Names that stay on purpose (docs/V4-V40.md): the Python package ``orchestrator``, the settings folder, the files and
folders of existing projects, and the earlier names that are recognised only to replace them or to read old files.
"""
import re
import subprocess
import sys
import unittest
from pathlib import Path

import helpers  # noqa: F401  (audit guard: no real AI tools, no real home)
from orchestrator.ui import commands, updates

ROOT = Path(__file__).resolve().parents[1]
WORD = re.compile(r'\bOrchestrator\b|\bOrchestratore\b')
# (file, text around the earlier name): each one must still be there, so the list cannot grow old.
KEPT = (
    ('orchestrator/ui/home.py', "return base / 'Orchestrator'"),
    ('orchestrator/ui/home.py', "'Application Support' / 'Orchestrator'"),
    ('orchestrator/ui/home.py', '%APPDATA%\\\\Orchestrator\\\\settings.json'),
    ('orchestrator/ui/home.py', 'Application Support/Orchestrator/settings.json'),
    ('orchestrator/ui/activity.py', "'Orchestrator started.')"),
    ('orchestrator/ui/doctor.py', "OLD_NAME = 'Orchestrator'"),
    ('orchestrator/ui/updates.py', 'https://github.com/DGPhoto/Orchestrator.git'),
    ('orchestrator/core/procs.py', 'Global\\\\Orchestrator-'),
    ('install.py', 'the product was called Orchestrator'),
    ('install.py', "OLD_NAME = 'Orchestrator'"),
    ('install.py', "'launchers/Orchestrator.command'"),
    ('install.py', "('Orchestrator.command', 'orchestrator.desktop')"),
    ('install.py', "('# >>> Orchestrator >>>', '# <<< Orchestrator <<<')"),
    ('install.py', "'\\\\Orchestrator'"),
    ('install.py', "rb'Orchestrator|Orkestrator'"),
    ('install.py', "'Orchestrator.lnk'"),
)
# Documents: paths that did not change, and what V40, V47 and V16 say about the earlier name.
KEPT_DOCS = re.compile(r'%APPDATA%\\Orchestrator|Application Support/Orchestrator')
HISTORY = ('V4-V40.md', 'V4-V47.md')
COMMAND = re.compile(r'(?<![\w./\\-])orchestrator (start|stop|status|log|menu|doctor|help|new-project|answer|questions)\b')


def product_files():
    files = [*ROOT.glob('orchestrator/**/*.py'), *ROOT.glob('orchestrator/**/*.txt'), *ROOT.glob('supervisor_runtime/*.py'),
             *(p for p in ROOT.glob('launchers/*') if p.name != 'python-path'), *ROOT.glob('examples/**/*.json'),
             ROOT / 'install.py', ROOT / 'install.cmd', ROOT / 'install.command', ROOT / 'README.md',
             *ROOT.glob('docs/guide/*.md')]
    return [p for p in files if '__pycache__' not in p.parts]


class Name(unittest.TestCase):
    def test_no_product_text_has_the_earlier_name(self):
        used = set()
        for path in product_files():
            rel = path.relative_to(ROOT).as_posix()
            text = path.read_text(encoding='utf-8')
            for entry in KEPT:
                if entry[0] == rel and entry[1] in text:
                    used.add(entry)
                    text = text.replace(entry[1], '')
            found = [f'{n}: {line.strip()}' for n, line in enumerate(text.splitlines(), 1) if WORD.search(line)]
            self.assertEqual(found, [], rel)
        self.assertEqual(set(KEPT) - used, set(), 'names no longer there: remove them from the list')

    def test_documents_of_version_4(self):
        for path in sorted(ROOT.glob('docs/V4-*.md')):
            if path.name in HISTORY:
                continue
            found = [line for line in path.read_text(encoding='utf-8').splitlines() if WORD.search(KEPT_DOCS.sub('', line))]
            self.assertEqual(found, [], path.name)

    def test_the_long_command_is_not_called_orchestrator(self):
        for path in [*product_files(), *ROOT.glob('docs/V4-*.md')]:
            text = path.read_text(encoding='utf-8').replace('-m orchestrator', '')
            self.assertIsNone(COMMAND.search(text), path.name)
        self.assertFalse([p.name for p in (ROOT / 'launchers').iterdir() if 'orchestrator' in p.name.lower()])
        self.assertIn('orkestrator', commands.HELP)
        self.assertNotIn('orchestrator', commands.HELP + commands.HELP_UPDATES)

    def test_the_address_of_the_program(self):
        address = 'https://github.com/DGPhoto/Orkestrator.git'
        self.assertEqual(updates.REPOSITORY, address)
        self.assertIn(address, (ROOT / 'examples' / 'generic' / 'supervisor.json').read_text(encoding='utf-8'))

    def test_the_package_keeps_its_name(self):
        for argv, words in ((['--version'], ''), (['ork', '--version'], 'Orkestrator '), (['--help'], 'Orkestrator')):
            done = subprocess.run([sys.executable, '-B', '-m', 'orchestrator', *argv], cwd=ROOT, capture_output=True,
                                  text=True, timeout=60)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertIn(words, done.stdout)
        self.assertIn('usage: orchestrator', done.stdout)   # the advanced commands keep the name of the package


class Guides(unittest.TestCase):
    """The guides describe what this version does, nothing planned and nothing internal."""

    def setUp(self):
        self.guides = {p.name: p.read_text(encoding='utf-8') for p in ROOT.glob('docs/guide/*.md')}
        self.assertEqual(len(self.guides), 2)

    def test_nothing_planned_for_later(self):
        for name, text in {**self.guides, 'README.md': (ROOT / 'README.md').read_text(encoding='utf-8')}.items():
            for words in ('--resume', 'ork progress', 'ork report', 'rc2'):
                self.assertNotIn(words, text, name)
        notes = (ROOT / 'docs' / 'V4-RELEASE-NOTES.md').read_text(encoding='utf-8')
        before, coming = notes.split('## Coming in 4.0 rc2')
        for words in ('--resume', 'ork progress', 'ork report'):
            self.assertNotIn(words, before)
            self.assertIn(words, coming)

    def test_no_internal_words_and_no_repair_with_git(self):
        for name, text in self.guides.items():
            for words in ('INTEGRATE', 'role "operator"', ' reset\n', 'Index non pulito', 'C:\\Orkestrator', 'in Italian; it means',
                          'il testo è in italiano'):
                self.assertNotIn(words, text, f'{name}: {words}')
            self.assertIn('%LOCALAPPDATA%\\Programs\\Orkestrator\\ork.cmd', text, name)
            self.assertIn('ork update', text, name)

    def test_the_line_about_the_name_in_git_is_the_real_one(self):
        from orchestrator.ui import doctor
        ctx = type('C', (), {'env': {}, 'run': staticmethod(lambda *a, **k: subprocess.CompletedProcess(a, 1))})()
        [(level, message, fix)] = doctor.identity_checks(ctx, 'git')
        for name, text in self.guides.items():
            self.assertIn(f'{level:<6} {message}\n       Fix: {fix}\n', text, name)

    def test_the_approval_screen_is_the_real_one(self):
        from orchestrator.ui.menu import AUTONOMY_IDS, approval_name
        shown = approval_name({'id': AUTONOMY_IDS['integrate'], 'stage': 'integrate', 'task': 'T01'})
        for name, text in self.guides.items():
            self.assertIn(f'{shown} "Say hello"', text, name)
            self.assertIn(f'1) {shown} "Say hello"', text, name)


class NeutralExamples(unittest.TestCase):
    def test_examples_are_in_english(self):
        text = ''.join(p.read_text(encoding='utf-8') for p in sorted((ROOT / 'examples').rglob('*.json')))
        self.assertIsNone(re.search(r'(?i)\b(esempio|progetto|leggi|aggiungere|disponibile|verdi)\b', text))

    def test_no_words_of_the_health_sector_in_documents_and_tests(self):
        # In pieces, so that this file has none of them.
        words = re.compile('(?i)' + '|'.join(('pat' + 'ient', 'paz' + 'ient', r'\bmed' + 'ic', 'cli' + 'nic')))
        for path in [*ROOT.glob('docs/V4-*.md'), *ROOT.glob('tests/*.py')]:
            if path.name == 'test_v28_commands.py':
                continue        # a list of forbidden words
            found = [line for line in path.read_text(encoding='utf-8').splitlines() if words.search(line)]
            self.assertEqual(found, [], path.name)


if __name__ == '__main__':
    unittest.main()
