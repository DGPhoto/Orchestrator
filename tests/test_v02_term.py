import os
import sys
import unittest
from unittest.mock import Mock, patch

from orchestrator.ui import term


@patch.dict(os.environ, {}, clear=True)
class TermTests(unittest.TestCase):
    def test_terminal(self):
        stream = Mock()
        stream.isatty.return_value = True
        with patch.object(sys, 'platform', 'linux'):
            for level, code in [('OK', 32), ('WARN', 33), ('ERROR', 31), ('QUESTION', 94)]:
                self.assertEqual(term.colorize('x', level, stream), f'\033[{code}mx\033[0m')
            self.assertEqual(term.colorize('x', 'INFO', stream), 'x')
            with patch.dict(os.environ, {'NO_COLOR': ''}):
                self.assertEqual(term.colorize('x', 'OK', stream), 'x')
            stream.isatty.return_value = False
            self.assertEqual(term.colorize('x', 'OK', stream), 'x')

    def test_windows_vt(self):
        import ctypes
        from ctypes import wintypes

        stream = Mock()
        stream.isatty.return_value = True
        console = Mock()

        def read_mode(handle, pointer):
            ctypes.cast(pointer, ctypes.POINTER(wintypes.DWORD))[0] = 1
            return True

        with patch.object(sys, 'platform', 'win32'), patch.dict(sys.modules, {'msvcrt': Mock()}), \
                patch.object(ctypes, 'WinDLL', create=True, return_value=console):
            sys.modules['msvcrt'].get_osfhandle.return_value = 10
            console.GetConsoleMode.return_value = False
            self.assertEqual(term.colorize('x', 'OK', stream), 'x')
            console.SetConsoleMode.assert_not_called()
            console.GetConsoleMode.side_effect = read_mode
            console.SetConsoleMode.return_value = False
            self.assertEqual(term.colorize('x', 'OK', stream), 'x')
            self.assertEqual(console.SetConsoleMode.call_args.args[1].value, 5)
            console.SetConsoleMode.return_value = True
            self.assertEqual(term.colorize('x', 'OK', stream), '\033[32mx\033[0m')
            console.SetConsoleMode.side_effect = OSError()
            self.assertEqual(term.colorize('x', 'OK', stream), 'x')
