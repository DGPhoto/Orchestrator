"""V09: one version everywhere, notes for who comes from version 3, and no private or sector-specific words.

The tests read the files of the repository and write nothing.
"""
import hashlib
import os
import re
import unittest
from pathlib import Path

import helpers  # noqa: F401  (audit guard: no real AI tools, no real home)
import orchestrator
from supervisor_runtime.releases import version_key

ROOT = Path(__file__).resolve().parents[1]
VERSION = '4.0.0-rc1'
GUIDES = ('docs/guide/QUICKSTART-EN.md', 'docs/guide/GUIDA-RAPIDA-IT.md')
SKIPPED = {'.git', '__pycache__', 'instances', 'node_modules', '.venv', 'venv', '.idea', '.vscode'}


def read(name):
    return (ROOT / name).read_text(encoding='utf-8')


def flat(text):
    return ' '.join(text.split())


def repository_files():
    """Every text file, except the reviews, which belong to the reviewer."""
    for folder, names, files in os.walk(ROOT):
        here = Path(folder)
        names[:] = sorted(n for n in names if n not in SKIPPED and (here / n) != ROOT / 'docs' / 'reviews')
        for name in sorted(files):
            data = (here / name).read_bytes()
            if b'\0' not in data:
                yield (here / name).relative_to(ROOT).as_posix(), data.decode('utf-8', 'replace')


class Version(unittest.TestCase):
    def test_the_engine(self):
        self.assertEqual(orchestrator.__version__, VERSION)
        version_key('engine/' + orchestrator.__version__)       # a tag that the updater accepts
        self.assertGreater(version_key('engine/' + VERSION), version_key('engine/3.0.0-rc8'))

    def test_the_changelog_begins_with_this_version(self):
        first = re.search(r'^## (\S+)', read('CHANGELOG.md'), re.M)
        self.assertEqual(first.group(1), orchestrator.__version__)

    def test_the_release_notes(self):
        self.assertIn(f'Version `{orchestrator.__version__}`', read('docs/V4-RELEASE-NOTES.md'))

    def test_readme_and_guides_never_show_another_version_as_this_one(self):
        shown = re.compile(r'(?:\*\*Version:|Orkestrator|Orchestrator) v?(\d+\.\d+\.\d+(?:-rc\d+)?)')
        for name in ('README.md', *GUIDES):
            self.assertLessEqual(set(shown.findall(read(name))), {orchestrator.__version__}, name)
        short = VERSION.split('.0-')[0]
        self.assertIn(f'## Orkestrator {short}', read('README.md'))


class Notes(unittest.TestCase):
    def setUp(self):
        text = read('CHANGELOG.md')
        self.entry = text.split('\n## 4.0.0-rc1', 1)[-1].split('\n## 3.0.0-rc8', 1)[0]
        self.assertNotEqual(self.entry, text)

    def test_the_new_name(self):
        for words in ('**Orkestrator**', '`DGPhoto/Orchestrator`', 'redirects', '`python -m orchestrator` remains valid'):
            self.assertIn(words, flat(self.entry))
        notes = flat(read('docs/V4-RELEASE-NOTES.md'))
        self.assertIn('Orkestrator is the new name', notes)
        self.assertIn('renamed from `github.com/dgphoto/orchestrator`: that address redirects', notes)
        self.assertIn('`python -m orchestrator` works as before', notes)

    def test_updating_from_version_3(self):
        update = self.entry.split('### Updating from 3.x', 1)[1]
        for words in ('What stays the same', 'What changes', 'backup copy', '**new** folder', 'env.agent_private',
                      'governance.default_human', 'ork doctor --instance "FOLDER"', 'ork start --instance "FOLDER"',
                      'ORCH_INSTANCE', 'supervisor_runtime'):
            self.assertIn(words, flat(update))

    def test_release_notes_do_not_say_to_install_over_version_3(self):
        notes = read('docs/V4-RELEASE-NOTES.md')
        [three] = re.findall(r'^## Updating from version 3\n(.*?)(?=^## )', notes, re.M | re.S)
        self.assertIn('in a **new** folder', three)
        self.assertNotIn('Install over', three)

    def test_later_functions_are_only_in_the_list_of_rc2(self):
        later = ('--resume', 'ork progress', 'ork report', 'More than one project at a time', 'second review',
                 'Changing the author', 'Sharing the work between subscriptions')
        before, coming = read('docs/V4-RELEASE-NOTES.md').split('## Coming in 4.0 rc2')
        for words in later:
            self.assertIn(words, coming)
            self.assertNotIn(words, before)
            self.assertNotIn(words, self.entry)


class NeutralRepository(unittest.TestCase):
    # In pieces, so that this file has none of the words it looks for.
    HEALTH = re.compile('(?i)' + '|'.join((
        r'\bpat' + r'ients?\b', 'paz' + 'ient', r'\bmed' + r'(?:ic|ici|ico|ica|ical|icine|icina)\b', 'cli' + 'nic',
        r'\bsan' + 'itari', r'\bphys' + 'ician', r'\bhosp' + 'ital', r'\bosp' + 'edal', r'\bhealth' + r'[ -]?(?:care|data)')))
    # The only line allowed: the list of forbidden words of an earlier test.
    ALLOWED = {('tests/test_v28_commands.py', "words = re.compile(r'(?i)cli" + "nic|med" + "ic|pat" + "ient|paz" + "ient|gdpr|health" + " data')")}
    # Names of people found by the pre-audit, not written here: the first 16 characters of their SHA-256.
    PEOPLE = {'07d046d5fac12b3f'}
    ADDRESS = re.compile(r'[\w.%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+')
    HOME = re.compile(r'(?i)(?:(?<![\w.~$%-])/(?:home|Users)/|\b[A-Z]:\\{1,2}Users\\{1,2})([A-Za-z][\w.-]*)')
    PLACEHOLDERS = {'username', 'your_user', 'x', 'human', 'list.py'}

    @classmethod
    def setUpClass(cls):
        cls.files = list(repository_files())

    def test_the_scan_sees_the_repository(self):
        names = {name for name, _ in self.files}
        self.assertLessEqual({'CHANGELOG.md', 'README.md', 'install.py', 'install.cmd', 'docs/V4-DESIGN.md',
                              'orchestrator/__init__.py', 'supervisor_runtime/manager.py', 'tests/helpers.py',
                              'examples/generic/project.json', 'launchers/ork', *GUIDES}, names)
        self.assertFalse([name for name in names if name.startswith('docs/reviews/')])

    def test_no_words_of_the_health_sector(self):
        found = [f'{name}:{n}: {line.strip()[:120]}' for name, text in self.files
                 for n, line in enumerate(text.splitlines(), 1)
                 if self.HEALTH.search(line) and (name, line.strip()) not in self.ALLOWED]
        self.assertEqual(found, [])

    def test_the_words_are_recognised(self):
        for word in ('Pat' + 'ient', 'paz' + 'iente', 'med' + 'ico', 'C:\\Cli' + 'nic Project', 'dati san' + 'itari'):
            self.assertIsNotNone(self.HEALTH.search(f'un {word} qui'), word)
        for word in ('ork doctor', 'impat' + 'ient','medium', 'health check', 'engine_health'):
            self.assertIsNone(self.HEALTH.search(word), word)

    def test_no_names_of_people(self):
        def known(word):
            return hashlib.sha256(word.lower().encode()).hexdigest()[:16] in self.PEOPLE
        found = {(name, word) for name, text in self.files for word in set(re.findall(r'[^\W\d_]+', text)) if known(word)}
        self.assertEqual(found, set())

    def test_the_changelog_has_no_private_details(self):
        text = read('CHANGELOG.md')
        self.assertNotRegex(text, r"(?i)written by \w+ at|\w+'s request|quota exhausted")
        self.assertIn('The operator reconfirmed no absolute failure cap', text)

    def test_no_addresses_and_no_personal_folders(self):
        found = []
        for name, text in self.files:
            if name in ('tests/test_v22_identifiers.py', 'tests/test_v09_release.py'):
                continue        # the counter-examples of the scans
            for address in self.ADDRESS.findall(text):
                if not address.lower().endswith(('.invalid', '.example', '@example.com')):
                    found.append(f'{name}: {address}')
            for owner in self.HOME.findall(text):
                if owner.lower() not in self.PLACEHOLDERS:
                    found.append(f'{name}: home folder of {owner}')
        self.assertEqual(found, [])


if __name__ == '__main__':
    unittest.main()
