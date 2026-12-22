#!/usr/bin/env python3
"""Install, update or remove Orchestrator. Only Python 3.10 or newer is needed.

  python3 install.py                     install, or update an existing installation
  python3 install.py --target FOLDER     choose the folder without being asked
  python3 install.py --yes               accept every question (for scripts and tests)
  python3 install.py --uninstall         remove Orchestrator (projects are kept)

Windows users double-click ``install.cmd``, macOS users double-click ``install.command``.

Every action on the computer (winget, xcode-select, PowerShell for shortcuts and the
user PATH, the final ``ork doctor``) goes through ``Executor``, so tests can check
the commands that *would* run. Files are written only in the chosen folder and in
the user folders taken from ``Computer`` (tests use temporary folders).

This file must stay readable by old Python versions, so that they can explain that
a newer Python is needed: no syntax newer than Python 3.7 here.
"""
import argparse
import json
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
# What the installation copies into the engine folder. Anything else there is left alone.
ENGINE_ITEMS = ('orchestrator', 'supervisor_runtime', 'schemas', 'launchers', 'examples', 'docs',
                'README.md', 'CHANGELOG.md', 'LICENSE', 'install.py', 'install.cmd', 'install.command')
# Copies of launchers/ in the engine folder. A POSIX launcher named "orchestrator" cannot be copied
# there: the engine package folder has that name. orchestrator.cmd can (see docs/V4-V16.md).
ROOT_LAUNCHERS = ('ork', 'ork.cmd', 'orchestrator.cmd')
EXECUTABLES = ('ork', 'launchers/ork', 'launchers/orchestrator', 'launchers/Orchestrator.command',
               'install.command')
PROTECTED = ('instances',)                       # never replaced nor removed
IGNORE = shutil.ignore_patterns('__pycache__', '*.pyc', '.git', '.DS_Store')
SHORTCUT_NAMES = ('Orchestrator.command', 'orchestrator.desktop')
PROFILE_BEGIN = '# >>> Orchestrator >>>'
PROFILE_END = '# <<< Orchestrator <<<'
EXIT_BUSY = 3
WINGET_GIT = ['install', '--id', 'Git.Git', '-e']
LINUX_GIT = (('apt-get', 'sudo apt-get install git'), ('dnf', 'sudo dnf install git'),
             ('yum', 'sudo yum install git'), ('zypper', 'sudo zypper install git'),
             ('pacman', 'sudo pacman -S git'), ('apk', 'sudo apk add git'))
CLAUDE_DOCS = 'https://docs.claude.com/en/docs/claude-code/setup'
CODEX_DOCS = 'https://github.com/openai/codex'


class Executor:
    """Runs programs on the computer. Tests replace it with a recorder."""

    def run(self, argv, env=None, cwd=None):
        """Run a program in this window and wait for it. Returns the exit code."""
        try:
            return subprocess.run(list(argv), env=env, cwd=cwd).returncode
        except OSError:
            return 127

    def capture(self, argv):
        """Run a short check without input. Returns (exit code, output)."""
        try:
            done = subprocess.run(list(argv), capture_output=True, text=True, stdin=subprocess.DEVNULL,
                                  timeout=60)
            return done.returncode, done.stdout
        except (OSError, subprocess.SubprocessError):
            return 127, ''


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

    def confirm(self, question):
        """Yes/no question. --yes answers yes; no answer (end of input) means no."""
        if self.opts.yes:
            self.say(question + ' [Y/n] yes (--yes)')
            return True
        while True:
            answer = self._input(question + ' [Y/n] ')
            if answer is None:
                self.say('')
                return False
            answer = answer.strip().lower()
            if answer in ('', 'y', 'yes'):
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

def default_target(c):
    if c.windows:
        return (c.env.get('SystemDrive') or 'C:') + '\\Orchestrator'
    return str(c.home / 'Orchestrator')


def _settings_file(c):
    from orchestrator.ui import home
    return home.settings_path(c.platform, c.env, c.home)


def _load_settings(c):
    from orchestrator.ui import home
    return home.load_settings(_settings_file(c))


def _save_settings(c, data):
    from orchestrator.ui import home
    home.save_settings(_settings_file(c), data)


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
    """Only plain names from a manifest: never a path, never a protected folder."""
    names = []
    for value in values if isinstance(values, list) else []:
        if (isinstance(value, str) and value and value not in ('.', '..') + PROTECTED
                and '/' not in value and '\\' not in value and value != MANIFEST):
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
    return 'new' if not any(target.iterdir()) else 'foreign'


def project_folders(c, target):
    found = []
    instances = target / 'instances'
    if instances.is_dir():
        found.extend(p for p in sorted(instances.iterdir()) if p.is_dir())
    from orchestrator.ui import home
    default = home.default_instance(_settings_file(c))
    if default is not None and default.is_dir():
        found.append(default.resolve())
    unique = []
    for folder in found:
        if folder not in unique:
            unique.append(folder)
    return unique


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
            raise Refused('Orchestrator is running for: {}. Stop it first with: ork stop '
                          '(then run the {} again).'.format(', '.join(str(p) for p in busy), self.action),
                          EXIT_BUSY)
        return self

    def release(self):
        while self.locks:
            self.locks.pop().release()

    def __exit__(self, *exc):
        self.release()
        return False


# --- copying the engine ----------------------------------------------------------------------

def _remove(path):
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    elif path.exists() or path.is_symlink():
        path.unlink()


def _make_executable(path):
    try:
        mode = path.stat().st_mode
        path.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    except OSError:
        pass


def copy_engine(c, target, previous):
    """Copy the engine into ``target``: first into a temporary folder beside it, then swap
    item by item. If the swap fails, the previous files are put back."""
    source = c.source
    target.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix='.orchestrator-new-', dir=str(target)))
    backup = Path(tempfile.mkdtemp(prefix='.orchestrator-old-', dir=str(target)))
    keep_backup = False
    try:
        items = []
        for name in ENGINE_ITEMS:
            src = source / name
            if src.is_dir():
                shutil.copytree(str(src), str(stage / name), ignore=IGNORE)
            elif src.is_file():
                shutil.copy2(str(src), str(stage / name))
            else:
                continue
            items.append(name)
        for name in ROOT_LAUNCHERS:
            src = source / 'launchers' / name
            if src.is_file():
                shutil.copy2(str(src), str(stage / name))
                items.append(name)
        if not c.windows:
            for name in EXECUTABLES:
                if (stage / name).is_file():
                    _make_executable(stage / name)
        moved, placed = [], []
        try:
            for name in sorted(set(items) | set(previous)):
                old = target / name
                if old.exists() or old.is_symlink():
                    os.replace(str(old), str(backup / name))
                    moved.append(name)
            for name in items:
                os.replace(str(stage / name), str(target / name))
                placed.append(name)
        except OSError as ex:
            if not restore_previous(target, backup, placed, moved):
                keep_backup = True
                raise OSError('{} (the previous files are kept in {})'.format(ex, backup))
            raise
        return items
    finally:
        shutil.rmtree(str(stage), ignore_errors=True)
        if not keep_backup:
            shutil.rmtree(str(backup), ignore_errors=True)


def restore_previous(target, backup, placed, moved):
    """Put the previous files back after a failed swap. Tries every item even if one fails;
    returns False if something could not be put back (the backup folder must then be kept)."""
    complete = True
    for name in placed:
        try:
            _remove(target / name)
        except OSError:
            complete = False
    for name in moved:
        try:
            os.replace(str(backup / name), str(target / name))
        except OSError:
            complete = False
    return complete


def refresh_root_launchers(c, target):
    """Used when the downloaded folder itself is the engine folder."""
    items = []
    for name in ROOT_LAUNCHERS:
        src = target / 'launchers' / name
        if src.is_file():
            shutil.copy2(str(src), str(target / name))
            if not c.windows:
                _make_executable(target / name)
            items.append(name)
    return items


# --- shortcuts -------------------------------------------------------------------------------

def _ps_quote(text):
    return "'" + str(text).replace("'", "''") + "'"


def powershell(c, script):
    exe = c.which('powershell') or c.which('pwsh') or 'powershell.exe'
    return [exe, '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-Command', script]


WINDOWS_SHORTCUT_DIRS = "@([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'))"


def windows_shortcut_script(target):
    ork = str(target) + '\\ork.cmd'
    return ('$ws = New-Object -ComObject WScript.Shell; '
            'foreach ($dir in ' + WINDOWS_SHORTCUT_DIRS + ') { '
            "$s = $ws.CreateShortcut((Join-Path $dir 'Orchestrator.lnk')); "
            '$s.TargetPath = $env:ComSpec; '
            '$s.Arguments = ' + _ps_quote('/s /k ""' + ork + '""') + '; '
            '$s.WorkingDirectory = ' + _ps_quote(target) + '; '
            "$s.Description = 'Orchestrator'; $s.Save() }")


def windows_unshortcut_script():
    return ('foreach ($dir in ' + WINDOWS_SHORTCUT_DIRS + ') { '
            "Remove-Item -LiteralPath (Join-Path $dir 'Orchestrator.lnk') -ErrorAction SilentlyContinue }")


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
        return [c.home / 'Desktop' / 'Orchestrator.command']
    return [linux_menu_dir(c) / 'orchestrator.desktop', linux_desktop_dir(c) / 'orchestrator.desktop']


def create_shortcuts(s, target):
    c = s.c
    window = target / 'launchers' / 'Orchestrator.command'
    if c.windows:
        code = c.executor.run(powershell(c, windows_shortcut_script(target)))
        if code == 0:
            s.say('Added an Orchestrator icon to the Desktop and to the Start menu.', 'OK')
            return ['windows']
        s.say('The Desktop icon could not be created. You can still type: ork', 'WARN')
        return []
    made = []
    if c.platform == 'darwin':
        path = c.home / 'Desktop' / 'Orchestrator.command'
        content = '#!/bin/sh\n# Opens Orchestrator (created by the installation).\nexec {} "$@"\n'.format(
            _sh_quote(window))
        places = [(path, content)]
    else:
        content = ('[Desktop Entry]\nType=Application\nVersion=1.0\nName=Orchestrator\n'
                   'Comment=Open Orchestrator\nExec={}\nPath={}\nIcon=utilities-terminal\n'
                   'Terminal=true\nCategories=Development;\n').format(_desktop_quote(window), target)
        menu, desktop = posix_shortcut_paths(c)
        places = [(menu, content), (desktop, content)]
    for path, text in places:
        if path.name == 'orchestrator.desktop' and path.parent.name == 'applications':
            path.parent.mkdir(parents=True, exist_ok=True)
        elif not path.parent.is_dir():
            continue                                  # no Desktop folder: nothing to add there
        path.write_text(text, encoding='utf-8')
        _make_executable(path)
        made.append(str(path))
    if made:
        s.say('Added an Orchestrator icon: ' + ', '.join(made), 'OK')
        if c.platform == 'linux' and any(p.endswith('orchestrator.desktop') and 'applications' not in p for p in made):
            s.say('If the Desktop icon does not open, right-click it and choose "Allow Launching".')
    return made


def remove_shortcuts(s, manifest):
    c = s.c
    if c.windows:
        c.executor.run(powershell(c, windows_unshortcut_script()))
        return
    paths = {str(p) for p in posix_shortcut_paths(c)}
    paths.update(p for p in (manifest or {}).get('shortcuts', []) if isinstance(p, str))
    for value in sorted(paths):
        path = Path(value)
        if path.name in SHORTCUT_NAMES and path.is_file():
            path.unlink()
            s.say('Removed the icon ' + value)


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
        names = ['.profile', '.bashrc', '.zshrc']
        always = '.profile'
    return [c.home / n for n in names if (create and n == always) or (c.home / n).is_file()]


def _without_block(text):
    pattern = re.compile(r'\n?' + re.escape(PROFILE_BEGIN) + r'.*?' + re.escape(PROFILE_END) + r'\n?', re.S)
    return pattern.sub('\n', text).lstrip('\n') if PROFILE_BEGIN in text else text


def profile_block(target):
    """PATH lines for a POSIX shell profile: the engine folder ("ork") and, after it, <engine>/launchers
    ("orchestrator": that name cannot sit in the engine folder, next to the orchestrator/ package)."""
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
        try:
            old = path.read_text(encoding='utf-8') if path.is_file() else ''
        except (OSError, UnicodeDecodeError):
            continue
        text = _without_block(old)
        if text and not text.endswith('\n'):
            text += '\n'
        path.write_text(text + profile_block(target), encoding='utf-8')
        files.append(str(path))
    return files


def remove_from_path(s, target, manifest):
    c = s.c
    if c.windows:
        c.executor.run(powershell(c, windows_path_script(target, False)))
        return
    paths = {str(p) for p in profile_files(c, create=False)}
    paths.update(p for p in (manifest or {}).get('path', []) if isinstance(p, str) and p != 'windows')
    for value in sorted(paths):
        path = Path(value)
        try:
            old = path.read_text(encoding='utf-8')
        except (OSError, UnicodeDecodeError):
            continue
        if PROFILE_BEGIN in old:
            path.write_text(_without_block(old), encoding='utf-8')
            s.say('Removed Orchestrator from the command list in ' + value)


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
    s.step('git (used inside Orchestrator to keep every version of your work)')
    if git_present(s):
        s.say('git is installed.', 'OK')
        return True
    s.say('git is not installed. Orchestrator needs it, but you will never have to use it yourself.', 'WARN')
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
    s.say('git is still missing. Orchestrator will not start projects until it is installed.', 'WARN')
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
    s.say('No AI assistant was found. Orchestrator needs at least one: Claude Code or Codex CLI.', 'WARN')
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
            if c.executor.run(command) == 0:
                s.say('  {} is installed. To sign in: {}.'.format(name, sign_in), 'OK')
            else:
                s.say('  {} was not installed. See {}'.format(name, docs), 'WARN')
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

def _engine_version(c):
    text = ''
    try:
        text = (c.source / 'orchestrator' / '__init__.py').read_text(encoding='utf-8')
    except OSError:
        pass
    m = re.search(r"__version__\s*=\s*['\"]([^'\"]+)['\"]", text)
    return m.group(1) if m else 'unknown'


def choose_target(s):
    if s.opts.target:
        return _resolve(s.opts.target)
    return _resolve(s.text('Install Orchestrator in this folder (press Enter to accept):', default_target(s.c)))


def install(s):
    c = s.c
    version = _engine_version(c)
    s.say('Orchestrator {} installation'.format(version))
    target = choose_target(s)
    kind = target_kind(c, target)
    if kind == 'foreign':
        raise Refused('The folder {} already has other files. Choose a new or empty folder with --target, '
                      'or the folder of an existing Orchestrator installation.'.format(target))
    if kind != 'same' and _inside(target, c.source.resolve()):
        raise Refused('Choose a folder outside the downloaded files ({}).'.format(c.source))
    previous = read_manifest(target) or {}
    with ProjectsHeld(c, target, 'installation', check=kind != 'new'):
        manifest = install_files(s, target, kind, previous, version)
    return finish_install(s, target, manifest)


def install_files(s, target, kind, previous, version):
    c = s.c
    s.step('Engine files')
    if kind == 'same':
        items = sorted(set(_names(previous.get('items'))) | set(refresh_root_launchers(c, target))
                       | {n for n in ENGINE_ITEMS if (target / n).exists()})
        s.say('Using the files already in {}.'.format(target), 'OK')
    else:
        old_items = _names(previous.get('items')) if kind == 'update' else []
        items = copy_engine(c, target, old_items)
        if kind == 'update':
            s.say('Updated Orchestrator {} to {} in {}. Your projects and settings were kept.'.format(
                previous.get('version', '(unknown)'), version, target), 'OK')
        else:
            s.say('Copied Orchestrator to {}.'.format(target), 'OK')
    # "In place": the downloaded folder became the engine folder. An installed copy that runs its
    # own install.py again keeps what it was.
    in_place = kind == 'same' and (previous.get('in_place') is True if previous else True)
    manifest = {'version': version, 'platform': c.platform, 'items': items, 'in_place': in_place,
                'shortcuts': previous.get('shortcuts', []), 'path': previous.get('path', []),
                'installed': int(c.now())}
    write_manifest(target, manifest)

    settings = _load_settings(c)
    settings['engine_dir'] = str(target)
    _save_settings(c, settings)
    return manifest


def finish_install(s, target, manifest):
    c = s.c
    s.step('Icons')
    if s.opts.no_shortcuts:
        s.say('Skipped (--no-shortcuts).')
    else:
        manifest['shortcuts'] = create_shortcuts(s, target)
    write_manifest(target, manifest)

    s.step('Typing "ork" or "orchestrator" in any terminal window')
    if manifest['path'] and not s.opts.no_path:
        manifest['path'] = add_to_path(s, target)
        s.say('Orchestrator is already in your command list (PATH).', 'OK')
    elif s.opts.no_path:
        s.say('Skipped (--no-path). You can always use: ' + str(target / launcher_name(c)))
    elif s.confirm('Add {} to your command list (PATH), so you can type "ork" in any new terminal window?'
                   .format(target)):
        manifest['path'] = add_to_path(s, target)
        if manifest['path']:
            s.say('Done. Open a new terminal window to use "ork".', 'OK')
        else:
            s.say('The command list could not be changed. You can always use: '
                  + str(target / launcher_name(c)), 'WARN')
    else:
        s.say('Not changed. You can always use: ' + str(target / launcher_name(c)))
    write_manifest(target, manifest)

    ensure_git(s)
    guide_agents(s)

    s.step('Checking this computer (ork doctor)')
    c.executor.run(orch_command(c, 'doctor'), env=orch_env(s, target), cwd=str(target))

    s.say('')
    s.say('Orchestrator is installed in {}.'.format(target), 'OK')
    ork = 'ork' if manifest['path'] else '"{}"'.format(target / launcher_name(c))
    if not s.opts.yes and s.confirm('Create your first project now?'):
        c.executor.run(orch_command(c, 'new-project'), env=orch_env(s, target), cwd=str(target))
    else:
        s.say('When you are ready, create your first project with: {} new-project'.format(ork))
    return 0


def launcher_name(c):
    return 'ork.cmd' if c.windows else 'ork'


def write_manifest(target, data):
    path = target / MANIFEST
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True) + '\n', encoding='utf-8')
    os.replace(str(tmp), str(path))


# --- uninstall -------------------------------------------------------------------------------

def uninstall(s):
    c = s.c
    if s.opts.target:
        target = _resolve(s.opts.target)
    else:
        saved = _load_settings(c).get('engine_dir')
        target = _resolve(saved if isinstance(saved, str) and saved.strip() else default_target(c))
    manifest = read_manifest(target)
    if manifest is None:
        raise Refused('No Orchestrator installation was found in {}. Give its folder with --target FOLDER.'
                      .format(target))
    projects = project_folders(c, target)
    in_place = manifest.get('in_place') is True
    with ProjectsHeld(c, target, 'removal'):
        s.say('This removes Orchestrator from {}, its icons and its entry in your command list (PATH).'
              .format(target))
        s.say('Your projects are kept.')
        if not s.confirm('Remove Orchestrator now?'):
            s.say('Nothing was removed.')
            return 1
        remove_shortcuts(s, manifest)
        if manifest.get('path'):
            remove_from_path(s, target, manifest)
        # Installed in the downloaded folder itself: only what the installation added goes away.
        names = set(ROOT_LAUNCHERS)
        if not in_place:
            names |= set(_names(manifest.get('items'))) | set(ENGINE_ITEMS)
        for name in sorted(names):
            path = target / name
            try:
                _remove(path)
            except OSError as ex:
                s.say('Could not remove {}: {}'.format(path, ex), 'WARN')
    try:
        (target / MANIFEST).unlink()
    except OSError:
        pass
    settings = _load_settings(c)
    if settings.pop('engine_dir', None) is not None:
        _save_settings(c, settings)
    try:
        target.rmdir()                           # only if nothing else is left
    except OSError:
        pass

    s.say('Orchestrator was removed.', 'OK')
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


# --- entry point -----------------------------------------------------------------------------

def parser():
    p = argparse.ArgumentParser(prog='install.py', description='Install, update or remove Orchestrator.')
    p.add_argument('--target', help='engine folder (default: C:\\Orchestrator on Windows, ~/Orchestrator elsewhere)')
    p.add_argument('--yes', action='store_true', help='answer yes to every question (for scripts)')
    p.add_argument('--uninstall', action='store_true', help='remove Orchestrator; projects are kept')
    p.add_argument('--no-path', action='store_true', help='do not change the command list (PATH)')
    p.add_argument('--no-shortcuts', action='store_true', help='do not add icons')
    p.add_argument('--no-third-party', action='store_true',
                   help='never install other software (git, AI assistants); only explain how')
    return p


def python_too_old(c):
    if c.version_info[:2] >= MIN_PYTHON:
        return None
    text = ('Orchestrator needs Python {}.{} or newer. This computer has Python {}.\n'
            'Download a newer Python from {} and run the installation again.'
            .format(MIN_PYTHON[0], MIN_PYTHON[1], '.'.join(str(n) for n in c.version_info[:3]), PYTHON_URL))
    if c.windows:
        text += '\nOn Windows you can also type: winget install Python.Python.3.12'
    return text


def main(argv=None, computer=None):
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
