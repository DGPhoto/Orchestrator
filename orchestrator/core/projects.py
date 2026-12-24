"""Registry of projects and choice of the project for a command (V14A).

This module only holds data and pure rules. It does not print, ask or start anything: the command line,
the menu and the installer use it (V14).

Where the data of each project lives (one folder per project, outside the engine and outside the
person's own files):

  Windows  %LOCALAPPDATA%\\Orkestrator\\projects\\<name>   (default ~\\AppData\\Local)
  macOS    ~/Library/Application Support/Orkestrator/projects/<name>
  Linux    $XDG_DATA_HOME/orkestrator/projects/<name>       (default ~/.local/share)

The registry is ``projects.json`` in the same data folder. It maps each project name to its instance
folder, its project folder (the person's files, optional) and the time it was last used.

Every function that depends on the computer takes the platform, the environment and the home folder,
so tests never touch real user folders. Times come from the caller (no clock is read here).
"""
import json
import ntpath
import os
import posixpath
import sys
import time
import unicodedata
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath, PureWindowsPath

from .util import OrchestratorError, ProcessLock, iso, stamp, write_json

APP_NAME = 'Orkestrator'            # Windows and macOS folder name
APP_NAME_LINUX = 'orkestrator'      # Linux folder name (lower case, as usual there)
PROJECTS_DIR = 'projects'
REGISTRY_FILE = 'projects.json'
BACKUP_SUFFIX = '.bak'
LOCK_SUFFIX = '.lock'
FORMAT_VERSION = 1
NAME_MAX = 64

# Names Windows reserves for devices, also when followed by an extension ("con.txt").
WINDOWS_RESERVED = frozenset(
    ['con', 'prn', 'aux', 'nul', 'conin$', 'conout$', 'clock$']
    + [f'com{i}' for i in range(10)] + [f'lpt{i}' for i in range(10)])
_NAME_CHARS = frozenset('abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_.')

# Outcomes of choose_project.
USE = 'use'
ASK = 'ask'
NONE = 'none'
UNKNOWN = 'unknown'

# Where the chosen project comes from.
FROM_PROJECT_OPTION = 'project-option'
FROM_INSTANCE_OPTION = 'instance-option'
FROM_CURRENT_FOLDER = 'current-folder'
FROM_LAST_USED = 'last-used'
FROM_ONLY_PROJECT = 'only-project'


class ProjectsError(OrchestratorError):
    """Base class. ``str(error)`` is a short English sentence for the person."""


class ProjectNameError(ProjectsError, ValueError):
    pass


class ProjectExists(ProjectsError):
    pass


class UnknownProject(ProjectsError, KeyError):
    def __str__(self):                      # KeyError would add quotes
        return self.args[0] if self.args else ''


class RegistryDamaged(ProjectsError):
    """The file cannot be read as a registry. ``repair_registry`` can continue from the last good copy."""


class RegistryTooNew(ProjectsError):
    """A newer version wrote the file. It is not damaged: update, never repair (not a RegistryDamaged)."""


class RegistryBusy(ProjectsError):
    pass


# --------------------------------------------------------------------------- folders

def _platform(platform):
    return sys.platform if platform is None else platform


def _is_windows(platform):
    return _platform(platform) == 'win32'


def _path_class(platform):
    """Concrete ``Path`` for the running system, the pure flavour for a simulated one."""
    if _is_windows(platform):
        return Path if os.name == 'nt' else PureWindowsPath
    return Path if os.name != 'nt' else PurePosixPath


def _absolute(value, platform):
    if _is_windows(platform):
        return PureWindowsPath(value).is_absolute()
    return PurePosixPath(value).is_absolute()


def data_dir(platform=None, env=None, home=None):
    """The per-user data folder of Orkestrator (not the settings folder of ``ui/home.py``)."""
    platform = _platform(platform)
    env = os.environ if env is None else env
    cls = _path_class(platform)
    home = cls(Path.home() if home is None else home)
    if platform == 'win32':
        local = env.get('LOCALAPPDATA')
        base = cls(local) if local and _absolute(local, platform) else home / 'AppData' / 'Local'
        return base / APP_NAME
    if platform == 'darwin':
        return home / 'Library' / 'Application Support' / APP_NAME
    xdg = env.get('XDG_DATA_HOME')
    # The XDG specification ignores relative values.
    base = cls(xdg) if xdg and _absolute(xdg, platform) else home / '.local' / 'share'
    return base / APP_NAME_LINUX


def projects_dir(platform=None, env=None, home=None):
    return data_dir(platform, env, home) / PROJECTS_DIR


def instance_dir(name, platform=None, env=None, home=None):
    """The instance folder for a new project called ``name`` (the name is checked first)."""
    return projects_dir(platform, env, home) / validate_name(name)


def registry_path(platform=None, env=None, home=None):
    return data_dir(platform, env, home) / REGISTRY_FILE


# --------------------------------------------------------------------------- names

def validate_name(name):
    """Return the name without surrounding spaces, or raise ``ProjectNameError``.

    A name must work as a folder name on Windows, macOS and Linux: 1 to 64 ASCII letters, digits,
    ``-``, ``_`` and ``.``; it starts with a letter or a digit, does not end with ``.``, and is not a
    name Windows reserves (``CON``, ``NUL``, ``COM1``, ``LPT1``..., also with an extension).
    Names differing only in letter case are the same project.
    """
    if not isinstance(name, str):
        raise ProjectNameError('The project name must be text.')
    name = name.strip()
    if not name:
        raise ProjectNameError('The project name is empty.')
    if len(name) > NAME_MAX:
        raise ProjectNameError(f'The project name is too long (at most {NAME_MAX} characters).')
    bad = sorted({c for c in name if c not in _NAME_CHARS})
    if bad:
        shown = ' '.join(repr(c) for c in bad[:5])
        raise ProjectNameError(
            f'The project name "{name}" contains characters that cannot be used ({shown}). '
            'Use letters, digits, "-", "_" or ".".')
    if not name[0].isalnum():
        raise ProjectNameError('The project name must start with a letter or a digit.')
    if name.endswith('.'):
        raise ProjectNameError('The project name cannot end with ".".')
    if name.split('.', 1)[0].lower() in WINDOWS_RESERVED:
        raise ProjectNameError(f'"{name}" is reserved by Windows. Choose another name.')
    return name


def name_key(name):
    """Key used to compare names: letter case does not count (Windows and macOS folders)."""
    return name.strip().casefold()


def suggest_name(text, taken=()):
    """A valid name made from any text (for example a folder name), different from ``taken``."""
    cleaned = ''.join(c if c in _NAME_CHARS else '-' for c in str(text or '').strip())
    while '--' in cleaned:
        cleaned = cleaned.replace('--', '-')
    cleaned = cleaned.strip('-_.')[:NAME_MAX].rstrip('-_.')
    try:
        base = validate_name(cleaned)
    except ProjectNameError:
        base = f'{cleaned}-project' if cleaned else 'project'
        try:
            base = validate_name(base[:NAME_MAX])
        except ProjectNameError:
            base = 'project'
    used = {name_key(t) for t in taken}
    candidate, n = base, 2
    while name_key(candidate) in used:
        tail = f'-{n}'
        candidate = base[:NAME_MAX - len(tail)].rstrip('-_.') + tail
        n += 1
    return candidate


# --------------------------------------------------------------------------- paths

def _windows_upper(text):
    # One character at a time, as Windows does: "ß" stays as it is ("SS" would be another folder).
    return ''.join(c.upper() if len(c.upper()) == 1 else c for c in text)


def path_key(value, platform=None):
    """Normalised form of an absolute path for comparison, without touching the disk.

    Windows: ``/`` and ``\\`` are the same, letter case does not count, ``\\\\?\\`` prefixes are removed.
    macOS: letter case does not count (the default disk format), and an accented letter is the same whether
    it is stored as one character or as a letter plus an accent. Linux: compared as written.
    ``.`` and ``..`` are resolved as text in every case. Returns a tuple of path parts.
    """
    text = os.fspath(value)
    if _is_windows(platform):
        text = text.replace('/', '\\')
        if text[:8].upper() == '\\\\?\\UNC\\':
            text = '\\\\' + text[8:]
        elif text[:4] in ('\\\\?\\', '\\\\.\\'):
            text = text[4:]
        text = _windows_upper(ntpath.normpath(text))
        return PureWindowsPath(text).parts
    text = posixpath.normpath(text)
    if _platform(platform) == 'darwin':
        text = unicodedata.normalize('NFD', unicodedata.normalize('NFD', text).casefold())
    return PurePosixPath(text).parts


def same_path(a, b, platform=None):
    return path_key(a, platform) == path_key(b, platform)


def inside(child, folder, platform=None):
    """True if ``child`` is ``folder`` or anywhere below it (compared as text, see ``path_key``)."""
    c, f = path_key(child, platform), path_key(folder, platform)
    return len(c) >= len(f) and c[:len(f)] == f


# --------------------------------------------------------------------------- registry

@dataclass
class Project:
    name: str
    instance: str
    project_dir: str = None
    last_used: str = None               # ISO time in UTC, or None if never used
    extra: dict = field(default_factory=dict)   # keys written by newer versions, kept as they are

    def to_dict(self):
        data = dict(self.extra)
        data.update(instance=self.instance, project_dir=self.project_dir, last_used=self.last_used)
        return data


class Registry:
    """Project name → instance folder, project folder, last use. Plus the last used project."""

    def __init__(self, platform=None):
        self.platform = _platform(platform)
        self._projects = {}             # name_key -> Project
        self.last_used = None           # name of the last used project
        self.extra = {}                 # top-level keys written by newer versions
        self.converted_from = None      # set when read from the V03 format (see load_registry)

    # reading ---------------------------------------------------------------
    def __len__(self):
        return len(self._projects)

    def __contains__(self, name):
        return isinstance(name, str) and name_key(name) in self._projects

    def names(self):
        return sorted((p.name for p in self._projects.values()), key=name_key)

    def projects(self):
        return [self._projects[name_key(n)] for n in self.names()]

    def get(self, name):
        project = self._projects.get(name_key(name)) if isinstance(name, str) else None
        if project is None:
            raise UnknownProject(_unknown_message(name, self.names()))
        return project

    def find_instance(self, folder):
        """The project whose instance folder is ``folder``, or None."""
        for project in self._projects.values():
            if same_path(project.instance, folder, self.platform):
                return project
        return None

    def last_project(self):
        if self.last_used and self.last_used in self:
            return self.get(self.last_used)
        return None

    # changing --------------------------------------------------------------
    def add(self, name, instance, project_dir=None):
        name = validate_name(name)
        if name in self:
            raise ProjectExists(f'A project called "{self.get(name).name}" already exists.')
        instance = self._absolute_text(instance, 'instance folder')
        project_dir = None if project_dir is None else self._absolute_text(project_dir, 'project folder')
        other = self.find_instance(instance)
        if other is not None:
            raise ProjectExists(f'This folder is already used by the project "{other.name}": {other.instance}')
        project = Project(name, instance, project_dir)
        self._projects[name_key(name)] = project
        return project

    def remove(self, name):
        """Forget a project (its folders are not touched)."""
        project = self.get(name)
        del self._projects[name_key(name)]
        if self.last_used and name_key(self.last_used) == name_key(name):
            self.last_used = None
        return project

    def set_project_dir(self, name, project_dir):
        project = self.get(name)
        project.project_dir = None if project_dir is None else self._absolute_text(project_dir, 'project folder')
        return project

    def mark_used(self, name, now):
        """Record that ``name`` was used at ``now`` (seconds since the epoch, from the caller's clock)."""
        project = self.get(name)
        project.last_used = iso(now)
        self.last_used = project.name
        return project

    def _absolute_text(self, value, what):
        text = os.fspath(value)
        if not text or not _absolute(text, self.platform):
            raise ProjectsError(f'The {what} must be a full path: {text!r}')
        return text

    # format ----------------------------------------------------------------
    def to_dict(self):
        data = dict(self.extra)
        data.update(
            version=FORMAT_VERSION,
            last_used=self.last_used,
            projects={p.name: p.to_dict() for p in self.projects()})
        return data

    @classmethod
    def from_dict(cls, data, platform=None, where='the list of projects'):
        """Read the current format strictly: anything unexpected is ``RegistryDamaged``, never dropped.
        A format version above ``FORMAT_VERSION`` is ``RegistryTooNew``."""
        def damaged(why):
            return RegistryDamaged(f'{where} is damaged ({why}).')

        if not isinstance(data, dict):
            raise damaged('it is not a JSON object')
        version = data.get('version')
        if not isinstance(version, int) or isinstance(version, bool):
            raise damaged('no format version')
        if version > FORMAT_VERSION:
            raise RegistryTooNew(f'{where} was written by a newer version of Orkestrator. '
                                 'Update Orkestrator to use it. Nothing was changed.')
        reg = cls(platform)
        items = data.get('projects')
        if not isinstance(items, dict):
            raise damaged('no "projects" object')
        for name, entry in items.items():
            try:
                checked = validate_name(name)
            except ProjectNameError:
                raise damaged(f'project name {name!r} is not valid') from None
            if checked != name:
                raise damaged(f'project name {name!r} is not valid')
            if not isinstance(entry, dict):
                raise damaged(f'entry of "{name}" is not an object')
            instance, project_dir, used = entry.get('instance'), entry.get('project_dir'), entry.get('last_used')
            if not isinstance(instance, str) or not _absolute(instance, reg.platform):
                raise damaged(f'"{name}" has no full instance folder')
            if project_dir is not None and not (isinstance(project_dir, str) and _absolute(project_dir, reg.platform)):
                raise damaged(f'"{name}" has a project folder that is not a full path')
            if used is not None and not isinstance(used, str):
                raise damaged(f'"{name}" has a last use that is not a time')
            if name in reg:
                raise damaged(f'"{name}" appears twice')
            extra = {k: v for k, v in entry.items() if k not in ('instance', 'project_dir', 'last_used')}
            reg._projects[name_key(name)] = Project(name, instance, project_dir, used, extra)
        last = data.get('last_used')
        if last is not None and not isinstance(last, str):
            raise damaged('the last used project is not a name')
        # A last used name that is no longer registered is simply ignored (see last_project).
        reg.last_used = reg.get(last).name if last in reg else last
        reg.extra = {k: v for k, v in data.items() if k not in ('version', 'last_used', 'projects')}
        return reg


def _unknown_message(name, names):
    known = ', '.join(names) if names else 'none yet'
    return f'There is no project called "{name}". Known projects: {known}.'


def from_v03(settings, platform=None, home=None):
    """Convert the V03 settings (``{"default_instance": FOLDER}``) to a registry.

    The default project becomes the only registered project and the last used one. Its name is made
    from the folder name. A missing, empty, relative or non-text value gives an empty registry. ``~`` at
    the start is replaced by ``home`` when it is given. The project folder is not known in V03 (None).
    """
    reg = Registry(platform)
    value = settings.get('default_instance') if isinstance(settings, dict) else None
    if not isinstance(value, str) or not value.strip():
        return reg
    value = value.strip()
    if home is not None and (value == '~' or value[:2] in ('~/', '~\\')):
        value = os.fspath(home) + value[1:]
    if not _absolute(value, reg.platform):
        return reg
    folder = (PureWindowsPath(value) if _is_windows(reg.platform) else PurePosixPath(value)).name
    name = suggest_name(folder)
    reg.add(name, value)
    reg.last_used = name
    return reg


# --------------------------------------------------------------------------- files

def backup_path(path):
    path = Path(path)
    return path.with_name(path.name + BACKUP_SUFFIX)


def _read_text(path):
    return Path(path).read_text(encoding='utf-8-sig')


def _parse(text, platform, where, home=None):
    try:
        data = json.loads(text)
    except ValueError:
        raise RegistryDamaged(f'{where} is damaged (it is not valid JSON).') from None
    if isinstance(data, dict) and 'projects' not in data and 'version' not in data and 'default_instance' in data:
        reg = from_v03(data, platform, home)        # the V03 format, read tolerantly
        reg.converted_from = where
        return reg
    return Registry.from_dict(data, platform, where)


def _damaged_help(path):
    bak = backup_path(path)
    hint = f' The previous good copy is kept in {bak}.' if bak.exists() else ''
    return f'{hint} Nothing was changed. Use the repair choice to keep the damaged file aside and continue.'


def load_registry(path, platform=None, legacy_settings=None, home=None):
    """Read the registry at ``path``.

    - Missing file: empty registry, or the conversion of the V03 settings file ``legacy_settings``
      (``converted_from`` is then that file; nothing is written: the next save stores the new format).
    - A file in the V03 format: converted the same way.
    - Damaged file (not JSON, wrong structure): ``RegistryDamaged`` with a clear sentence.
    - File written by a newer version: ``RegistryTooNew``.

    The file is never changed or removed by reading.
    """
    path = Path(path)
    try:
        text = _read_text(path)
    except FileNotFoundError:
        reg = Registry(platform)
        if legacy_settings is not None:
            try:
                data = json.loads(_read_text(legacy_settings))
            except (OSError, ValueError):
                data = None                     # V03 rule: a damaged settings file means "no default"
            reg = from_v03(data, platform, home)
            if len(reg):
                reg.converted_from = str(legacy_settings)
        return reg
    except UnicodeDecodeError:
        raise RegistryDamaged(f'The list of projects {path} is damaged (it is not text).{_damaged_help(path)}') \
            from None
    try:
        return _parse(text, platform, f'The list of projects {path}', home)
    except RegistryDamaged as error:
        raise RegistryDamaged(f'{error}{_damaged_help(path)}') from None


def _replace(src, dst, attempts=5):
    """``os.replace``, tried again shortly: on Windows it fails while a reader has the file open
    (same rule as ``util.write_json``)."""
    for i in range(attempts):
        try:
            return os.replace(src, dst)
        except OSError:
            if i == attempts - 1:
                raise
            time.sleep(0.05 * (i + 1))


def _write_bytes_atomic(path, data):
    path = Path(path)
    tmp = path.with_name(path.name + f'.{os.getpid()}.tmp')
    try:
        with open(tmp, 'wb') as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        _replace(tmp, path)
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def save_registry(path, registry):
    """Write the registry atomically, keeping the previous good file as ``<file>.bak``.

    A file in place that is damaged or written by a newer version is never overwritten:
    ``RegistryDamaged`` (see ``repair_registry``) or ``RegistryTooNew`` is raised.
    """
    path = Path(path)
    try:
        old = path.read_bytes()
    except FileNotFoundError:
        old = None
    if old is not None:
        try:
            _parse(old.decode('utf-8-sig'), registry.platform, f'The list of projects {path}')
        except (RegistryDamaged, UnicodeDecodeError) as error:
            text = str(error) if isinstance(error, RegistryDamaged) else \
                f'The list of projects {path} is damaged (it is not text).'
            raise RegistryDamaged(f'{text}{_damaged_help(path)}') from None
        _write_bytes_atomic(backup_path(path), old)
    write_json(path, registry.to_dict())


@contextmanager
def _locked(path, wait, clock, sleep):
    """Hold ``<file>.lock``. The operating system holds it, so a crash leaves no stale lock."""
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = ProcessLock(path.with_name(path.name + LOCK_SUFFIX))
    deadline = clock() + wait
    while not lock.try_acquire():
        if clock() >= deadline:
            raise RegistryBusy('Another Orkestrator window is changing the list of projects. Try again.')
        sleep(0.05)
    try:
        yield
    finally:
        lock.release()


def repair_registry(path, now, platform=None, wait=10.0, clock=time.monotonic, sleep=time.sleep):
    """Keep a damaged registry aside and continue with the last good copy.

    The damaged file is copied to ``<file>.damaged-<time>`` and then replaced atomically, so the
    registry is never missing, even if the repair is interrupted. The backup ``<file>.bak`` is used if
    it is valid, otherwise an empty registry. Returns ``(registry, kept_file)``; ``kept_file`` is None
    when the file was not damaged (nothing is done then). Works under the same lock as
    ``update_registry`` (do not call it from inside ``change``).

    ``RegistryTooNew`` is raised, and nothing is changed, if a newer version wrote the registry, or if
    the registry is damaged and a newer version wrote the backup (updating recovers those projects;
    continuing with an empty registry would hide them).
    """
    path = Path(path)
    try:
        return load_registry(path, platform), None
    except RegistryDamaged:
        pass
    with _locked(path, wait, clock, sleep):
        try:
            return load_registry(path, platform), None      # another program repaired it meanwhile
        except RegistryDamaged:
            pass
        try:
            registry = _parse(_read_text(backup_path(path)), platform, 'The backup copy')
        except RegistryTooNew:
            raise RegistryTooNew(
                f'The list of projects {path} is damaged, and its backup copy {backup_path(path)} was written '
                'by a newer version of Orkestrator. Update Orkestrator to recover your projects. '
                'Nothing was changed.') from None
        except (FileNotFoundError, ValueError, RegistryDamaged):
            registry = Registry(platform)
        kept = path.with_name(f'{path.name}.damaged-{stamp(now)}')
        n = 2
        while kept.exists():
            kept = path.with_name(f'{path.name}.damaged-{stamp(now)}-{n}')
            n += 1
        _write_bytes_atomic(kept, path.read_bytes())
        write_json(path, registry.to_dict())
        return registry, kept


def update_registry(path, change, platform=None, legacy_settings=None, home=None,
                    wait=10.0, clock=time.monotonic, sleep=time.sleep):
    """Read, change and save the registry while holding ``<file>.lock``, so that two programs saving at
    the same time never lose each other's change. ``change(registry)`` edits it in place; its result
    is returned. If the lock stays busy for ``wait`` seconds, ``RegistryBusy`` is raised and nothing
    is changed.
    """
    path = Path(path)
    with _locked(path, wait, clock, sleep):
        registry = load_registry(path, platform, legacy_settings, home)
        result = change(registry)
        save_registry(path, registry)
        return result


# --------------------------------------------------------------------------- choice

@dataclass(frozen=True)
class Choice:
    """Result of ``choose_project``.

    outcome  ``use``: run on ``instance`` (``name`` is None for an unregistered ``--instance`` folder);
             ``ask``: let the person pick one of ``choices`` (names);
             ``none``: no project is registered; ``unknown``: ``--project`` names no project.
    source   which rule decided (``project-option``, ``instance-option``, ``current-folder``,
             ``last-used``, ``only-project``), empty when nothing was decided.
    message  short English sentence for ``ask``, ``none`` and ``unknown``.
    """
    outcome: str
    source: str = ''
    name: str = None
    instance: str = None
    choices: tuple = ()
    message: str = ''


def _by_last_use(projects):
    # Most recently used first, never used last, then by name. ISO UTC times sort as text.
    return sorted(projects, key=lambda p: (p.last_used is None, _neg(p.last_used or ''), name_key(p.name)))


def _neg(text):
    return tuple(-ord(c) for c in text)


def choose_project(registry, project=None, instance=None, cwd=None):
    """Decide which project a command works on. Pure: reads nothing from the disk.

    Order (the first that applies wins):
      1. ``project``: a registered name (letter case does not count); unknown name → ``unknown``.
      2. ``instance``: that folder (relative to ``cwd`` if it is not a full path). Its registered
         name is given when it has one.
      3. ``cwd``: the registered project whose project folder or instance folder contains it (also from
         a subfolder). The deepest folder wins; two projects on the same deepest folder → ``ask``.
      4. The last used project.
      5. The only registered project, if there is exactly one.
      Otherwise ``ask`` with every project (most recently used first), or ``none`` if there are none.
    """
    platform = registry.platform
    if project is not None:
        try:
            chosen = registry.get(project)
        except UnknownProject as error:
            return Choice(UNKNOWN, FROM_PROJECT_OPTION, choices=tuple(registry.names()), message=str(error))
        return Choice(USE, FROM_PROJECT_OPTION, chosen.name, chosen.instance)
    if instance is not None:
        folder = os.fspath(instance)
        if not _absolute(folder, platform) and cwd is not None:
            join = ntpath.join if _is_windows(platform) else posixpath.join
            folder = join(os.fspath(cwd), folder)
        known = registry.find_instance(folder) if _absolute(folder, platform) else None
        if known is not None:
            return Choice(USE, FROM_INSTANCE_OPTION, known.name, known.instance)
        return Choice(USE, FROM_INSTANCE_OPTION, None, folder)
    if cwd is not None and _absolute(os.fspath(cwd), platform):
        best, depth = [], -1
        for p in registry.projects():
            for folder in (p.project_dir, p.instance):
                if folder and inside(cwd, folder, platform):
                    d = len(path_key(folder, platform))
                    if d > depth:
                        best, depth = [p], d
                    elif d == depth and p not in best:
                        best.append(p)
        if len(best) == 1:
            return Choice(USE, FROM_CURRENT_FOLDER, best[0].name, best[0].instance)
        if best:
            names = tuple(p.name for p in _by_last_use(best))
            return Choice(ASK, FROM_CURRENT_FOLDER, choices=names,
                          message='This folder belongs to more than one project. Choose one.')
    last = registry.last_project()
    if last is not None:
        return Choice(USE, FROM_LAST_USED, last.name, last.instance)
    everything = registry.projects()
    if len(everything) == 1:
        return Choice(USE, FROM_ONLY_PROJECT, everything[0].name, everything[0].instance)
    if not everything:
        return Choice(NONE, message='No project is registered yet. Create one with: ork new-project')
    return Choice(ASK, choices=tuple(p.name for p in _by_last_use(everything)),
                  message='Several projects are registered. Choose one.')
