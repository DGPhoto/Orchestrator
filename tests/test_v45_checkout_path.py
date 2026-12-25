"""V45: the tests do not depend on where the working copy is.

A divided suite (docs/RC8-TEST-SUITES.md) runs every part in a copy without `.git`, below the log folder of
the instance, with its own temporary folder next to the copy. The same layout is built here.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Tests that compare paths or read the files of the repository. Never this file: it would start itself again.
MODULES = ('test_v03_doctor', 'test_v03_commands', 'test_v07_install', 'test_v16_names', 'test_v22_identifiers',
           'test_v31_install')


class IsolatedCopy(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.home = Path(tmp.name).resolve()
        cls.case = cls.home / 'logs' / 'validation' / 'x'
        cls.work = cls.case / 'work'
        shutil.copytree(ROOT, cls.work, symlinks=True, ignore=shutil.ignore_patterns('.git', '__pycache__'))
        cls.tmp = cls.case / 'tmp'
        cls.tmp.mkdir()

    def run_tests(self, name):
        # The home contains the copy, as for a real instance: the guard in helpers.py must accept it.
        env = {**os.environ, 'HOME': str(self.home), 'USERPROFILE': str(self.home), 'PWD': str(self.work),
               'TMPDIR': str(self.tmp), 'TMP': str(self.tmp), 'TEMP': str(self.tmp),
               'XDG_CACHE_HOME': str(self.tmp / 'cache'), 'PYTHONIOENCODING': 'utf-8'}
        env.pop('PYTHONPATH', None)  # only the files of the copy
        return subprocess.run([sys.executable, '-m', 'unittest', 'discover', '-s', 'tests', '-p', name + '.py'],
                              cwd=self.work, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, text=True, encoding='utf-8', errors='replace')

    def test_layout_is_the_one_of_a_divided_suite(self):
        self.assertEqual(self.work.parts[-4:], ('logs', 'validation', 'x', 'work'))
        self.assertFalse((self.work / '.git').exists())

    def test_modules_pass_in_the_copy(self):
        for name in MODULES:
            with self.subTest(module=name):
                done = self.run_tests(name)
                self.assertEqual(done.returncode, 0, done.stdout[-6000:])
                ran = re.search(r'^Ran (\d+) tests?', done.stdout, re.M)
                self.assertTrue(ran and int(ran.group(1)), done.stdout[-6000:])


if __name__ == '__main__':
    unittest.main()
