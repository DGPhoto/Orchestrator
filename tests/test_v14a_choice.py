"""V14A: which project a command works on (pure rule) and path comparison on each system."""
import unittest

import helpers  # noqa: F401  (audit guard: no real AI tools, no real home)
from orchestrator.core import projects as P

T0 = 1_800_000_000.0


def linux_registry():
    reg = P.Registry('linux')
    reg.add('alpha', '/data/projects/alpha', '/work/alpha')
    reg.add('beta', '/data/projects/beta', '/work/alpha/sub/beta')      # nested in alpha's folder
    reg.add('gamma', '/data/projects/gamma')
    return reg


class Order(unittest.TestCase):
    def test_project_option_comes_first(self):
        reg = linux_registry()
        reg.mark_used('gamma', T0)
        c = P.choose_project(reg, project='BETA', instance='/data/projects/alpha', cwd='/work/alpha')
        self.assertEqual((c.outcome, c.source, c.name, c.instance),
                         (P.USE, P.FROM_PROJECT_OPTION, 'beta', '/data/projects/beta'))

    def test_unknown_project_lists_the_known_ones(self):
        c = P.choose_project(linux_registry(), project='delta', cwd='/work/alpha')
        self.assertEqual(c.outcome, P.UNKNOWN)
        self.assertEqual(c.choices, ('alpha', 'beta', 'gamma'))
        self.assertIn('There is no project called "delta"', c.message)

    def test_instance_option_comes_second(self):
        reg = linux_registry()
        reg.mark_used('gamma', T0)
        c = P.choose_project(reg, instance='/data/projects/alpha/', cwd='/work/alpha/sub/beta')
        self.assertEqual((c.outcome, c.source, c.name, c.instance),
                         (P.USE, P.FROM_INSTANCE_OPTION, 'alpha', '/data/projects/alpha'))
        c = P.choose_project(reg, instance='/somewhere/else')
        self.assertEqual((c.outcome, c.name, c.instance), (P.USE, None, '/somewhere/else'))
        c = P.choose_project(reg, instance='../projects/beta', cwd='/data/x')
        self.assertEqual((c.name, c.instance), ('beta', '/data/projects/beta'))

    def test_current_folder_comes_third_and_the_deepest_folder_wins(self):
        reg = linux_registry()
        reg.mark_used('gamma', T0)
        for cwd, name in (('/work/alpha', 'alpha'), ('/work/alpha/src/deep', 'alpha'),
                          ('/work/alpha/sub', 'alpha'), ('/work/alpha/sub/beta', 'beta'),
                          ('/work/alpha/sub/beta/x/y', 'beta'), ('/data/projects/gamma/logs', 'gamma'),
                          ('/work/alpha/sub/../../alpha/src', 'alpha')):
            c = P.choose_project(reg, cwd=cwd)
            self.assertEqual((c.outcome, c.source, c.name), (P.USE, P.FROM_CURRENT_FOLDER, name), cwd)

    def test_a_similar_prefix_is_not_inside(self):
        reg = linux_registry()
        reg.mark_used('gamma', T0)
        c = P.choose_project(reg, cwd='/work/alphabet')
        self.assertEqual((c.source, c.name), (P.FROM_LAST_USED, 'gamma'))
        c = P.choose_project(reg, cwd='/work/Alpha')            # Linux: letter case counts
        self.assertEqual((c.source, c.name), (P.FROM_LAST_USED, 'gamma'))

    def test_two_projects_on_the_same_folder_ask(self):
        reg = P.Registry('linux')
        reg.add('one', '/data/one', '/shared')
        reg.add('two', '/data/two', '/shared')
        reg.add('three', '/data/three')
        reg.mark_used('two', T0)
        c = P.choose_project(reg, cwd='/shared/src')
        self.assertEqual((c.outcome, c.source, c.choices), (P.ASK, P.FROM_CURRENT_FOLDER, ('two', 'one')))
        self.assertIsNone(c.name)
        self.assertTrue(c.message)

    def test_last_used_then_only_project_then_ask_then_none(self):
        reg = linux_registry()
        reg.mark_used('beta', T0)
        c = P.choose_project(reg, cwd='/elsewhere')
        self.assertEqual((c.outcome, c.source, c.name), (P.USE, P.FROM_LAST_USED, 'beta'))
        reg.mark_used('gamma', T0 + 10)
        reg.remove('gamma')                                    # last used project removed
        c = P.choose_project(reg)
        self.assertEqual((c.outcome, c.source, c.choices), (P.ASK, '', ('beta', 'alpha')))
        reg.remove('beta')
        c = P.choose_project(reg)
        self.assertEqual((c.outcome, c.source, c.name), (P.USE, P.FROM_ONLY_PROJECT, 'alpha'))
        reg.remove('alpha')
        c = P.choose_project(reg, cwd='/work')
        self.assertEqual(c.outcome, P.NONE)
        self.assertIn('ork new-project', c.message)

    def test_ask_orders_recent_first_then_never_used_by_name(self):
        reg = P.Registry('linux')
        for name in ('d', 'c', 'b', 'a'):
            reg.add(name, f'/i/{name}')
        reg.mark_used('b', T0)
        reg.mark_used('c', T0 + 5)
        reg.last_used = None
        self.assertEqual(P.choose_project(reg).choices, ('c', 'b', 'a', 'd'))

    def test_relative_current_folder_is_ignored(self):
        reg = linux_registry()
        reg.mark_used('gamma', T0)
        self.assertEqual(P.choose_project(reg, cwd='work/alpha').name, 'gamma')

    def test_pure_no_change_to_the_registry(self):
        reg = linux_registry()
        before = reg.to_dict()
        P.choose_project(reg, cwd='/work/alpha')
        P.choose_project(reg, project='alpha')
        self.assertEqual(reg.to_dict(), before)


class WindowsPaths(unittest.TestCase):
    def registry(self):
        reg = P.Registry('win32')
        reg.add('alpha', r'C:\Profile\AppData\Local\Orkestrator\projects\alpha', r'D:\Work\Alpha')
        reg.add('beta', r'\\server\share\inst\beta', r'\\server\share\code\beta')
        return reg

    def test_case_and_separators_do_not_count(self):
        reg = self.registry()
        for cwd in (r'd:\work\alpha', 'D:/Work/Alpha/src', 'D:\\WORK\\ALPHA\\',r'\\?\D:\Work\Alpha\x',
                    r'c:/PROFILE/appdata/local/orkestrator/projects/ALPHA/logs', r'D:\Work\x\..\Alpha'):
            c = P.choose_project(reg, cwd=cwd)
            self.assertEqual((c.source, c.name), (P.FROM_CURRENT_FOLDER, 'alpha'), cwd)

    def test_network_folders(self):
        reg = self.registry()
        for cwd in (r'\\SERVER\Share\code\beta\src', '//server/share/code/beta', r'\\?\UNC\server\share\code\beta'):
            self.assertEqual(P.choose_project(reg, cwd=cwd).name, 'beta', cwd)

    def test_other_drive_or_prefix_is_not_inside(self):
        reg = self.registry()
        for cwd in (r'E:\Work\Alpha', r'D:\Work\Alphabet', r'D:\Work', r'\\server\share\code'):
            c = P.choose_project(reg, cwd=cwd)
            self.assertEqual(c.outcome, P.ASK, cwd)

    def test_instance_option_matches_ignoring_case(self):
        reg = self.registry()
        c = P.choose_project(reg, instance='c:/profile/appdata/local/orkestrator/projects/alpha/')
        self.assertEqual((c.name, c.instance),
                         ('alpha', r'C:\Profile\AppData\Local\Orkestrator\projects\alpha'))
        c = P.choose_project(reg, instance=r'..\Alpha', cwd=r'D:\Work\Other')
        self.assertEqual((c.name, c.instance), (None, r'D:\Work\Other\..\Alpha'))

    def test_same_folder_cannot_be_registered_twice(self):
        reg = self.registry()
        with self.assertRaises(P.ProjectExists):
            reg.add('gamma', r'c:/PROFILE/AppData/Local/Orkestrator/projects/alpha')


class MacPaths(unittest.TestCase):
    def test_letter_case_does_not_count(self):
        reg = P.Registry('darwin')
        reg.add('alpha', '/Volumes/Data/Library/Application Support/Orkestrator/projects/alpha',
                '/Volumes/Data/Code/Alpha')
        c = P.choose_project(reg, cwd='/volumes/data/code/alpha/src')
        self.assertEqual((c.source, c.name), (P.FROM_CURRENT_FOLDER, 'alpha'))


    # The same accented name as one character (typed) and as letter plus accent (from Finder or the disk).
    COMPOSED = '/Volumes/Data/Universit\u00e0'
    DECOMPOSED = '/Volumes/Data/Universita\u0300'

    def test_accented_letters_are_the_same_in_both_forms(self):
        self.assertNotEqual(self.COMPOSED, self.DECOMPOSED)
        self.assertTrue(P.same_path(self.COMPOSED, self.DECOMPOSED, 'darwin'))
        self.assertTrue(P.same_path(self.COMPOSED.upper(), self.DECOMPOSED, 'darwin'))
        self.assertFalse(P.same_path(self.COMPOSED, '/Volumes/Data/Universita', 'darwin'))
        self.assertFalse(P.same_path(self.COMPOSED, self.DECOMPOSED, 'linux'))     # two folders on Linux

    def test_accented_current_folder_is_not_mistaken_for_the_last_used_project(self):
        for registered, current in ((self.COMPOSED, self.DECOMPOSED), (self.DECOMPOSED, self.COMPOSED)):
            reg = P.Registry('darwin')
            reg.add('alpha', '/data/alpha', registered)
            reg.add('beta', '/data/beta')
            reg.mark_used('beta', T0)
            c = P.choose_project(reg, cwd=current + '/src')
            self.assertEqual((c.source, c.name), (P.FROM_CURRENT_FOLDER, 'alpha'))

    def test_accented_instance_folder_cannot_be_registered_twice(self):
        reg = P.Registry('darwin')
        reg.add('alpha', self.COMPOSED)
        self.assertEqual(reg.find_instance(self.DECOMPOSED).name, 'alpha')
        with self.assertRaises(P.ProjectExists):
            reg.add('beta', self.DECOMPOSED)


class PathHelpers(unittest.TestCase):
    def test_windows_letters_are_compared_one_by_one(self):
        self.assertTrue(P.same_path('C:/Citt\u00e0', 'c:/CITT\u00c0', 'win32'))
        self.assertFalse(P.same_path('C:/stra\u00dfe', 'C:/strasse', 'win32'))      # two folders on NTFS

    def test_inside_and_same(self):
        self.assertTrue(P.inside('/a/b/c', '/a/b', 'linux'))
        self.assertTrue(P.inside('/a/b', '/a/b/', 'linux'))
        self.assertFalse(P.inside('/a/bc', '/a/b', 'linux'))
        self.assertFalse(P.inside('/a', '/a/b', 'linux'))
        self.assertTrue(P.inside('/anything', '/', 'linux'))
        self.assertTrue(P.same_path(r'C:\A\B', 'c:/a/b/', 'win32'))
        self.assertFalse(P.same_path('/A', '/a', 'linux'))
        self.assertTrue(P.same_path('/A', '/a', 'darwin'))


if __name__ == '__main__':
    unittest.main()
