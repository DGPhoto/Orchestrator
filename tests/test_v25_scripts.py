"""V25 (V4RC12-X10): install.cmd compares the whole answer; text that is not y/yes never becomes a yes.

The review found ``y"es`` -> winget with the project's own line-by-line follower: the line that removed
every quote from the answer turned it into ``yes``. Every answer with quotes or other signs must ask
again. The follower of test_v20_scripts runs the lines from :offer; on Windows the question block also runs
in the real cmd.exe (winget and the download page are replaced by two labels that only print).
"""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import test_v20_scripts  # noqa: I001  (sets up the test environment first)

ROOT = Path(__file__).resolve().parents[1]

NOT_A_YES = ('y"es', '"yes"', 'yes"', '"y"', 'y""es', '"', '""', '"Y"', 'ye"s', 'y" "es', 'y&echo', 'y^',
             'y!', '%ANSWER%', ' y', 'y ', 'y y', 'yess')
NOT_A_NO = ('n"o', '"no"', '"n"', 'no"', 'n o', ' n')


class Follower(unittest.TestCase):
    follow = test_v20_scripts.InstallCmdQuestion.follow

    def setUp(self):
        test_v20_scripts.InstallCmdQuestion.setUp(self)

    def test_review_variant_quotes_are_not_removed(self):
        self.assertEqual(self.follow(['y"es', None]), ('page', 2))
        self.assertEqual(self.follow(['y"es', 'y']), ('winget', 2))

    def test_no_other_text_is_a_yes(self):
        for answer in NOT_A_YES:
            with self.subTest(answer=answer):
                self.assertEqual(self.follow([answer, None]), ('page', 2))
                self.assertEqual(self.follow([answer, 'n']), ('page', 2))

    def test_no_other_text_is_a_no(self):
        for answer in NOT_A_NO:
            with self.subTest(answer=answer):
                self.assertEqual(self.follow([answer, 'yes']), ('winget', 2))

    def test_explicit_answers_still_work(self):
        for answer in ('y', 'Y', 'yes', 'YES', 'Yes'):
            self.assertEqual(self.follow([answer]), ('winget', 1), answer)
        for answers in (['n'], ['NO'], [None], [''], []):
            self.assertEqual(self.follow(answers)[0], 'page', answers)

    def test_nothing_removes_characters_from_the_answer(self):
        self.assertFalse([line for line in self.lines if '%ANSWER:' in line])
        self.assertFalse([line for line in self.lines if '%ANSWER%' in line],
                         'the answer is never expanded while the line is read')


@unittest.skipUnless(os.name == 'nt', 'needs cmd.exe')
class NativeCmd(unittest.TestCase):
    """The question block of install.cmd in the real cmd.exe; nothing is installed or opened."""

    def setUp(self):
        lines = (ROOT / 'install.cmd').read_bytes().decode('ascii').split('\r\n')
        start = lines.index(':ask')
        end = lines.index(':winget')
        block = ['@echo off', 'setlocal'] + lines[start:end] + [
            ':winget', 'echo RESULT winget', 'exit /b 0', ':page', 'echo RESULT page', 'exit /b 0']
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.script = Path(tmp.name) / 'question.cmd'
        self.script.write_bytes('\r\n'.join(block + ['']).encode('ascii'))

    def run_with(self, answers):
        text = ''.join(a + '\r\n' for a in answers)
        done = subprocess.run([os.environ.get('ComSpec', 'cmd.exe'), '/d', '/c', str(self.script)],
                              input=text.encode('ascii'), stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        out = done.stdout.decode('ascii', 'replace')
        result = [line.split()[1] for line in out.splitlines() if line.startswith('RESULT ')]
        return (result[0] if result else None), out.count('Please type y (yes) or n (no).')

    def test_yes_and_no(self):
        self.assertEqual(self.run_with(['y']), ('winget', 0))
        self.assertEqual(self.run_with(['YES']), ('winget', 0))
        self.assertEqual(self.run_with(['n']), ('page', 0))
        self.assertEqual(self.run_with([]), ('page', 0))

    def test_review_variant_and_other_signs(self):
        for answer in NOT_A_YES:
            with self.subTest(answer=answer):
                self.assertEqual(self.run_with([answer]), ('page', 1))


if __name__ == '__main__':
    unittest.main()
