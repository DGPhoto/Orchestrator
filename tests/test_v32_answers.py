"""V32, V4RC14-X08 and X09: answers that look like numbers, and commands typed on Windows."""
import subprocess
import unittest

from test_v32_support import Keys, V32Case
from test_v04_menu import V03Case

SUPERSCRIPT = '\u00b2'
LONG = '9' * 4500


class NumbersInTheWizard(V32Case):
    def test_odd_numbers_ask_again(self):  # the first two are the verifier's proof
        for text in (SUPERSCRIPT, LONG, '\u2460', '\u0663', '0', '-1', '1.0', '+1'):
            with self.subTest(text[:5]):
                self.assertEqual(self.orch_default('new-project', stdin=Keys('Demo', text)), 1)
                self.assertIn('is not in the list', self.text)
                self.assertIn('No more answers were given', self.text)  # it went on asking
                [error] = [line for line in self.text.splitlines() if 'is not in the list' in line]
                self.assertLess(len(error), 200)

    def test_ordinary_numbers_still_work(self):
        keys = Keys('Demo', SUPERSCRIPT, '02', '', 'y', '', '', '', '', '', '')
        self.assertEqual(self.orch_default('new-project', stdin=keys), 0, self.text)


class NumbersInTheMenu(V03Case):
    def test_questions_and_options(self):
        path = self.instance / 'questions' / 'questions.json'
        path.parent.mkdir()
        path.write_text('{"items": [{"id": "Q-001", "status": "open", "problem": "Which one?", '
                        '"alternatives": ["red", "blue"]}]}', encoding='utf-8')
        for text in (SUPERSCRIPT, LONG):
            with self.subTest(text[:5]):
                self.assertEqual(self.ork('menu', stdin=Keys('4', text, '1', text, '', '', '0')), 0, self.text)
                self.assertIn('is not in the list', self.text)
                self.assertIn('There is no option', self.text)
                self.assertFalse((self.instance / 'control').exists())


class WindowsCommands(V32Case):
    def command(self, text):
        self.assertEqual(self.new(*self.LOCAL, '--validation=' + text, platform='win32'), 0, self.text)
        return self.project('demo').data['validation']['steps'][0]['command']

    def test_quoted_program_with_spaces(self):  # the verifier's proof
        self.assertEqual(self.command('"C:\\Program Files\\Python\\python.exe" -V'),
                         ['C:\\Program Files\\Python\\python.exe', '-V'])

    def test_arguments_with_spaces_quotes_and_final_backslashes(self):
        # list2cmdline writes the command line as Windows programs read it.
        for argv in (['C:\\Program Files\\x.exe', '--dir', 'C:\\my dir\\', '-v'], ['x.exe', 'say "hi"', 'a\\"b', ''],
                     ['x.exe', '\\\\server\\share\\a b', 'C:\\dir\\'], ['x.exe', "it's", "'a", "b'"]):
            with self.subTest(argv):
                self.assertEqual(self.command(subprocess.list2cmdline(argv)), argv)
        self.assertEqual(self.command('"C:\\a b\\x.exe" "a ""b"" c" d"e f"g'), ['C:\\a b\\x.exe', 'a "b" c', 'de fg'])

    def test_quote_never_closed_or_no_program_is_refused(self):
        for text in ('"C:\\Program Files\\x.exe -V', 'x.exe "C:\\dir\\"', '""', '   '):
            with self.subTest(text):
                self.assert_clean_stop(self.new(*self.LOCAL, '--validation=' + text, platform='win32'), 2)

    def test_other_systems_keep_their_rules(self):
        self.assertEqual(self.new(*self.LOCAL, '--validation', "'/opt/my tools/x' 'a b'"), 0, self.text)
        self.assertEqual(self.project('demo').data['validation']['steps'][0]['command'], ['/opt/my tools/x', 'a b'])


if __name__ == '__main__':
    unittest.main()
