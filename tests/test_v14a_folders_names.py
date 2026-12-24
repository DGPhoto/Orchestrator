"""V14A: per-user data folder on each system, and project names that work everywhere."""
import unittest
from pathlib import PurePosixPath, PureWindowsPath

import helpers  # noqa: F401  (audit guard: no real AI tools, no real home)
from orchestrator.core import projects as P


def native(platform, value):
    """The path flavour the module returns for a simulated platform on this computer."""
    return P._path_class(platform)(value)


class DataFolder(unittest.TestCase):
    # A simulated POSIX home: nothing is created, and the test gives the same result on every computer.
    home = PurePosixPath('/profile')

    def test_windows_uses_local_appdata(self):
        local = r'D:\Profile\AppData\Local'
        self.assertEqual(str(P.data_dir('win32', {'LOCALAPPDATA': local}, r'D:\Profile')),
                         str(PureWindowsPath(local, 'Orkestrator')))
        self.assertEqual(str(P.instance_dir('demo', 'win32', {'LOCALAPPDATA': local}, r'D:\Profile')),
                         str(PureWindowsPath(local, 'Orkestrator', 'projects', 'demo')))
        # Not the roaming folder used by the settings file.
        self.assertNotIn('Roaming', str(P.data_dir('win32', {'LOCALAPPDATA': local, 'APPDATA': r'D:\R'}, 'D:\\')))

    def test_windows_fallback_without_or_with_relative_local_appdata(self):
        for env in ({}, {'LOCALAPPDATA': ''}, {'LOCALAPPDATA': r'relative\dir'}):
            self.assertEqual(str(P.data_dir('win32', env, r'C:\Profile')),
                             str(PureWindowsPath(r'C:\Profile\AppData\Local\Orkestrator')), env)

    def test_macos(self):
        self.assertEqual(P.projects_dir('darwin', {'XDG_DATA_HOME': '/x'}, self.home),
                         native('darwin', self.home / 'Library' / 'Application Support' / 'Orkestrator' / 'projects'))

    def test_linux_xdg_and_fallbacks(self):
        self.assertEqual(P.instance_dir('demo', 'linux', {'XDG_DATA_HOME': '/data'}, self.home),
                         native('linux', PurePosixPath('/data/orkestrator/projects/demo')))
        for env in ({}, {'XDG_DATA_HOME': ''}, {'XDG_DATA_HOME': 'relative'}):
            self.assertEqual(P.data_dir('linux', env, self.home),
                             native('linux', self.home / '.local' / 'share' / 'orkestrator'), env)

    def test_registry_file_is_in_the_data_folder(self):
        self.assertEqual(P.registry_path('linux', {'XDG_DATA_HOME': '/data'}, self.home),
                         native('linux', '/data/orkestrator/projects.json'))

    def test_instance_folder_refuses_bad_names(self):
        for bad in ('../escape', 'a/b', r'a\b', 'CON', ''):
            with self.assertRaises(P.ProjectNameError):
                P.instance_dir(bad, 'linux', {}, self.home)


class Names(unittest.TestCase):
    def test_good_names(self):
        for good in ('demo', 'Demo-2', 'my_project', 'v1.2', '7days', 'a' * 64, 'console', 'com10', 'nullable'):
            self.assertEqual(P.validate_name(good), good)
        self.assertEqual(P.validate_name('  demo  '), 'demo')

    def test_bad_names_give_an_english_sentence(self):
        cases = ['', '   ', 'a' * 65, 'a b', 'a/b', r'a\b', 'a:b', 'a*b', 'a?b', 'a"b', 'a<b', 'a>b', 'a|b',
                 '.hidden', '-x', '_x', 'end.', 'caffè', 'ﬁle', 'tab\tname', 'nul\x00', None, 3]
        for bad in cases:
            with self.assertRaises(P.ProjectNameError, msg=repr(bad)) as ctx:
                P.validate_name(bad)
            self.assertTrue(str(ctx.exception).startswith(('The project name', '"')), str(ctx.exception))

    def test_windows_reserved_names_in_any_case_and_with_extension(self):
        for bad in ('CON', 'con', 'Prn', 'AUX', 'nul', 'COM1', 'com9', 'LPT1', 'lpt0', 'COM0', 'con.txt', 'NUL.tar.gz'):
            with self.assertRaises(P.ProjectNameError, msg=bad) as ctx:
                P.validate_name(bad)
            self.assertIn('reserved by Windows', str(ctx.exception))

    def test_letter_case_does_not_count(self):
        self.assertEqual(P.name_key('Demo'), P.name_key('dEMO'))

    def test_suggest_name(self):
        self.assertEqual(P.suggest_name('My Project (copy)'), 'My-Project-copy')
        self.assertEqual(P.suggest_name('CON'), 'CON-project')
        self.assertEqual(P.suggest_name('...'), 'project')
        self.assertEqual(P.suggest_name(''), 'project')
        self.assertEqual(P.suggest_name('caffè'), 'caff')
        self.assertEqual(P.suggest_name('demo', taken=['DEMO', 'demo-2']), 'demo-3')
        long = P.suggest_name('x' * 80, taken=['x' * 64])
        self.assertEqual(long, 'x' * 62 + '-2')
        for text in ('a b', 'COM1.txt', '-', 'ok', 'é' * 70):
            P.validate_name(P.suggest_name(text))


if __name__ == '__main__':
    unittest.main()
