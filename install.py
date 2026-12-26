#!/usr/bin/env python3
"""Install, update or remove Orkestrator. Only Python 3.10 or newer is needed.

  python3 install.py                     install, or update an existing installation
  python3 install.py --target FOLDER     choose the folder without being asked
  python3 install.py --yes               accept every question (for scripts and tests)
  python3 install.py --uninstall         remove Orkestrator (projects are kept)

Windows users double-click ``install.cmd``, macOS users double-click ``install.command``.

Every action on the computer outside the engine folder goes through ``Executor``: the programs
it runs (winget, xcode-select, PowerShell for shortcuts and the user PATH, the final ``ork doctor``)
and the files it reads or changes in the user folders (shell profiles, icons, settings). Tests replace
it with a recorder and check what *would* happen. Files are written only in the chosen folder and in
the user folders taken from ``Computer`` (tests use temporary folders).

Nothing of the person is ever deleted. The manifest of the installation lists every file that the
installation made, with its SHA-256; an update or a removal deletes only those files, and only if they
are unchanged. Anything else found among the engine files (files added by hand, files changed since the
installation) is moved to ``kept-files/<date>`` in the engine folder, never deleted, and replacing a
changed file is asked first. Project folders inside the engine files are refused.

This file must stay readable by old Python versions, so that they can explain that
a newer Python is needed: no syntax newer than Python 3.7 here.
"""
import argparse
import errno
import hashlib
import json
import locale
import ntpath
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

MIN_PYTHON = (3, 10)
PYTHON_URL = 'https://www.python.org/downloads/'
GIT_URL = 'https://git-scm.com/downloads'
SOURCE = Path(__file__).resolve().parent
MANIFEST = '.orchestrator-install.json'
INSTALL_LOCK = '.orchestrator-install.lock'      # held while the installation changes the engine folder
KEPT = 'kept-files'                              # files the installation did not make are moved here
PYTHON_FILE = 'launchers/python-path'            # the Python checked by the installation, for the launchers
UPDATE_SETTINGS = 'supervisor.json'              # automatic updates: settings (V11, orchestrator/ui/updates.py)
UPDATE_FOLDER = 'updates'                        # automatic updates: downloaded versions and records
# Made by the automatic updates in UPDATE_FOLDER: the only names that a removal deletes there.
UPDATE_RECORDS = re.compile(r'(current|update-state)\.json(\.damaged-\d+|\.\d+\.tmp)?|(update|switch|uses)\.lock')
UPDATE_ENGINES = re.compile(r'\d+\.\d+\.\d+(-rc\d+)?-[0-9a-f]{40,64}|\.(stage|trash)-.*')
# What the installation copies into the engine folder. Anything else there is left alone.
ENGINE_ITEMS = ('orchestrator', 'supervisor_runtime', 'schemas', 'launchers', 'examples', 'docs',
                'README.md', 'CHANGELOG.md', 'LICENSE', 'install.py', 'install.cmd', 'install.command')
# Of docs/, only what helps the person who uses Orkestrator: development documents stay in the release (V47).
USER_DOCS = ('guide', 'ADAPTERS.md', 'OPERATIONS.md')
# Copies of launchers/ in the engine folder. The POSIX launcher "orkestrator" stays in launchers/, which is in
# the command list too (see docs/V4-V16.md).
ROOT_LAUNCHERS = ('ork', 'ork.cmd', 'orkestrator.cmd')
POSIX_LAUNCHERS = ('ork',)                       # not copied on Windows, where that folder is in PATH (V47)
EXECUTABLES = ('ork', 'launchers/ork', 'launchers/orkestrator', 'launchers/Orkestrator.command',
               'install.command')
# Before 4.0 the product was called Orchestrator (V40). What an earlier installation made with that name is
# recognised and replaced: launchers {old: the file that takes its place}, icons, lines in the shell profiles.
OLD_NAME = 'Orchestrator'
OLD_LAUNCHERS = {'orchestrator.cmd': 'launchers/ork.cmd', 'launchers/orchestrator.cmd': 'launchers/ork.cmd',
                 'launchers/orchestrator': 'launchers/ork',
                 'launchers/Orchestrator.command': 'launchers/Orkestrator.command'}
PROTECTED = ('instances', KEPT)                  # never replaced nor removed
IGNORE = shutil.ignore_patterns('__pycache__', '*.pyc', '.git', '.DS_Store')
# Written by Python or by the system next to the engine files: they can always be deleted.
GENERATED_DIRS = ('__pycache__',)
GENERATED_NAMES = ('.DS_Store',)
GENERATED_SUFFIXES = ('.pyc', '.pyo')
OLD_SHORTCUT_NAMES = ('Orchestrator.command', 'orchestrator.desktop')
SHORTCUT_NAMES = ('Orkestrator.command', 'orkestrator.desktop') + OLD_SHORTCUT_NAMES
PROFILE_BEGIN = '# >>> Orkestrator >>>'
PROFILE_END = '# <<< Orkestrator <<<'
PROFILE_BLOCKS = ((PROFILE_BEGIN, PROFILE_END), ('# >>> Orchestrator >>>', '# <<< Orchestrator <<<'))
EXIT_BUSY = 3
WINDOWS_KEPT_SHORTCUT = 10                       # exit code of the shortcut script: a foreign one was kept
FILE_ACTIONS = ('exists', 'read_text', 'write_text', 'create_text', 'remove_file', 'make_dirs')
WINGET_GIT = ['install', '--id', 'Git.Git', '-e']
LINUX_GIT = (('apt-get', 'sudo apt-get install git'), ('dnf', 'sudo dnf install git'),
             ('yum', 'sudo yum install git'), ('zypper', 'sudo zypper install git'),
             ('pacman', 'sudo pacman -S git'), ('apk', 'sudo apk add git'))
CLAUDE_DOCS = 'https://docs.claude.com/en/docs/claude-code/setup'
CODEX_DOCS = 'https://github.com/openai/codex'


def decode_output(raw):
    """Text printed by a program: UTF-8, or the encoding of this computer. Never an error (V47)."""
    try:
        text = raw.decode('utf-8')
    except UnicodeDecodeError:
        text = raw.decode(locale.getpreferredencoding(False) or 'ascii', 'replace')
    return text.replace('\r\n', '\n')


class Executor:
    """Runs programs on the computer and changes files in the user folders (shell profiles, icons,
    settings). Tests replace it with a recorder."""

    def run(self, argv, env=None, cwd=None):
        """Run a program in this window and wait for it. Returns the exit code."""
        try:
            return subprocess.run(list(argv), env=env, cwd=cwd).returncode
        except OSError:
            return 127

    def capture(self, argv):
        """Run a short check without input. Returns (exit code, output)."""
        try:
            done = subprocess.run(list(argv), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  stdin=subprocess.DEVNULL, timeout=60)
            return done.returncode, decode_output(done.stdout)
        except (OSError, subprocess.SubprocessError):
            return 127, ''

    # --- files in the user folders ---

    def exists(self, path):
        """True if something has this name (also a broken link)."""
        return os.path.lexists(str(path))

    def read_text(self, path, follow=True):
        """Text of a file; None if it is missing or unreadable, or (follow=False) if it is a link."""
        path = Path(path)
        if not follow and (path.is_symlink() or not path.is_file()):
            return None
        try:
            with open(str(path), encoding='utf-8', newline='') as f:
                return f.read()
        except (OSError, UnicodeDecodeError):
            return None

    def write_text(self, path, text, executable=False):
        """Replace a file atomically: a temporary file beside it, then a rename. A link is followed, so a
        profile kept elsewhere (for example in a dotfiles folder) stays a link."""
        path = Path(os.path.realpath(str(path)))
        try:
            mode = stat.S_IMODE(os.stat(str(path)).st_mode)
        except OSError:
            mode = 0o644
        if executable:
            mode |= stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH
        fd, tmp = tempfile.mkstemp(prefix='.' + path.name + '.', suffix='.tmp', dir=str(path.parent))
        try:
            with os.fdopen(fd, 'w', encoding='utf-8', newline='') as f:
                f.write(text)
            os.chmod(tmp, mode)
            os.replace(tmp, str(path))
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    def create_text(self, path, text, executable=False):
        """Create a new file. Returns False, and writes nothing, if the name is already taken."""
        try:
            fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o755 if executable else 0o644)
        except FileExistsError:
            return False
        try:
            with os.fdopen(fd, 'w', encoding='utf-8', newline='') as f:
                f.write(text)
        except OSError:
            try:
                os.unlink(str(path))                    # half written by us a moment ago
            except OSError:
                pass
            raise
        return True

    def remove_file(self, path):
        os.unlink(str(path))

    def make_dirs(self, path):
        Path(path).mkdir(parents=True, exist_ok=True)


class Computer:
    """Everything the installation reads from or does to the computer."""

    def __init__(self, platform=None, env=None, home=None, which=None, executor=None, ask=None,
                 out=None, version_info=None, python=None, source=None, now=None, pid_alive=None):
        self.platform = sys.platform if platform is None else platform
        self.env = os.environ if env is None else env
        self.home = Path.home() if home is None else Path(home)
        self.which = which or shutil.which
        self.executor = executor or Executor()
        self.ask = ask or input
        self.out = out or sys.stdout
        self.version_info = tuple(version_info or sys.version_info)
        self.python = python or sys.executable
        self.source = Path(source) if source else SOURCE
        self.now = now or time.time
        self.pid_alive = pid_alive

    @property
    def windows(self):
        return self.platform == 'win32'

    @property
    def files(self):
        """The file actions of the executor. An executor made before they existed (only ``run`` and
        ``capture``) gets the real ones."""
        if all(callable(getattr(self.executor, name, None)) for name in FILE_ACTIONS):
            return self.executor
        return Executor()


class Refused(Exception):
    def __init__(self, message, code=1):
        super().__init__(message)
        self.code = code


# --- output and questions --------------------------------------------------------------------

class Session:
    def __init__(self, computer, opts):
        self.c = computer
        self.opts = opts
        self.extra_path = []                      # folders added to PATH for the final checks

    def say(self, text='', level=None):
        if level and 'NO_COLOR' not in self.c.env:
            try:
                from orchestrator.ui.term import colorize
                text = colorize(text, level, self.c.out)
            except ImportError:
                pass
        try:
            self.c.out.write(text + '\n')
        except UnicodeEncodeError:
            encoding = getattr(self.c.out, 'encoding', None) or 'ascii'
            self.c.out.write((text + '\n').encode(encoding, 'replace').decode(encoding))
        self.c.out.flush()

    def step(self, text):
        self.say('')
        self.say('== ' + text)

    def _input(self, prompt):
        try:
            return self.c.ask(prompt)
        except EOFError:
            return None

    def confirm(self, question, default_yes=False):
        """Yes/no question. Only an explicit y or yes (or --yes) is a yes; no answer (end of input)
        means no; anything else, also just Enter, asks again. With ``default_yes`` the prompt shows
        [Y/n] and just Enter accepts the yes shown (end of input is still a no)."""
        choices = '[Y/n]' if default_yes else '[y/n]'
        if self.opts.yes:
            self.say('{} {} yes (--yes)'.format(question, choices))
            return True
        while True:
            answer = self._input('{} {} '.format(question, choices))
            if answer is None:
                self.say('')
                return False
            answer = answer.strip().lower()
            if answer in ('y', 'yes') or (default_yes and answer == ''):
                return True
            if answer in ('n', 'no'):
                return False
            self.say('Please type y (yes) or n (no).')

    def wait(self, text):
        """Wait until the person presses Enter (skipped with --yes)."""
        if not self.opts.yes:
            self._input(text + ' ')

    def text(self, question, default):
        if self.opts.yes:
            return default
        answer = self._input('{} [{}] '.format(question, default))
        return (answer or '').strip() or default


# --- folders ---------------------------------------------------------------------------------

def _full_folder(value):
    return bool(value) and (os.path.isabs(value) or re.match(r'^[A-Za-z]:[\\/]', value) is not None)


def store_python(c):
    """Python from the Microsoft Store. Windows keeps what it writes in AppData in a private folder of that
    Python: other programs (cmd.exe, the icons) never see those files (V47)."""
    return c.windows and '\\windowsapps\\' in str(c.python or '').replace('/', '\\').lower()


def default_target(c):
    """Windows (V47): a folder of the person. A new folder in C:\\ can be changed by every user of the
    computer, so it is only the last resort, when Windows does not tell the folders of the person."""
    if not c.windows:
        return str(c.home / 'Orkestrator')
    local, profile = c.env.get('LOCALAPPDATA'), c.env.get('USERPROFILE')
    if _full_folder(local) and not store_python(c):
        return str(Path(local) / 'Programs' / 'Orkestrator')
    if _full_folder(profile):
        return str(Path(profile) / 'Orkestrator')
    return (c.env.get('SystemDrive') or 'C:') + '\\Orkestrator'


def legacy_windows_target(c):
    """The default folder on Windows before V47."""
    return (c.env.get('SystemDrive') or 'C:') + '\\Orchestrator'


def earlier_target(c):
    """The default folder before 4.0 (V40), used when no other folder was chosen."""
    return legacy_windows_target(c) if c.windows else str(c.home / OLD_NAME)


def installed_target(c):
    """The folder of an installation of this person that is still there, or None: an update goes to the same
    folder, whatever its name (V40). It is the one recorded in the settings or, if they are lost, the earlier
    default folder in the home folder. A folder that merely exists in C:\\ is not trusted: it may have been made
    by someone else."""
    saved = _load_settings(c).get('engine_dir')
    if isinstance(saved, str) and saved.strip() and read_manifest(_resolve(saved)) is not None:
        return saved
    if not c.windows and read_manifest(_resolve(default_target(c))) is None \
            and read_manifest(_resolve(earlier_target(c))) is not None:
        return earlier_target(c)
    return None


def _windows_inside(path, folder):
    path, folder = (ntpath.normcase(ntpath.normpath(str(p))) for p in (path, folder))
    return path == folder or path.startswith(folder.rstrip('\\') + '\\')


def check_store_python(c, target):
    if store_python(c) and any(_windows_inside(target, c.env[v]) for v in ('LOCALAPPDATA', 'APPDATA')
                               if _full_folder(c.env.get(v))):
        raise Refused('This Python comes from the Microsoft Store. Windows hides the files that it writes in {}, so '
                      'Orkestrator would not start. Choose a folder outside AppData with --target, for example {}, '
                      'or install Python from {}. Nothing was changed.'
                      .format(target, default_target(c), PYTHON_URL))


def warn_shared_folder(s, target):
    """Windows (V47): folders outside the personal ones can usually be changed by the other users."""
    c = s.c
    private = [c.env[v] for v in ('USERPROFILE', 'LOCALAPPDATA', 'APPDATA', 'ProgramFiles', 'ProgramW6432')
               if _full_folder(c.env.get(v))]
    if not c.windows or not private or any(_windows_inside(target, p) for p in private):
        return
    s.say('Other people who use this computer may be able to change the files in {}. Orkestrator works there, '
          'but if you share this computer a folder of your own is safer, for example {}.'
          .format(target, default_target(c)), 'WARN')


def _settings_file(c):
    from orchestrator.ui import home
    return home.settings_path(c.platform, c.env, c.home)


def _load_settings(c):
    """Tolerant, like ``home.load_settings``, but read through the executor."""
    text = c.files.read_text(_settings_file(c))
    try:
        data = json.loads((text or '').lstrip('\ufeff'))
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _save_settings(c, data):
    """Same text as ``home.save_settings``, written through the executor; nothing is written if the
    file already has it."""
    path = _settings_file(c)
    text = json.dumps(data, indent=2, ensure_ascii=False, sort_keys=False) + '\n'
    if c.files.read_text(path) == text:
        return
    c.files.make_dirs(path.parent)
    c.files.write_text(path, text)


def _resolve(path):
    return Path(os.path.expanduser(str(path))).resolve()


def _inside(path, folder):
    try:
        path.relative_to(folder)
        return True
    except ValueError:
        return False


def read_manifest(target):
    try:
        data = json.loads((target / MANIFEST).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _names(values):
    """Only plain names from a manifest: never a path, never a protected folder, never a file of the
    installation itself (manifest, lock, temporary folders)."""
    names = []
    for value in values if isinstance(values, list) else []:
        if (isinstance(value, str) and value and value not in ('.', '..') + PROTECTED
                and '/' not in value and '\\' not in value and not value.startswith('.orchestrator-')):
            names.append(value)
    return names


def target_kind(c, target):
    """'new', 'same' (the downloaded files are the target), 'update' or 'foreign'."""
    if target == c.source.resolve():
        return 'same'
    if not target.exists():
        return 'new'
    if not target.is_dir():
        return 'foreign'
    if (target / MANIFEST).is_file():
        return 'update'
    # The installation lock file alone (left by a start of an engine removed meanwhile, or ours while
    # the installation holds it) does not make the folder someone else's.
    return 'new' if not any(p.name != INSTALL_LOCK for p in target.iterdir()) else 'foreign'


def project_places(c, target):
    """Every path of the projects this installation can know: those in <engine>/instances, the default project
    of the settings and the project chosen with ORCH_INSTANCE (the variable that ``ork`` also reads). The same
    project can be there twice, through a link and with its real path: ``check_overlap`` needs both."""
    found = []
    instances = target / 'instances'
    if instances.is_dir():
        found.extend(p for p in sorted(instances.iterdir()) if p.is_dir())
    from orchestrator.ui import home
    default = home.default_instance(_settings_file(c))
    if default is not None and default.is_dir():
        found.append(default.resolve())
    chosen = c.env.get('ORCH_INSTANCE')
    if chosen and _resolve(chosen).is_dir():
        found.append(_resolve(chosen))
    return found


def project_folders(c, target):
    """The projects of ``project_places``, each one once."""
    unique = []
    for folder in project_places(c, target):
        if not any(_same_folder(folder, other) for other in unique):
            unique.append(folder)
    return unique


def has_project(c, target):
    """True if the person already has a project that this installation can know: nothing to ask about a
    "first" one (V48). An empty or half-made folder is not a project."""
    return any(os.path.isfile(str(folder / 'project.json')) for folder in project_places(c, target))


def _same_folder(one, other):
    """Also through a link, or with capital letters that the disk does not tell apart (V47)."""
    try:
        return one == other or os.path.samefile(str(one), str(other))
    except OSError:
        return False


def project_paths(project):
    """The project folder, as written and without links, and the folder of its files (storage.project_dir),
    read tolerantly."""
    paths = [project]
    if _resolve(project) != project:
        paths.append(_resolve(project))
    try:
        data = json.loads((project / 'project.json').read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        data = None
    storage = data.get('storage') if isinstance(data, dict) else None
    folder = storage.get('project_dir') if isinstance(storage, dict) else None
    if isinstance(folder, str) and folder.strip():
        path = Path(os.path.expanduser(folder))
        paths.append(_resolve(path if path.is_absolute() else project / path))
    return paths


def check_overlap(target, names, projects, action):
    """Refuse when a project, or the folder of its files, is (inside) a folder that the installation
    replaces or removes, or holds the whole engine folder."""
    managed = [target / name for name in sorted(names)]
    for project in projects:
        for path in project_paths(project):
            inside = next((m for m in managed if path == m or _inside(path, m)), None)
            if inside is not None:
                raise Refused('The project folder {} is inside {}, which the {} changes. Move the project '
                              'folder outside the Orkestrator folder (or into {}), update its settings, '
                              'then run the {} again. Nothing was changed.'.format(
                                  path, inside, action, target / 'instances', action))
            if path == target or _inside(target, path):
                raise Refused('The Orkestrator folder {} is inside the project folder {}. Choose another '
                              'folder for Orkestrator. Nothing was changed.'.format(target, path))


class InstallLock:
    """Only one installation, update or removal at a time in an engine folder, and none while an engine
    runs from it: every engine start (``ork start``, ``start``, ``supervise``, any ``--instance``) holds a
    use of the installation, registered under this same lock (``orchestrator.core.util``).

    V25: it is held for everything that reads or changes the installation (state, files, icons, command
    list, settings, manifest), also on the first creation of the folder (``create``); its file is removed
    only while still held (``release_removing``), so two holders can never exist at once."""

    def __init__(self, target, action='installation', create=False):
        self.target = target
        self.path = target / INSTALL_LOCK
        self.action = action
        self.create = create
        self.created = False
        self.lock = None

    def __enter__(self):
        from orchestrator.core.util import acquire_stable, installation_users
        if self.create and not self.target.exists():
            self.target.mkdir(parents=True)
            self.created = True
        if not self.path.parent.is_dir():
            return self                                 # removal of a folder that is not there: no manifest
        lock = acquire_stable(self.path, make_parent=False)
        if lock is None:
            raise Refused('Another installation, update or removal of Orkestrator is running in {}, or an '
                          'engine is starting from it. Wait until it ends, then try again.'
                          .format(self.path.parent), EXIT_BUSY)
        self.lock = lock
        try:
            users = installation_users(self.target)
        except BaseException:
            self.__exit__()
            raise
        if users:
            self.__exit__()
            raise Refused('Orkestrator is running from {} for: {}. {}'.format(
                self.target, describe_users(users),
                stop_advice(self.target, [user.get('instance') for user in users], self.action)), EXIT_BUSY)
        return self

    def __exit__(self, *exc):
        if self.lock is not None:
            from orchestrator.core.util import release_removing
            lock, self.lock = self.lock, None
            release_removing(lock)
        return False


def describe_users(users):
    seen = []
    for user in users:
        instance = user.get('instance')
        pid = user.get('pid')
        text = str(instance) if isinstance(instance, str) and instance else 'a project'
        if type(pid) is int:
            text += ' (process {})'.format(pid)
        if text not in seen:
            seen.append(text)
    return ', '.join(seen)


def stop_advice(target, projects, action):
    """The commands that stop these projects (V49). A plain "ork stop" stops only the default project, and
    "ork" is found in every terminal window only if it was added to the command list (PATH)."""
    commands = []
    for project in projects:
        command = 'ork stop'
        if project:
            text = str(project)
            special = os.name != 'nt' and any(ch in text for ch in '"$`\\')
            command += ' --instance ' + (_sh_quote(text) if special else '"{}"'.format(text))
        if command not in commands:
            commands.append(command)
    advice = 'Stop it first with: {} (then run the {} again).'.format(' and then: '.join(commands), action)
    if not (read_manifest(target) or {}).get('path'):
        folders = (target, target / 'launchers')
        names = ('ork.cmd',) if os.name == 'nt' else ('ork',)
        found = [folder / name for folder in folders for name in names if (folder / name).is_file()]
        if found:
            advice += ' If "ork" is not found, type the full path instead of ork: {}'.format(found[0])
    return advice


class ProjectsHeld:
    """Checks that no engine runs for the projects of this installation and keeps ``ork start``
    away while the files change: it holds each project's start lock (the one ``ork start`` takes)."""

    def __init__(self, c, target, action, check=True):
        self.c, self.target, self.action, self.check = c, target, action, check
        self.locks = []

    def __enter__(self):
        if not self.check:                              # a new folder has no projects yet
            return self
        from types import SimpleNamespace
        from orchestrator.core.util import ProcessLock, pid_alive
        from orchestrator.ui.commands import engine_state
        ctx = SimpleNamespace(now=self.c.now, pid_alive=self.c.pid_alive or pid_alive)
        busy = []
        try:
            for project in project_folders(self.c, self.target):
                if (project / 'state').is_dir():
                    lock = ProcessLock(project / 'state' / 'launcher.lock')
                    if not lock.try_acquire():
                        busy.append(project)            # "ork start" is starting it right now
                        continue
                    self.locks.append(lock)
                if engine_state(project, ctx) != 'stopped':
                    busy.append(project)
        except BaseException:
            self.release()
            raise
        if busy:
            self.release()
            raise Refused('Orkestrator is running for: {}. {}'.format(
                ', '.join(str(p) for p in busy), stop_advice(self.target, busy, self.action)), EXIT_BUSY)
        return self

    def release(self):
        while self.locks:
            self.locks.pop().release()

    def __exit__(self, *exc):
        self.release()
        return False


# --- inventory of the installed files --------------------------------------------------------

def _sha256(path):
    """SHA-256 of a regular file; None for a link, a folder or an unreadable file."""
    path = Path(path)
    if path.is_symlink() or not path.is_file():
        return None
    digest = hashlib.sha256()
    try:
        with open(str(path), 'rb') as f:
            for chunk in iter(lambda: f.read(1 << 16), b''):
                digest.update(chunk)
    except OSError:
        return None
    return digest.hexdigest()


def _sha256_text(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def _generated(rel):
    parts = rel.split('/')
    return (any(p in GENERATED_DIRS for p in parts[:-1]) or parts[-1] in GENERATED_NAMES
            or parts[-1].endswith(GENERATED_SUFFIXES))


def walk_files(root, names):
    """Relative paths (with /) of the files and links under root/name for each name. Links are listed,
    never followed."""
    found = []
    for name in sorted(names):
        base = root / name
        if base.is_symlink() or (base.exists() and not base.is_dir()):
            found.append(name)
            continue
        if not base.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(str(base)):
            here = Path(dirpath).relative_to(root).as_posix()
            for d in list(dirnames):
                if os.path.islink(os.path.join(dirpath, d)):
                    dirnames.remove(d)
                    found.append(here + '/' + d)
            found.extend(here + '/' + f for f in filenames)
    return sorted(found)


def inventory_of(root, names):
    """{relative path: SHA-256} of every file under root/name (links are never part of it)."""
    files = {}
    for rel in walk_files(root, names):
        digest = _sha256(root / rel)
        if digest is not None:
            files[rel] = digest
    return files


def read_inventory(manifest):
    """The files recorded by the installation, or None for a manifest written before they were recorded."""
    files = (manifest or {}).get('files')
    if not isinstance(files, dict):
        return None
    return {k: v for k, v in files.items() if isinstance(k, str) and isinstance(v, str)
            and k and not k.startswith('/') and '\\' not in k and '..' not in k.split('/')}


def foreign_files(root, names, inventory):
    """(changed, added): files under the given names that changed since the installation made them, and
    files that the installation did not make. Python caches are neither."""
    changed, added = [], []
    for rel in walk_files(root, names):
        if _generated(rel):
            continue
        if rel in inventory and not (root / rel).is_symlink():
            if _sha256(root / rel) != inventory[rel]:
                changed.append(rel)
        else:
            added.append(rel)
    return changed, added


def prune(root, inventory):
    """Delete under ``root`` only the files that the installation made and that are unchanged (same SHA-256
    as in ``inventory``, keyed by the path relative to ``root``) and Python caches, then the folders left
    empty. Links and every other file stay. Returns True if ``root`` itself is gone."""
    if root.is_symlink() or not root.is_dir():
        return False
    for dirpath, dirnames, filenames in os.walk(str(root), topdown=False):
        here = Path(dirpath)
        for name in filenames:
            path = here / name
            rel = path.relative_to(root).as_posix()
            if path.is_symlink():
                continue
            if _generated(rel) or (rel in inventory and _sha256(path) == inventory[rel]):
                try:
                    path.unlink()
                except OSError:
                    pass
        try:
            here.rmdir()                            # only if empty
        except OSError:
            pass
    return not root.exists()


class Kept:
    """``<engine>/kept-files/<date>``: files that the installation did not make, or that were changed, are
    moved here instead of being deleted. The folder is made only when something has to go there."""

    def __init__(self, c, target):
        self.c, self.target = c, target
        self.path = None
        self.files = []

    def folder(self):
        if self.path is None:
            base = self.target / KEPT
            base.mkdir(exist_ok=True)
            stamp = time.strftime('%Y-%m-%d %H-%M-%S', time.gmtime(self.c.now()))
            number = 1
            while True:
                candidate = base / (stamp if number == 1 else '{} ({})'.format(stamp, number))
                try:
                    candidate.mkdir()
                    break
                except FileExistsError:
                    number += 1
            self.path = candidate
        return self.path

    def take(self, path, rel):
        """Move one file (or link) to the same relative path in the kept folder."""
        dst = self.folder() / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        os.replace(str(path), str(dst))
        self.files.append(rel)

    def take_all(self, folder):
        """Move what is left in ``folder`` (keeping the relative paths), then remove the empty folder."""
        names = sorted(os.listdir(str(folder)))
        self.files.extend(walk_files(folder, names))
        for name in names:
            os.replace(str(folder / name), str(self.folder() / name))
        folder.rmdir()

    def report(self, s):
        if self.files:
            s.say('{} file(s) that the installation did not make, or that were changed after it, were moved '
                  'to {} (nothing was deleted). Delete that folder when you no longer need it.'
                  .format(len(self.files), self.path), 'WARN')


def describe_foreign(s, changed, added, legacy, kept_hint):
    if legacy and (changed or added):
        s.say('This Orkestrator folder was made by an earlier installation that did not record its files. '
              'The previous files will be moved to {} instead of being deleted.'.format(kept_hint))
        return
    if added:
        s.say('{} file(s) in the Orkestrator folders were not made by the installation, for example {}. '
              'They will be moved to {}, not deleted.'.format(len(added), added[0], kept_hint))
    if changed:
        s.say('{} Orkestrator file(s) were changed after the installation:'.format(len(changed)), 'WARN')
        for rel in changed[:10]:
            s.say('  ' + rel)
        if len(changed) > 10:
            s.say('  ... and {} more'.format(len(changed) - 10))
        s.say('Your changed copies will be moved to {}, not deleted.'.format(kept_hint))


# --- copying the engine ----------------------------------------------------------------------

def _make_executable(path):
    try:
        mode = path.stat().st_mode
        path.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    except OSError:
        pass


def python_path_text(c):
    """The Python running this installation (it passed the version check), for the launchers. Only a full
    path; on Windows only plain ASCII text, which cmd.exe reads the same in every code page."""
    path = str(c.python or '')
    absolute = re.match(r'^[A-Za-z]:\\', path) is not None if c.windows else path.startswith('/')
    if not absolute or '\n' in path or '\r' in path:
        return None
    if c.windows:
        try:
            path.encode('ascii')
        except UnicodeEncodeError:
            return None
    return path


def _ignore_in(root):
    """copytree filter: IGNORE everywhere and, directly in docs/, everything but USER_DOCS (V47)."""
    def ignore(folder, names):
        skip = set(IGNORE(folder, names))
        if root.name == 'docs' and Path(folder) == root:
            skip |= {n for n in names if n not in USER_DOCS}
        return skip
    return ignore


def root_launchers(c):
    return [n for n in ROOT_LAUNCHERS if not (c.windows and n in POSIX_LAUNCHERS)]


def stage_engine(c, stage):
    """Copy the engine into the temporary folder ``stage``. Returns the item names."""
    source = c.source
    items = []
    for name in ENGINE_ITEMS:
        src = source / name
        if src.is_dir():
            shutil.copytree(str(src), str(stage / name), ignore=_ignore_in(src))
        elif src.is_file():
            shutil.copy2(str(src), str(stage / name))
        else:
            continue
        items.append(name)
    for name in root_launchers(c):
        src = source / 'launchers' / name
        if src.is_file():
            shutil.copy2(str(src), str(stage / name))
            items.append(name)
    text = python_path_text(c)
    if text and (stage / 'launchers').is_dir():
        (stage / PYTHON_FILE).write_text(text, encoding='utf-8')
    if not c.windows:
        for name in EXECUTABLES:
            if (stage / name).is_file():
                _make_executable(stage / name)
    return items


def copy_engine(c, target, previous):
    """Copy the engine into ``target``: first into a temporary folder beside it, then swap item by item.
    ``previous`` is the manifest of the installation being replaced ({} for a new folder).

    The previous items go to a temporary folder; afterwards only the files listed, unchanged, in the
    previous inventory (and Python caches) are deleted, everything else is moved to kept-files.
    If the swap fails, the previous files are put back. Returns (items, files, kept)."""
    target.mkdir(parents=True, exist_ok=True)
    old_inventory = read_inventory(previous) or {}
    stage = Path(tempfile.mkdtemp(prefix='.orchestrator-new-', dir=str(target)))
    backup = Path(tempfile.mkdtemp(prefix='.orchestrator-old-', dir=str(target)))
    kept = Kept(c, target)
    files = None
    keep_backup = False
    try:
        items = stage_engine(c, stage)
        files = inventory_of(stage, items)
        moved, placed = [], []
        try:
            for name in sorted(set(items) | set(_names(previous.get('items')))):
                old = target / name
                if old.exists() or old.is_symlink():
                    os.replace(str(old), str(backup / name))
                    moved.append(name)
            for name in items:
                os.replace(str(stage / name), str(target / name))
                placed.append(name)
        except OSError as ex:
            if not restore_previous(target, backup, placed, moved, stage):
                keep_backup = True
                raise OSError('{} (the previous files are kept in {})'.format(ex, backup))
            raise
        return items, files, kept
    finally:
        if files is not None:
            if not prune(stage, files):
                kept.take_all(stage)
        else:
            # Failed while copying: this run made the folder moments ago, it holds only its own copies.
            shutil.rmtree(str(stage), ignore_errors=True)
        if not keep_backup and not prune(backup, old_inventory):
            kept.take_all(backup)


def restore_previous(target, backup, placed, moved, stage):
    """Put the previous files back after a failed swap; the new items go back to ``stage``. Tries every
    item even if one fails; returns False if something could not be put back (the backup folder must
    then be kept)."""
    complete = True
    for name in placed:
        try:
            os.replace(str(target / name), str(stage / name))
        except OSError:
            complete = False
    for name in moved:
        try:
            os.replace(str(backup / name), str(target / name))
        except OSError:
            complete = False
    return complete


def retire(c, target, rels, inventory):
    """Removal: move each of ``rels`` (paths relative to ``target``) to a temporary folder, delete there
    only the unchanged files of the inventory and move the rest to kept-files. Returns the Kept record."""
    kept = Kept(c, target)
    backup = Path(tempfile.mkdtemp(prefix='.orchestrator-old-', dir=str(target)))
    try:
        for rel in sorted(rels):
            path = target / rel
            if not (path.exists() or path.is_symlink()):
                continue
            (backup / rel).parent.mkdir(parents=True, exist_ok=True)
            os.replace(str(path), str(backup / rel))
    finally:
        if not prune(backup, inventory):
            kept.take_all(backup)
    return kept


def _own_or_keep(path, rel, recorded, same_as, kept):
    """Before replacing ``path``: if it exists and is neither the recorded file nor identical to the new
    one, move it to kept-files."""
    if not (path.exists() or path.is_symlink()):
        return
    known = {recorded, same_as} - {None}
    if path.is_symlink() or path.is_dir() or _sha256(path) not in known:
        kept.take(path, rel)


def remove_old_launchers(target, files):
    """The launchers with the name used before 4.0 (V40), when the new files were copied over an earlier version.
    Only unchanged ones are deleted: the file recorded by the installation, or the text of the launcher that
    takes its place (the double-click launcher differs only in the name). Any other file stays."""
    for name, now in OLD_LAUNCHERS.items():
        path = target / name
        if path.is_symlink() or not path.is_file():
            continue
        try:
            text = path.read_bytes()
            new = (target / now).read_bytes()
        except OSError:
            continue
        known = [_launcher_text(new)]
        if (files.get(name) is not None and _sha256(path) == files[name]) or _launcher_text(text) in known:
            try:
                path.unlink()
            except OSError:
                continue
            files.pop(name, None)


def _launcher_text(raw):
    """A launcher without its comments, with the old and the new product name made equal."""
    lines = [line for line in raw.replace(b'\r\n', b'\n').split(b'\n')
             if not re.match(rb'\s*(#(?!!)|rem\b)', line)]
    return re.sub(rb'Orchestrator|Orkestrator', b'', b'\n'.join(lines)).strip()


def refresh_root_launchers(c, target, files, kept):
    """Used when the downloaded folder itself is the engine folder. A file with the name of a launcher that
    the installation did not make (or that was changed) is moved to kept-files first."""
    items = []
    if c.windows:                                       # copied there before V47: removed only if unchanged
        for name in POSIX_LAUNCHERS:
            if name in files and _sha256(target / name) == files[name]:
                (target / name).unlink()
                del files[name]
    remove_old_launchers(target, files)
    if not c.windows:                                   # some programs lose the file mode in a zip (V47)
        for name in EXECUTABLES:
            if (target / name).is_file():
                _make_executable(target / name)
    for name in root_launchers(c):
        src = target / 'launchers' / name
        if not src.is_file():
            continue
        dst = target / name
        _own_or_keep(dst, name, files.get(name), _sha256(src), kept)
        shutil.copy2(str(src), str(dst))
        if not c.windows:
            _make_executable(dst)
        files[name] = _sha256(dst)
        items.append(name)
    text = python_path_text(c)
    path = target / PYTHON_FILE
    if text and path.parent.is_dir():
        _own_or_keep(path, PYTHON_FILE, files.get(PYTHON_FILE), _sha256_text(text), kept)
        path.write_text(text, encoding='utf-8')
        files[PYTHON_FILE] = _sha256(path)
    return items


# --- automatic updates (V11) -----------------------------------------------------------------

class UpdatesHeld:
    """While the files of the installation change, no automatic update can act. ``ork update`` may be running
    with no project open, so the locks of the projects are not enough."""

    def __init__(self, target, action):
        self.folder, self.action, self.lock = target / UPDATE_FOLDER, action, None

    def __enter__(self):
        if self.folder.is_dir():
            from supervisor_runtime.local import Lock
            from supervisor_runtime.updates import LOCK_FILE
            lock = Lock(self.folder / LOCK_FILE)
            if not lock.acquire():
                raise Refused('Orkestrator is installing an update by itself in {}. Wait a few minutes, then run '
                              'the {} again. Nothing was changed.'.format(self.folder.parent, self.action), EXIT_BUSY)
            self.lock = lock
        return self

    def release(self):
        if self.lock is not None:
            self.lock.release()
            self.lock = None

    def __exit__(self, *exc):
        self.release()
        return False


def set_up_updates(s, target):
    """The version just installed is the one to start, and the settings have the right paths for this computer.
    What the person chose (on or off, which versions) is kept. Call it inside ``UpdatesHeld``."""
    from orchestrator.ui import updates
    from supervisor_runtime.updates import forget_selection
    c = s.c
    if (target / UPDATE_FOLDER).is_dir():
        forget_selection(target / UPDATE_FOLDER, locked=True)
    path = target / UPDATE_SETTINGS
    previous = None
    if path.is_file():
        if updates.read_policy(target).damaged:
            os.replace(str(path), str(path.with_name(path.name + '.damaged')))
            s.say('The settings of the automatic updates could not be read: they were made again. Check them with: '
                  'ork settings', 'WARN')
        else:
            previous = json.loads(path.read_text(encoding='utf-8-sig'))
    updates.write_json(path, updates.new_settings(target, c.python, c.which('git'), previous))


def remove_updates(target):
    """Removal: the downloaded versions, their records and the settings. Any other file stays."""
    folder = target / UPDATE_FOLDER
    for path in (target / UPDATE_SETTINGS, target / (UPDATE_SETTINGS + '.damaged')):
        if path.is_file() and not path.is_symlink():
            path.unlink()
    if folder.is_symlink() or not folder.is_dir():
        return
    engines = folder / 'engines'
    if engines.is_dir() and not engines.is_symlink():
        for child in list(engines.iterdir()):
            if UPDATE_ENGINES.fullmatch(child.name) and not child.is_symlink():
                remove_tree(child)
    for name in ('mirror.git', 'uses'):
        if (folder / name).is_dir() and not (folder / name).is_symlink():
            remove_tree(folder / name)
    for child in list(folder.iterdir()):
        if UPDATE_RECORDS.fullmatch(child.name) and child.is_file():
            child.unlink()
    for path in (engines, folder):
        try:
            path.rmdir()                                # only if nothing else is left
        except OSError:
            pass


def remove_tree(path):
    """Windows: the files that git keeps are read-only, and must be made writable before deleting them."""
    def again(function, name, _error):
        try:
            os.chmod(name, stat.S_IWRITE | stat.S_IREAD)
            function(name)
        except OSError:
            pass
    shutil.rmtree(str(path), onerror=again)


# --- shortcuts -------------------------------------------------------------------------------

def _ps_quote(text):
    return "'" + str(text).replace("'", "''") + "'"


def powershell(c, script):
    exe = c.which('powershell') or c.which('pwsh') or 'powershell.exe'
    return [exe, '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-Command', script]


WINDOWS_SHORTCUT_DIRS = "@([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'))"


def _windows_shortcut_arguments(target):
    return '/s /k ""' + str(target) + '\\ork.cmd""'


# An existing Orkestrator.lnk is ours only if it opens this installation (same arguments, our description).
_WINDOWS_OURS = ("($o.Arguments -eq $a) -and ($o.Description -eq 'Orkestrator') "
                 "-and ($o.TargetPath -eq $env:ComSpec)")
# The icon with the name used before 4.0 (V40), by the same rule.
_WINDOWS_REMOVE_OLD = ("$q = Join-Path $dir 'Orchestrator.lnk'; "
                       'if (Test-Path -LiteralPath $q) { $o = $ws.CreateShortcut($q); if ('
                       + _WINDOWS_OURS.replace('Orkestrator', OLD_NAME) + ') { '
                       'Remove-Item -LiteralPath $q -ErrorAction SilentlyContinue } }')


def windows_shortcut_script(target):
    """Create Orkestrator.lnk on the Desktop and in the Start menu. A file with that name that this
    installation did not make is left as it is (exit code WINDOWS_KEPT_SHORTCUT). Our icon with the earlier
    name goes away once the new one is there."""
    return ('$ws = New-Object -ComObject WScript.Shell; '
            '$a = ' + _ps_quote(_windows_shortcut_arguments(target)) + '; $kept = 0; '
            'foreach ($dir in ' + WINDOWS_SHORTCUT_DIRS + ') { '
            "$p = Join-Path $dir 'Orkestrator.lnk'; "
            'if (Test-Path -LiteralPath $p) { $o = $ws.CreateShortcut($p); '
            'if (-not (' + _WINDOWS_OURS + ')) { $kept = 1; continue } }; '
            '$s = $ws.CreateShortcut($p); '
            '$s.TargetPath = $env:ComSpec; '
            '$s.Arguments = $a; '
            '$s.WorkingDirectory = ' + _ps_quote(target) + '; '
            "$s.Description = 'Orkestrator'; $s.Save(); " + _WINDOWS_REMOVE_OLD + ' }; '
            'if ($kept) { exit ' + str(WINDOWS_KEPT_SHORTCUT) + ' }')


def windows_unshortcut_script(target):
    """Remove only the Orkestrator.lnk files (and those with the earlier name) that still open this
    installation."""
    return ('$ws = New-Object -ComObject WScript.Shell; '
            '$a = ' + _ps_quote(_windows_shortcut_arguments(target)) + '; '
            'foreach ($dir in ' + WINDOWS_SHORTCUT_DIRS + ') { '
            "$p = Join-Path $dir 'Orkestrator.lnk'; "
            'if (Test-Path -LiteralPath $p) { $o = $ws.CreateShortcut($p); if (' + _WINDOWS_OURS + ') { '
            "Remove-Item -LiteralPath (Join-Path $dir 'Orkestrator.lnk') -ErrorAction SilentlyContinue } }; "
            + _WINDOWS_REMOVE_OLD + ' }')


def _sh_quote(text):
    return "'" + str(text).replace("'", "'\\''") + "'"


def _desktop_quote(text):
    escaped = str(text)
    for ch in ('\\', '"', '`', '$'):
        escaped = escaped.replace(ch, '\\' + ch)
    return '"' + escaped.replace('%', '%%') + '"'


def linux_desktop_dir(c):
    """The Desktop folder (it may have a translated name, from ~/.config/user-dirs.dirs)."""
    xdg = c.env.get('XDG_CONFIG_HOME')
    config = Path(xdg) if xdg and os.path.isabs(xdg) else c.home / '.config'
    try:
        for line in (config / 'user-dirs.dirs').read_text(encoding='utf-8').splitlines():
            m = re.match(r'\s*XDG_DESKTOP_DIR\s*=\s*"(.*)"\s*$', line)
            if m:
                value = m.group(1).replace('$HOME', str(c.home))
                if os.path.isabs(value):
                    return Path(value)
    except OSError:
        pass
    return c.home / 'Desktop'


def linux_menu_dir(c):
    data = c.env.get('XDG_DATA_HOME')
    base = Path(data) if data and os.path.isabs(data) else c.home / '.local' / 'share'
    return base / 'applications'


def posix_shortcut_paths(c):
    if c.platform == 'darwin':
        return [c.home / 'Desktop' / 'Orkestrator.command']
    return [linux_menu_dir(c) / 'orkestrator.desktop', linux_desktop_dir(c) / 'orkestrator.desktop']


def shortcut_text(c, target, name='Orkestrator'):
    """The content of the POSIX icon files (the same for every place on one system). ``name``: OLD_NAME for
    the text written before 4.0."""
    window = target / 'launchers' / (name + '.command')
    if c.platform == 'darwin':
        return '#!/bin/sh\n# Opens {} (created by the installation).\nexec {} "$@"\n'.format(
            name, _sh_quote(window))
    return ('[Desktop Entry]\nType=Application\nVersion=1.0\nName={}\n'
            'Comment=Open {}\nExec={}\nPath={}\nIcon=utilities-terminal\n'
            'Terminal=true\nCategories=Development;\n').format(name, name, _desktop_quote(window), target)


def shortcut_hashes(manifest):
    data = (manifest or {}).get('shortcut_files')
    return {k: v for k, v in data.items() if isinstance(k, str) and isinstance(v, str)} \
        if isinstance(data, dict) else {}


def _our_shortcut(c, path, target, recorded):
    """True if ``path`` is a plain file that this installation made: the text it writes today, or the
    text recorded in the manifest when it was made."""
    text = c.files.read_text(path, follow=False)
    if text is None:
        return False
    name = OLD_NAME if path.name in OLD_SHORTCUT_NAMES else 'Orkestrator'
    return text == shortcut_text(c, target, name) or (recorded is not None and _sha256_text(text) == recorded)


def create_shortcuts(s, target, previous):
    """Icons. A file with the same name that this installation did not make is never replaced.
    Returns (paths, {path: SHA-256})."""
    c = s.c
    if c.windows:
        code = c.executor.run(powershell(c, windows_shortcut_script(target)))
        if code in (0, WINDOWS_KEPT_SHORTCUT):
            s.say('Added an Orkestrator icon to the Desktop and to the Start menu.', 'OK')
            if code == WINDOWS_KEPT_SHORTCUT:
                s.say('An "Orkestrator" shortcut that was not made by this installation was left as it is.',
                      'WARN')
            return ['windows'], {}
        s.say('The Desktop icon could not be created. You can still type: ork', 'WARN')
        return [], {}
    fs = c.files
    text = shortcut_text(c, target)
    recorded = shortcut_hashes(previous)
    made, earlier, hashes = [], [], {}
    for path in posix_shortcut_paths(c):
        try:
            if path.name == 'orkestrator.desktop' and path.parent.name == 'applications':
                fs.make_dirs(path.parent)
            elif not path.parent.is_dir():
                continue                              # no Desktop folder: nothing to add there
            if fs.create_text(path, text, executable=True):
                pass
            elif _our_shortcut(c, path, target, recorded.get(str(path))):
                fs.write_text(path, text, executable=True)
            elif str(path) in recorded and _unreadable(path):
                raise PermissionError(errno.EACCES, os.strerror(errno.EACCES))
            else:
                s.say('{} already exists and was not made by this installation: it was left as it is, '
                      'so no icon was added there.'.format(path), 'WARN')
                continue
        except OSError as ex:
            explain_no_icon(s, target, path, ex)
            if str(path) in recorded:                 # an earlier icon may be there: a removal must find it
                earlier.append(str(path))
                hashes[str(path)] = recorded[str(path)]
            continue
        made.append(str(path))
        hashes[str(path)] = _sha256_text(text)
    if made:
        s.say('Added an Orkestrator icon: ' + ', '.join(made), 'OK')
        if c.platform == 'linux' and any(p.endswith('orkestrator.desktop') and 'applications' not in p for p in made):
            s.say('If the Desktop icon does not open, right-click it and choose "Allow Launching".')
    for value in replace_old_shortcuts(s, target, previous, [Path(p).parent for p in made]):
        earlier.append(value)
        if value in recorded:
            hashes[value] = recorded[value]
    return made + earlier, hashes


def replace_old_shortcuts(s, target, previous, places):
    """Remove the icons with the name used before 4.0 (V40), where the new icon is now in ``places``. Only icons
    recorded by the installation that are still ours. Returns the recorded ones that are still there: the person
    is told about each of them, because the file they open is gone after an update."""
    c = s.c
    recorded, left = shortcut_hashes(previous), []
    works = c.files.exists(target / 'launchers' / (OLD_NAME + '.command'))   # a changed one can stay (same folder)
    for value in sorted({p for p in (previous or {}).get('shortcuts', []) if isinstance(p, str)}):
        path = Path(value)
        if path.name not in OLD_SHORTCUT_NAMES or not c.files.exists(path):
            continue
        if path.parent not in places:
            why = 'was left there, because no new icon was added in that folder'
        elif _our_shortcut(c, path, target, recorded.get(value)):
            try:
                c.files.remove_file(path)
                continue
            except OSError as ex:
                why = 'could not be removed: ' + reason_of(ex)
        elif _unreadable(path):
            why = 'was left there: this program is not allowed to read it'
        else:
            why = 'was changed after the installation: it was left as it is'
        left.append(value)
        s.say('The earlier icon {} {}.{}'.format(
            value, why, '' if works else ' It does not open Orkestrator any more: delete it yourself. '
            'You can always use: {}'.format(target / launcher_name(c))), 'WARN')
    return left


def _unreadable(path):
    """A plain file that exists but cannot be opened by this program."""
    try:
        if path.is_symlink() or not path.is_file():
            return False
        with open(str(path), 'rb'):
            return False
    except OSError:
        return True


def reason_of(ex):
    if isinstance(ex, PermissionError):
        return 'this program is not allowed to write there'
    return ex.strerror or str(ex)


def explain_no_icon(s, target, path, ex):
    """An icon that cannot be written never stops the installation (V47): say what is missing and why."""
    s.say('The Orkestrator icon could not be created in {}: {}.'.format(path.parent, reason_of(ex)), 'WARN')
    if s.c.platform == 'darwin' and isinstance(ex, PermissionError):
        s.say('macOS did not let this window use your Desktop. To add the icon later: open System Settings, '
              'Privacy & Security, Files and Folders, turn on "Desktop Folder" for Terminal, then run the '
              'installation again.')
    s.say('Orkestrator works without the icon and the installation goes on. You can always use: '
          + str(target / launcher_name(s.c)))


def remove_shortcuts(s, target, manifest):
    """Remove only the icons recorded in the manifest that are still recognisably ours."""
    c = s.c
    recorded = [p for p in (manifest or {}).get('shortcuts', []) if isinstance(p, str)]
    if c.windows:
        if 'windows' in recorded:
            c.executor.run(powershell(c, windows_unshortcut_script(target)))
        return
    hashes = shortcut_hashes(manifest)
    for value in sorted(set(recorded)):
        path = Path(value)
        if path.name not in SHORTCUT_NAMES or not c.files.exists(path):
            continue
        if _our_shortcut(c, path, target, hashes.get(value)):
            try:
                c.files.remove_file(path)
            except OSError as ex:
                s.say('The icon {} could not be removed: {}. Delete it yourself.'.format(value, reason_of(ex)), 'WARN')
                continue
            s.say('Removed the icon ' + value)
        elif _unreadable(path):
            s.say('The icon {} was left there: this program is not allowed to read it. If it opens Orkestrator, '
                  'delete it yourself.'.format(value), 'WARN')
        else:
            s.say('{} was changed after the installation: it was left as it is.'.format(value), 'WARN')


# --- PATH ------------------------------------------------------------------------------------

def windows_path_script(target, add):
    """Edit the user PATH in the registry, keeping %VARIABLES% as they are."""
    script = ('$d = ' + _ps_quote(target) + '; '
              "$k = [Microsoft.Win32.Registry]::CurrentUser.CreateSubKey('Environment'); "
              "$p = [string]$k.GetValue('Path', '', 'DoNotExpandEnvironmentNames'); "
              "$parts = @($p -split ';' | Where-Object { $_ -and ($_.TrimEnd('\\') -ne $d.TrimEnd('\\')) }); ")
    script += '$parts += $d; ' if add else ''
    return script + ("$k.SetValue('Path', ($parts -join ';'), 'ExpandString'); $k.Close(); "
                     # Setting a user variable tells open programs that the environment changed.
                     "[Environment]::SetEnvironmentVariable('ORCHESTRATOR_PATH_REFRESH', $null, 'User')")


def profile_files(c, create=True):
    if c.platform == 'darwin':
        names = ['.zprofile', '.bash_profile']
        always = '.zprofile'
    else:
        names = ['.profile', '.bash_profile', '.bash_login', '.bashrc', '.zshrc']
        always = '.profile'
    # Linux (V47): a new terminal window reads only the file of its shell, not ~/.profile. If that file is
    # missing it is created, otherwise "ork" would be found only after the next sign-in, or never.
    own = {'bash': '.bashrc', 'zsh': '.zshrc'}.get(shell_name(c)) if c.platform != 'darwin' else None
    return [c.home / n for n in names if (create and n in (always, own)) or c.files.exists(c.home / n)]


def shell_name(c):
    return (c.env.get('SHELL') or '').rstrip('/').rsplit('/', 1)[-1]


def _has_block(text):
    return any(begin in text for begin, _end in PROFILE_BLOCKS)


def _without_block(text):
    """Without our lines, also those written with the product name used before 4.0 (V40)."""
    for begin, end in PROFILE_BLOCKS:
        if begin in text:
            pattern = re.compile(r'\n?' + re.escape(begin) + r'.*?' + re.escape(end) + r'\n?', re.S)
            text = pattern.sub('\n', text).lstrip('\n')
    return text


def profile_block(target):
    """PATH lines for a POSIX shell profile: the engine folder ("ork") and, after it, <engine>/launchers
    ("orkestrator")."""
    lines = []
    # launchers first: each line puts its folder in front, so the engine folder ends up first in PATH.
    for path in (Path(target) / 'launchers', Path(target)):
        folder = str(path)
        for ch in ('\\', '"', '`', '$'):
            folder = folder.replace(ch, '\\' + ch)
        lines.append('case ":$PATH:" in *":{}:"*) ;; *) PATH="{}:$PATH"; export PATH ;; esac'.format(folder, folder))
    return '{}\n{}\n{}\n'.format(PROFILE_BEGIN, '\n'.join(lines), PROFILE_END)


def add_to_path(s, target):
    c = s.c
    if c.windows:
        ok = c.executor.run(powershell(c, windows_path_script(target, True))) == 0
        return ['windows'] if ok else []
    files = []
    for path in profile_files(c):
        exists = c.files.exists(path)
        old = c.files.read_text(path) if exists else ''
        if old is None:
            continue                                  # unreadable: never overwritten
        text = _without_block(old)
        if text and not text.endswith('\n'):
            text += '\n'
        new = text + profile_block(target)
        if new != old:
            try:
                c.files.write_text(path, new)
            except OSError as ex:                     # one protected file does not stop the installation
                s.say('{} could not be changed: {}.'.format(path, reason_of(ex)), 'WARN')
                if not _has_block(old):
                    continue
        files.append(str(path))
    return files


def explain_new_window(s, target):
    """When "ork" can be typed, where it is not obvious (V47)."""
    c = s.c
    if c.windows:
        s.say('Close every open terminal window first: a new tab of an open window may not find "ork" yet.')
    elif shell_name(c) in ('fish', 'csh', 'tcsh', 'nu', 'elvish', 'xonsh', 'pwsh'):
        s.say('Your terminal uses "{}", which has its own settings. If it does not find "ork", use: {}'
              .format(shell_name(c), target / launcher_name(c)))


def remove_from_path(s, target, manifest):
    c = s.c
    if c.windows:
        c.executor.run(powershell(c, windows_path_script(target, False)))
        return
    paths = {str(p) for p in profile_files(c, create=False)}
    paths.update(p for p in (manifest or {}).get('path', []) if isinstance(p, str) and p != 'windows')
    for value in sorted(paths):
        path = Path(value)
        old = c.files.read_text(path)
        if old is not None and _has_block(old):
            try:
                c.files.write_text(path, _without_block(old))
            except OSError as ex:
                s.say('{} could not be changed: {}. Delete the Orkestrator lines from it yourself.'
                      .format(path, reason_of(ex)), 'WARN')
                continue
            s.say('Removed Orkestrator from the command list in ' + value)


# --- git and AI assistants -------------------------------------------------------------------

def git_present(s):
    c = s.c
    if c.platform == 'darwin':
        # /usr/bin/git exists even without the developer tools; it only works once they are installed.
        return bool(c.which('git')) and c.executor.capture(['xcode-select', '-p'])[0] == 0
    if c.which('git'):
        return True
    if c.windows:
        for var in ('ProgramFiles', 'ProgramW6432', 'LOCALAPPDATA'):
            base = c.env.get(var)
            if not base:
                continue
            parts = ('Programs', 'Git', 'cmd') if var == 'LOCALAPPDATA' else ('Git', 'cmd')
            folder = Path(base).joinpath(*parts)
            if (folder / 'git.exe').is_file():
                s.extra_path.append(str(folder))
                return True
    return False


def ensure_git(s):
    c = s.c
    s.step('git (used inside Orkestrator to keep every version of your work)')
    if git_present(s):
        s.say('git is installed.', 'OK')
        return True
    s.say('git is not installed. Orkestrator needs it, but you will never have to use it yourself.', 'WARN')
    if c.windows:
        winget = c.which('winget')
        if winget and not s.opts.no_third_party:
            s.say('It can be installed now with: winget install --id Git.Git -e')
            if s.confirm('Install git now (free software from https://git-scm.com)?'):
                code = c.executor.run([winget] + WINGET_GIT)
                if code == 0 and git_present(s):
                    s.say('git is installed.', 'OK')
                    return True
                s.say('git was not installed (or needs a new window to be found).', 'WARN')
        s.say('Install git from {} and then run the installation again.'.format(GIT_URL))
        return False
    if c.platform == 'darwin':
        if not s.opts.no_third_party:
            s.say('macOS can install it with its developer tools: xcode-select --install')
            if s.confirm('Install the Apple developer tools (with git) now?'):
                c.executor.run(['xcode-select', '--install'])
                s.say('A window from Apple opened. Follow it until the installation is finished.')
                s.wait('Then press Enter here.')
                if git_present(s):
                    s.say('git is installed.', 'OK')
                    return True
        s.say('If git is still missing, run: xcode-select --install, then run the installation again.')
        return False
    command = next((cmd for manager, cmd in LINUX_GIT if c.which(manager)), None)
    if command:
        s.say('Open a terminal and type: ' + command)
    else:
        s.say('Install the "git" package with your system tools, or see ' + GIT_URL)
    s.wait('Press Enter when git is installed (or just press Enter to skip).')
    if git_present(s):
        s.say('git is installed.', 'OK')
        return True
    s.say('git is still missing. Orkestrator will not start projects until it is installed.', 'WARN')
    return False


def agent_installers(c):
    """(program, name, docs, install command or None, command to show, sign-in hint)."""
    if c.windows:
        claude_show = 'irm https://claude.ai/install.ps1 | iex   (in PowerShell)'
        claude_cmd = powershell(c, 'irm https://claude.ai/install.ps1 | iex')
    else:
        claude_show = 'curl -fsSL https://claude.ai/install.sh | bash'
        curl, bash = c.which('curl'), c.which('bash')
        claude_cmd = [bash, '-c', 'curl -fsSL https://claude.ai/install.sh | bash'] if curl and bash else None
    npm = c.which('npm')
    codex_show = 'npm install -g @openai/codex'
    codex_cmd = [npm, 'install', '-g', '@openai/codex'] if npm else None
    return [('claude', 'Claude Code', CLAUDE_DOCS, claude_cmd, claude_show,
             'type claude in a new terminal window and follow the sign-in steps'),
            ('codex', 'Codex CLI', CODEX_DOCS, codex_cmd, codex_show,
             'type codex in a new terminal window and choose to sign in with ChatGPT')]


def agent_folders(c, program):
    """Folders where the official installers put the program, before a new terminal window finds it
    (V31, V4UX-01): ~/.local/bin for Claude Code, the npm folder for Codex CLI."""
    folders = []
    if program == 'claude':
        base = c.env.get('USERPROFILE') if c.windows else None
        folders.append(Path(base or str(c.home)) / '.local' / 'bin')
    npm = c.which('npm')
    if program == 'codex' and npm:
        if c.windows and c.env.get('APPDATA'):
            folders.append(Path(c.env['APPDATA']) / 'npm')
        code, out = c.executor.capture([npm, 'prefix', '-g'])
        prefix = (out or '').strip().splitlines()[-1:] if code == 0 else []
        if prefix and prefix[0].strip():
            root = Path(prefix[0].strip())
            folders.append(root if c.windows else root / 'bin')
    return folders


def find_agent(s, program):
    """Where the program really is after an installation, or None. A folder that this window does not
    search yet is added to the final check (``ork doctor``)."""
    c = s.c
    if c.which(program):
        return c.which(program)
    names = [program + '.exe', program + '.cmd', program] if c.windows else [program]
    for folder in agent_folders(c, program):
        for name in names:
            path = folder / name
            if path.is_file():
                if str(folder) not in s.extra_path:
                    s.extra_path.append(str(folder))
                return str(path)
    return None


def report_agent_install(s, program, name, docs, show, sign_in, code):
    """Say "installed" only if the program can really be found afterwards (V31, V4UX-01): a download
    that fails inside ``curl ... | bash`` still ends with exit code 0."""
    if code == 0 and find_agent(s, program):
        s.say('  {} is installed. To sign in: {}.'.format(name, sign_in), 'OK')
        return True
    if code != 0:
        s.say('  {} was not installed: its installer stopped with an error.'.format(name), 'WARN')
    else:
        s.say('  {} was not installed: its installer finished, but the program "{}" cannot be found '
              'on this computer.'.format(name, program), 'WARN')
    s.say('  Check the internet connection, then try again later in a terminal window with: ' + show)
    s.say('  Help: ' + docs)
    return False


def guide_agents(s):
    c = s.c
    s.step('AI assistants (they write and review the code)')
    agents = agent_installers(c)
    found = [a[0] for a in agents if c.which(a[0])]
    if found:
        s.say('AI assistants found: ' + ', '.join(found), 'OK')
        s.say('If you have not signed in yet, open a new terminal window, type {} and follow the steps.'
              .format(found[0]))
        return
    s.say('No AI assistant was found. Orkestrator needs at least one: Claude Code or Codex CLI.', 'WARN')
    s.say('They need a paid subscription or account with their company.')
    for program, name, docs, command, show, sign_in in agents:
        s.say('')
        s.say('{}: {}'.format(name, docs))
        s.say('  Install command: ' + show)
        if command is None:
            if program == 'codex':
                s.say('  It needs Node.js first: https://nodejs.org')
            continue
        if s.opts.no_third_party:
            continue
        if s.confirm('  Install {} now?'.format(name)):
            report_agent_install(s, program, name, docs, show, sign_in, c.executor.run(command))
    s.say('')
    s.say('Signing in is never automatic: after installing, {}.'.format(agents[0][5]))


# --- final checks ----------------------------------------------------------------------------

def orch_command(c, *args):
    return [c.python, '-m', 'orchestrator', 'ork'] + list(args)


def orch_env(s, target):
    env = dict(s.c.env)
    sep = ';' if s.c.windows else ':'
    old = env.get('PYTHONPATH')
    env['PYTHONPATH'] = str(target) + (sep + old if old else '')
    if s.extra_path:
        env['PATH'] = sep.join(s.extra_path + [env.get('PATH', '')])
    return env


# --- install ---------------------------------------------------------------------------------

def _engine_version(folder):
    text = ''
    try:
        text = (folder / 'orchestrator' / '__init__.py').read_text(encoding='utf-8')
    except (OSError, ValueError):
        pass
    m = re.search(r"__version__\s*=\s*['\"]([^'\"]+)['\"]", text)
    return m.group(1) if m else 'unknown'


def choose_target(s):
    if s.opts.target:
        return _resolve(s.opts.target)
    default = installed_target(s.c) or default_target(s.c)
    return _resolve(s.text('Install Orkestrator in this folder (press Enter to accept):', default))


def install(s):
    c = s.c
    version = _engine_version(c.source)
    s.say('Orkestrator {} installation'.format(version))
    target = choose_target(s)
    check_store_python(c, target)
    check_target(c, target_kind(c, target), target)     # a first look, before creating anything
    # V25 (V4RC13-X02): the state is read, checked and changed under the installation lock, from the first
    # creation of the folder to the last write of the manifest; only the later steps that start other
    # programs (git, AI assistants, ork doctor, first project) run after it.
    lock = InstallLock(target, create=True)
    try:
        with lock:
            kind = target_kind(c, target)
            check_target(c, kind, target)
            previous = read_manifest(target) or {}
            names = managed_names(kind, previous)
            with ProjectsHeld(c, target, 'installation', check=kind != 'new'), UpdatesHeld(target, 'installation'):
                check_overlap(target, names, project_places(c, target), 'installation')
                if kind == 'update':
                    confirm_replacing(s, target, names, previous)
                manifest = install_files(s, target, kind, previous, version)
                set_up_updates(s, target)
                finish_install(s, target, manifest, previous)
    except BaseException:
        if lock.created:                                # nothing was installed: no empty folder left
            try:
                target.rmdir()
            except OSError:
                pass
        raise
    return after_install(s, target, manifest)


def unmanaged_engine(target):
    """The Orkestrator in a folder without the record of this installation (V49), for a message: version 3
    and older were only copied or cloned. None if there is none."""
    version = _engine_version(target)
    if version == 'unknown':
        return None
    major = re.match(r'\d+', version)
    if major and int(major.group()) < 4:
        return 'an older Orkestrator (version {})'.format(version)
    return 'an Orkestrator (version {}) that was not installed with this program'.format(version)


def free_folder(c, target):
    """A folder for --target that this installation accepts."""
    first = _resolve(default_target(c))
    places = [first] + [target.with_name('{}-{}'.format(target.name, n)) for n in range(4, 100)]
    source = c.source.resolve()
    return next((p for p in places if target_kind(c, p) in ('new', 'update') and not _inside(p, source)
                 and not _inside(p, target)), None)


def check_target(c, kind, target):
    if kind == 'foreign':
        engine = unmanaged_engine(target)
        if engine:
            free = free_folder(c, target)
            raise Refused('The folder {} contains {}. It cannot be updated in place. Install in another folder{}. '
                          'The old folder and its projects stay as they are. Nothing was changed.'.format(
                              target, engine, ', for example with: --target "{}"'.format(free) if free else ''))
        raise Refused('The folder {} already has other files. Choose a new or empty folder with --target, '
                      'or the folder of an existing Orkestrator installation.'.format(target))
    if kind != 'same' and _inside(target, c.source.resolve()):
        raise Refused('Choose a folder outside the downloaded files ({}).'.format(c.source))


def managed_names(kind, previous):
    """What the installation replaces (update) or adds (new folder, downloaded folder)."""
    if kind == 'same':
        return set(ROOT_LAUNCHERS) | {PYTHON_FILE}
    return set(ENGINE_ITEMS) | set(ROOT_LAUNCHERS) | set(_names(previous.get('items')))


def confirm_replacing(s, target, names, previous):
    """Before an update: say which files were not made by the installation or were changed since; replacing
    changed files needs a yes. Nothing is deleted either way: they are moved to kept-files."""
    inventory = read_inventory(previous)
    changed, added = foreign_files(target, names, inventory or {})
    describe_foreign(s, changed, added, inventory is None, target / KEPT)
    if changed and inventory is not None:
        if not s.confirm('Update Orkestrator and move your changed copies to {}?'.format(target / KEPT)):
            raise Refused('Nothing was changed.')


def install_files(s, target, kind, previous, version):
    c = s.c
    s.step('Engine files')
    if kind == 'same':
        files = read_inventory(previous) or {}
        kept = Kept(c, target)
        items = sorted((set(_names(previous.get('items'))) - set(ROOT_LAUNCHERS))
                       | set(refresh_root_launchers(c, target, files, kept))
                       | {n for n in ENGINE_ITEMS if (target / n).exists()})
        s.say('Using the files already in {}.'.format(target), 'OK')
    else:
        items, files, kept = copy_engine(c, target, previous if kind == 'update' else {})
        if kind == 'update':
            s.say('Updated Orkestrator {} to {} in {}. Your projects and settings were kept.'.format(
                previous.get('version', '(unknown)'), version, target), 'OK')
        else:
            s.say('Copied Orkestrator to {}.'.format(target), 'OK')
    kept.report(s)
    warn_shared_folder(s, target)
    # "In place": the downloaded folder became the engine folder. An installed copy that runs its
    # own install.py again keeps what it was.
    in_place = kind == 'same' and (previous.get('in_place') is True if previous else True)
    manifest = {'version': version, 'platform': c.platform, 'items': items, 'in_place': in_place,
                'files': files, 'shortcuts': previous.get('shortcuts', []),
                'shortcut_files': shortcut_hashes(previous), 'path': previous.get('path', []),
                'shortcuts_wanted': previous.get('shortcuts_wanted'),
                'installed': int(c.now())}
    write_manifest(target, manifest)

    settings = _load_settings(c)
    settings['engine_dir'] = str(target)
    _save_settings(c, settings)
    return manifest


def wants_shortcuts(s, previous):
    """Icons are added only after a yes, asked once: an update follows the earlier answer (an older
    manifest without the answer: icons it recorded count as a yes)."""
    wanted = previous.get('shortcuts_wanted')
    if type(wanted) is bool:
        return wanted
    if previous.get('shortcuts'):
        return True
    return s.confirm('Add an Orkestrator icon to your desktop{}?'.format(
        '' if s.c.platform == 'darwin' else ' and menu'), default_yes=True)


def finish_install(s, target, manifest, previous):
    """Icons, command list and manifest: under the installation lock (V25)."""
    c = s.c
    s.step('Icons')
    if s.opts.no_shortcuts:
        s.say('Skipped (--no-shortcuts).')
        replace_old_shortcuts(s, target, previous, [])        # nothing is removed: only says which ones stay
    elif wants_shortcuts(s, previous):
        manifest['shortcuts_wanted'] = True
        manifest['shortcuts'], manifest['shortcut_files'] = create_shortcuts(s, target, previous)
    else:
        manifest['shortcuts_wanted'] = False
        s.say('No icons were added. You can always use: ' + str(target / launcher_name(c)))
        replace_old_shortcuts(s, target, previous, [])
    write_manifest(target, manifest)

    s.step('Typing "ork" or "orkestrator" in any terminal window')
    if manifest['path'] and not s.opts.no_path:
        done = add_to_path(s, target)
        if done:
            manifest['path'] = done
            s.say('Orkestrator is already in your command list (PATH).', 'OK')
        else:                                         # the earlier record stays: a removal still needs it
            s.say('The command list (PATH) could not be checked or changed. If "ork" is not found, use: '
                  + str(target / launcher_name(c)), 'WARN')
    elif s.opts.no_path:
        s.say('Skipped (--no-path). You can always use: ' + str(target / launcher_name(c)))
    elif s.confirm('Add {} to your command list (PATH), so you can type "ork" in any new terminal window?'
                   .format(target)):
        manifest['path'] = add_to_path(s, target)
        if manifest['path']:
            s.say('Done. Open a new terminal window to use "ork".', 'OK')
            explain_new_window(s, target)
        else:
            s.say('The command list could not be changed. You can always use: '
                  + str(target / launcher_name(c)), 'WARN')
    else:
        s.say('Not changed. You can always use: ' + str(target / launcher_name(c)))
    write_manifest(target, manifest)


def after_install(s, target, manifest):
    """The steps that start other programs, after the installation lock is given back: ``ork doctor`` and
    the first project are engine starts of this installation."""
    c = s.c
    allow_double_click(s, target)
    ensure_git(s)
    guide_agents(s)

    s.step('Checking this computer (ork doctor)')
    c.executor.run(orch_command(c, 'doctor'), env=orch_env(s, target), cwd=str(target))
    warn_long_paths(s, target)

    s.say('')
    s.say('Orkestrator is installed in {}.'.format(target), 'OK')
    ork = 'ork' if manifest['path'] else '"{}"'.format(target / launcher_name(c))
    if has_project(c, target):
        s.say('Your projects are still there. To go on, type: {}'.format(ork))
    elif not s.opts.yes and s.confirm('Create your first project now?'):
        c.executor.run(orch_command(c, 'new-project'), env=orch_env(s, target), cwd=str(target))
    else:
        s.say('When you are ready, create your first project with: {} new-project'.format(ork))
    return 0


# --- macOS download mark and Windows long paths (V31) -----------------------------------------

QUARANTINE = 'com.apple.quarantine'
MAC_OPEN_STEPS = ('If macOS still says that a file "cannot be opened": right-click it (or Control-click), '
                  'choose Open, then Open again. On macOS 15 or newer: open System Settings, '
                  'Privacy & Security, and click "Open Anyway".')
LONG_PATHS_KEY = 'HKLM\\SYSTEM\\CurrentControlSet\\Control\\FileSystem'
WINDOWS_PATH_LIMIT = 260


def quarantined(c, path):
    """True only if macOS really reports the download mark on this file (``xattr -p`` prints it)."""
    code, out = c.executor.capture([c.which('xattr') or '/usr/bin/xattr', '-p', QUARANTINE, str(path)])
    return code == 0 and bool((out or '').strip())


def allow_double_click(s, target):
    """macOS (V4UX-03): files that came from a downloaded zip carry a mark that blocks a double-click
    ("from an unidentified developer"). The mark is removed from the Orkestrator folder only after a yes,
    then checked again; otherwise the person gets the steps to open the file anyway."""
    c = s.c
    if c.platform != 'darwin':
        return None
    files = [target / 'launchers' / 'Orkestrator.command', target / 'ork']
    marked = [f for f in files if f.exists() and quarantined(c, f)]
    if not marked:
        return None
    s.step('Opening Orkestrator with a double-click (macOS)')
    s.say('macOS marked the Orkestrator files as "downloaded from the internet". Because of this mark, '
          'a double-click on them can be blocked.', 'WARN')
    if s.confirm('Remove this mark from the Orkestrator files in {}?'.format(target)):
        items = [str(target / n) for n in ENGINE_ITEMS + ROOT_LAUNCHERS if (target / n).exists()]
        c.executor.run([c.which('xattr') or '/usr/bin/xattr', '-dr', QUARANTINE] + items)
        if not any(quarantined(c, f) for f in marked):
            s.say('Done. Orkestrator opens with a double-click.', 'OK')
            return True
        s.say('The mark could not be removed.', 'WARN')
    s.say(MAC_OPEN_STEPS)
    return False


def long_paths_enabled(c):
    """True/False from the Windows registry, None if it cannot be read."""
    code, out = c.executor.capture(['reg', 'query', LONG_PATHS_KEY, '/v', 'LongPathsEnabled'])
    m = re.search(r'LongPathsEnabled\s+REG_DWORD\s+0x([0-9a-fA-F]+)', out or '') if code == 0 else None
    if m:
        return int(m.group(1), 16) != 0
    return False if code == 1 and not (out or '').strip() else None


def warn_long_paths(s, target):
    """Windows (V4UX-24): without long path support, a file name longer than 260 characters fails."""
    c = s.c
    if not c.windows or long_paths_enabled(c) is not False:
        return
    s.say('Windows on this computer allows only file paths up to {} characters. Projects with many '
          'folders inside folders may fail.'.format(WINDOWS_PATH_LIMIT), 'WARN')
    profile = c.env.get('USERPROFILE')
    short = str(Path(profile) / 'Orkestrator') if _full_folder(profile) else ''
    if short and len(str(target)) > len(short):
        s.say('A shorter folder for Orkestrator, such as {}, helps.'.format(short))
    s.say('To remove the limit, ask the administrator of this computer to turn on '
          '"Enable Win32 long paths" (Windows setting LongPathsEnabled).')


def launcher_name(c):
    return 'ork.cmd' if c.windows else 'ork'


def write_manifest(target, data):
    path = target / MANIFEST
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True) + '\n', encoding='utf-8')
    os.replace(str(tmp), str(path))


# --- uninstall -------------------------------------------------------------------------------

def not_installed(target):
    engine = unmanaged_engine(target)
    if engine:
        return Refused('No Orkestrator installation was found in {}: the folder contains {}, which this program '
                       'cannot remove. Nothing was changed.'.format(target, engine))
    return Refused('No Orkestrator installation was found in {}. Give its folder with --target FOLDER.'
                   .format(target))


def uninstall(s):
    c = s.c
    if s.opts.target:
        target = _resolve(s.opts.target)
    else:
        saved = _load_settings(c).get('engine_dir')
        known = isinstance(saved, str) and bool(saved.strip())
        target = _resolve(saved if known else default_target(c))
        if not known and read_manifest(target) is None:
            legacy = _resolve(earlier_target(c))                # an earlier default folder, settings lost
            target = legacy if read_manifest(legacy) is not None else target
    if read_manifest(target) is None:                   # a first look, the real one is under the lock
        raise not_installed(target)
    with InstallLock(target, 'removal'):
        # V25 (V4RC13-X02): read, checked and changed under the lock, up to the manifest and the settings.
        manifest = read_manifest(target)
        if manifest is None:
            raise not_installed(target)
        result = remove_installation(s, target, manifest)
    if result is None:
        return 1
    kept, projects, in_place = result
    try:
        target.rmdir()                           # only if nothing else is left
    except OSError:
        pass

    s.say('Orkestrator was removed.', 'OK')
    if kept is not None:
        kept.report(s)
    if in_place:
        s.say('The downloaded files are still in {}. Delete that folder yourself when you no longer need it.'
              .format(target))
    if projects:
        s.say('Your projects were kept in:')
        for folder in projects:
            s.say('  ' + str(folder))
    if (target / 'instances').is_dir():
        s.say('Project settings and history are still in {}. Delete that folder yourself if you no longer '
              'need it.'.format(target / 'instances'))
    s.say('Your project folders with your programs were not touched.')
    return 0


def remove_installation(s, target, manifest):
    """The removal itself, under the installation lock. None if the person said no."""
    c = s.c
    projects = project_folders(c, target)
    in_place = manifest.get('in_place') is True
    # Installed in the downloaded folder itself: only what the installation added goes away.
    names = set(ROOT_LAUNCHERS) | {PYTHON_FILE}
    if not in_place:
        names |= set(_names(manifest.get('items'))) | set(ENGINE_ITEMS)
    inventory = read_inventory(manifest)
    names |= {name for name in OLD_LAUNCHERS if '/' not in name and name in (inventory or {})}
    kept = None
    with ProjectsHeld(c, target, 'removal'), UpdatesHeld(target, 'removal') as updating:
        check_overlap(target, names, project_places(c, target), 'removal')
        s.say('This removes Orkestrator from {}, its icons and its entry in your command list (PATH).'
              .format(target))
        s.say('Your projects are kept.')
        changed, added = foreign_files(target, names, inventory or {})
        describe_foreign(s, changed, added, inventory is None, target / KEPT)
        if not s.confirm('Remove Orkestrator now?'):
            s.say('Nothing was removed.')
            return None
        remove_shortcuts(s, target, manifest)
        if manifest.get('path'):
            remove_from_path(s, target, manifest)
        try:
            kept = retire(c, target, names, inventory or {})
        except OSError as ex:
            s.say('Could not remove every file of Orkestrator: {}'.format(ex), 'WARN')
        updating.release()                              # Windows cannot delete a lock file that is held
        try:
            remove_updates(target)
        except OSError as ex:
            s.say('Could not remove every downloaded version of Orkestrator: {}'.format(ex), 'WARN')
        try:
            (target / MANIFEST).unlink()
        except OSError:
            pass
        settings = _load_settings(c)
        if settings.pop('engine_dir', None) is not None:
            _save_settings(c, settings)
    return kept, projects, in_place


# --- entry point -----------------------------------------------------------------------------

def parser():
    p = argparse.ArgumentParser(prog='install.py', description='Install, update or remove Orkestrator.')
    p.add_argument('--target', help='engine folder (default: a folder in your user profile)')
    p.add_argument('--yes', action='store_true', help='answer yes to every question (for scripts)')
    p.add_argument('--uninstall', action='store_true', help='remove Orkestrator; projects are kept')
    p.add_argument('--no-path', action='store_true', help='do not change the command list (PATH)')
    p.add_argument('--no-shortcuts', action='store_true', help='do not add icons')
    p.add_argument('--no-third-party', action='store_true',
                   help='never install other software (git, AI assistants); only explain how')
    return p


def python_too_old(c):
    if c.version_info[:2] >= MIN_PYTHON:
        return None
    text = ('Orkestrator needs Python {}.{} or newer. This computer has Python {}.\n'
            'Download a newer Python from {} and run the installation again.'
            .format(MIN_PYTHON[0], MIN_PYTHON[1], '.'.join(str(n) for n in c.version_info[:3]), PYTHON_URL))
    if c.windows:
        text += '\nOn Windows you can also type: winget install Python.Python.3.12'
    return text


def tolerant_output(streams):
    """A character that the window or the file cannot show becomes "?" instead of an error (V47). Needed on
    Windows, where output sent to a file or to another program uses an old character set."""
    for stream in streams:
        if hasattr(stream, 'reconfigure'):
            try:
                stream.reconfigure(errors='replace')
            except (OSError, ValueError):
                pass


def main(argv=None, computer=None):
    if computer is None:
        tolerant_output((sys.stdout, sys.stderr))
    c = computer or Computer()
    opts = parser().parse_args(argv)
    problem = python_too_old(c)
    if problem:
        c.out.write('ERROR  ' + problem + '\n')
        c.out.flush()
        return 1
    if str(SOURCE) not in sys.path:
        sys.path.insert(0, str(SOURCE))         # the engine code that comes with this file
    s = Session(c, opts)
    try:
        return uninstall(s) if opts.uninstall else install(s)
    except Refused as ex:
        s.say(str(ex), 'ERROR')
        return ex.code
    except KeyboardInterrupt:
        s.say('')
        s.say('Stopped. Run the installation again to finish it.', 'WARN')
        return 130
    except OSError as ex:
        s.say('The installation could not finish: {}'.format(ex), 'ERROR')
        s.say('Check that the folder can be written, then run the installation again.')
        return 1


if __name__ == '__main__':
    sys.exit(main())
