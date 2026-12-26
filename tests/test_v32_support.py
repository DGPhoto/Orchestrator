"""V32: shared fixtures. Fake AI programs, gh and browser; the real git only on temporary folders."""
import os
import shutil
import subprocess
from pathlib import Path

from test_v06_wizard import Result, WizardCase  # noqa: F401
from test_v04_menu import Keys  # noqa: F401


def tree(folder):
    """Content of a folder, without the empty lock files left by a look at the project state."""
    return sorted((str(p.relative_to(folder)), p.read_bytes() if p.is_file() else None)
                  for p in Path(folder).rglob('*') if p.suffix != '.lock')


class V32Case(WizardCase):
    LOCAL = ('--name', 'Demo', '--storage', 'local', '--yes')

    def stand_in(self, folder):
        """The command is given from this folder."""
        before = os.getcwd()
        self.addCleanup(os.chdir, before)
        os.chdir(folder)

    def folder(self, name, files):
        folder = self.root / name
        for rel, text in files.items():
            path = folder / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding='utf-8')
        return folder

    def link(self, name, target):
        link = self.root / name
        try:
            os.symlink(target, link, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest('links are not allowed on this computer')
        return link

    def assert_clean_stop(self, code, expected=None):
        self.assertNotEqual(code, 0, self.text)
        if expected is not None:
            self.assertEqual(code, expected, self.text)
        self.assertNotIn('Traceback', self.text)

    @property
    def demo(self):
        return self.engine_instances / 'demo'


class RealGitCase(V32Case):
    def setUp(self):
        super().setUp()
        self.real_git = shutil.which('git')
        if not self.real_git:
            self.skipTest('git is not installed')
        self.which_map['git'] = self.real_git
        self.bare = self.root / 'remote.git'
        self.git('init', '-q', '--bare', str(self.bare))

    def git(self, *args, **kw):
        return subprocess.run([self.real_git, *args], check=True, capture_output=True, text=True, **kw).stdout

    def fake_run(self, argv, **kw):
        if Path(argv[0]).name.startswith('git'):
            self.run_calls.append((list(argv), kw))
            return subprocess.run(argv, **kw)
        return super().fake_run(argv, **kw)

    def refs(self):
        out = self.git('--git-dir', str(self.bare), 'for-each-ref', '--format=%(refname) %(objectname)')
        return out.splitlines()

    def published(self):
        return sorted(self.git('--git-dir', str(self.bare), 'ls-tree', '-r', '--name-only', 'main').splitlines())
