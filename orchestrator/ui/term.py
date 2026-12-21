"""Terminal colours for activity levels."""
import os
import sys

COLORS = {'OK': 32, 'INFO': None, 'WARN': 33, 'ERROR': 31, 'QUESTION': 34}


def _enable_vt(stream):
    import ctypes
    import msvcrt
    from ctypes import wintypes

    console = ctypes.WinDLL('kernel32')
    handle = wintypes.HANDLE(msvcrt.get_osfhandle(stream.fileno()))
    mode = wintypes.DWORD()
    if not console.GetConsoleMode(handle, ctypes.byref(mode)):
        return False
    return bool(console.SetConsoleMode(handle, wintypes.DWORD(mode.value | 0x0004)))


def supports_color(stream=None):
    stream = sys.stdout if stream is None else stream
    try:
        return ('NO_COLOR' not in os.environ and stream.isatty()
                and (sys.platform != 'win32' or _enable_vt(stream)))
    except Exception:
        return False


def colorize(text, level, stream=None):
    code = COLORS.get(level)
    if code and supports_color(stream):
        return f'\033[{code}m{text}\033[0m'
    return text
