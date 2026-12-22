"""V22 (V4RC12-X15): no identifier that looks real in code, v4 tests and v4 documents.

The scan reads the files of the repository (read only). The commit test uses real Git repositories in
temporary folders, simulated agents and a simulated clock, like the V05 tests.
"""
import re
import unittest
from pathlib import Path

from helpers import ROOT
from test_v05_storage import StorageEnv
from orchestrator.core import storage as storage_mod

# Engine code, installers, launchers, schemas, examples; the v4 tests; the v4 documents.
CODE_GLOBS = ('orchestrator/**/*.py', 'orchestrator/**/*.txt', 'orchestrator/**/*.json',
              'schemas/*.json', 'examples/**/*.json', 'install.py', 'install.cmd', 'install.command',
              'launchers/*')
TEST_GLOBS = ('tests/test_v[0-9]*_*.py',)
DOC_GLOBS = ('docs/V4-*.md',)

# local@host or local@domain, also when the local part is built at run time (`{name}@host`).
# A decorator or a package scope (`@staticmethod`, `@openai/codex`) has nothing before the `@`.
ADDRESS = re.compile(r'[\w.%+{}-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*')
# Home folders with a name in them: /home/x, /Users/x, C:\Users\x, C:\Documents and Settings\x, /root/.
# Placeholders that are not a name (`~`, `$HOME`, `%USERPROFILE%`, `<name>`, `{...}`, `*`, a word in
# capitals such as `YOUR_USER`) are allowed.
HOME = re.compile(r'(?i)(?:(?<![\w.~$%-])/(?:home|Users)|\b[A-Z]:(?:\\\\|\\|/)+(?:Users|Documents and Settings))'
                  r'(?:\\\\|\\|/)+(?![<{*$%\'"`\s)\]]|\\|$|(?-i:[A-Z][A-Z0-9_]*\b))'
                  r'|(?<![\w.~$%-])/root(?:/|\b)')
# Data removed by V22, so that it cannot come back under another file name.
REMOVED = ("O'Neil", "O''Neil", 'someone' + '@', '@' + 'localhost', 'Zo\u00eb', 'okta' + 'books')


# This file holds the counter-examples of the scan itself (class TheScanItself).
SELF = Path(__file__).resolve()


def scanned_files():
    seen = [SELF]
    for pattern in CODE_GLOBS + TEST_GLOBS + DOC_GLOBS:
        for path in sorted(ROOT.glob(pattern)):
            if path.is_file() and '__pycache__' not in path.parts and path.resolve() not in seen:
                seen.append(path.resolve())
    return seen[1:]


def findings(path, text):
    rel = path.relative_to(ROOT).as_posix()
    out = []
    for no, line in enumerate(text.splitlines(), 1):
        for m in ADDRESS.finditer(line):
            if m.group(0) != storage_mod.GIT_EMAIL:
                out.append(f'{rel}:{no}: address {m.group(0)!r}')
        for m in HOME.finditer(line):
            out.append(f'{rel}:{no}: home folder {line.strip()[:100]!r}')
        for word in REMOVED:
            if word in line:
                out.append(f'{rel}:{no}: {word!r}')
    return out


class TheScanItself(unittest.TestCase):
    """The patterns recognise every kind of identifier listed by X15 and leave placeholders alone."""

    def bad(self, line):
        return findings(ROOT / 'x.py', line)

    def test_identifiers_are_found(self):
        for line in ("'email': 'someone' '@example.invalid'".replace("' '", ''),
                     "identity={'email': f'{safe_name(who)}@localhost'}",
                     'user.email=test@example.invalid', 'ssh admin@build-server',
                     "home = '/Users/human'", '/home/Zoe/x', 'cd /home/alice/project', r"'C:\\Users\\human'",
                     r'C:\Users\x', 'C:/Users/x/AppData', r'C:\Documents and Settings\x', '/root/.config',
                     "windows_path_script(\"C:\\\\Users\\\\O'Neil\\\\Orchestrator\")",
                     "python='C:\\\\Zo\u00eb\\\\python.exe'", '"instance": "C:\\\\x\\\\okta' 'books\\\\auto-v3"'):
            self.assertTrue(self.bad(line), line)

    def test_placeholders_and_code_are_not_found(self):
        for line in ('@staticmethod', '    @property', 'npm install -g @openai/codex', "'@openai/codex'",
                     '~/Library/Application Support/Orchestrator', '%APPDATA%\\Orchestrator', '$HOME/Scrivania',
                     '/Users/<name>/Library', r'C:\\Users\\YOUR_USER\\x', '/home/USERNAME/x',
                     'C:\\Users\\%USERNAME%', '/home/$USER', '/Users/*', 'C:\\Users\\',
                     "env={'USERPROFILE': 'C:\\\\Profile'}", 'GoogleDrive-account', "'/outside/x'",
                     'HEAD@{1}', f'email: {storage_mod.GIT_EMAIL}', 'src/users/list.py', 'docs/home/a.md',
                     "python='C:\\\\Donn\u00e9es\\\\python.exe'",
                     '"instance": "C:\\\\Users\\\\YOUR_USER\\\\my-project\\\\auto-v3"'):
            self.assertEqual(self.bad(line), [], line)

    def test_the_scan_covers_the_files_of_x15(self):
        names = {p.relative_to(ROOT).as_posix() for p in scanned_files()}
        for rel in ('orchestrator/core/storage.py', 'tests/test_v03_home.py', 'tests/test_v04_menu.py',
                    'tests/test_v05_exclusions.py', 'tests/test_v05_storage.py', 'tests/test_v07_install.py',
                    'docs/V4-V03.md', 'docs/V4-V22.md', 'install.py', 'tests/test_v20_scripts.py',
                    'examples/generic/supervisor.json'):
            self.assertIn(rel, names)


class NoIdentifiers(unittest.TestCase):
    def test_code_tests_and_v4_documents(self):
        found = []
        for path in scanned_files():
            found += findings(path, path.read_text(encoding='utf-8', errors='replace'))
        self.assertEqual(found, [], 'identifiers that look real:\n' + '\n'.join(found))


class TechnicalGitIdentity(unittest.TestCase):
    def test_one_impersonal_address_defined_once(self):
        self.assertTrue(storage_mod.GIT_EMAIL.endswith('.invalid'))  # reserved domain, never delivered
        self.assertEqual(storage_mod.ENGINE_IDENTITY['email'], storage_mod.GIT_EMAIL)
        literal = [p.relative_to(ROOT).as_posix() for p in ROOT.glob('orchestrator/**/*.py')
                   if storage_mod.GIT_EMAIL in p.read_text(encoding='utf-8')]
        self.assertEqual(literal, ['orchestrator/core/storage.py'])
        text = (ROOT / 'orchestrator' / 'core' / 'storage.py').read_text(encoding='utf-8')
        self.assertEqual(text.count(storage_mod.GIT_EMAIL), 1)

    def test_a_person_never_gets_an_address_built_from_the_name(self):
        for who in ('human', 'op', 'Team lead', 'x@y'):
            ident = storage_mod.git_identity(who)
            self.assertEqual(ident, {'name': who, 'email': storage_mod.GIT_EMAIL})

    def test_the_exception_is_documented(self):
        doc = (ROOT / 'docs' / 'V4-V22.md').read_text(encoding='utf-8')
        self.assertIn(storage_mod.GIT_EMAIL, doc)
        self.assertIn('GIT_EMAIL', doc)


class ImportCommitIdentity(StorageEnv):
    """The commit of an import answered by a person and the merge of the engine use the same address."""

    def test_import_commit_uses_the_technical_address(self):
        svc = self.service()
        self.write('base.txt', 'my edit\n')
        self.until_done(svc)
        svc.tick()
        [q] = self.storage_questions(svc)
        self.assertTrue(self.answer(svc, q['id'], '1')['ok'])
        svc.tick()  # import
        svc.tick()  # copy of the merged version
        self.assertEqual(self.origin_show('base.txt'), 'my edit\n')
        log = [line.split('|') for line in self.origin_git('log', '--format=%s|%an|%ae|%cn|%ce', 'main').splitlines()]
        [imported] = [entry for entry in log if entry[0] == 'Changes made in the project folder']
        self.assertEqual(imported[1:], ['op', storage_mod.GIT_EMAIL, 'op', storage_mod.GIT_EMAIL])
        merges = [entry for entry in log if entry[0].startswith('Merge') and entry[3] == 'Orchestrator']
        self.assertTrue(merges)  # the folder changed while a task was integrated: the engine merged
        for merge in merges:
            self.assertEqual(merge[2::2], [storage_mod.GIT_EMAIL, storage_mod.GIT_EMAIL])

if __name__ == '__main__':
    unittest.main()
