"""Files of the person that the project wizard must never lose or publish by mistake (V32).

Three rules, used by ``wizard.py``:
  - where a path *really* is decides what is allowed (links, ``.``/``..``, letter case), never its text;
  - only a folder whose whole content is Orchestrator's is ever replaced, and what is moved goes back
    where it was if anything fails;
  - everything new is prepared in a private folder and put in place without ever replacing a file.
"""
import errno
import hashlib
import json
import os
import re
import secrets
import sys
from pathlib import Path

from ..core.config import STRUCTURE_ERRORS, ConfigError, load_config
from ..core.storage import _replace
from ..core.util import ProcessLock, acquire_stable, is_locked, release_removing, stamp
from .commands import LAUNCHER_LOCK, Stop, one_line, start_in_progress

STAGING = '.orchestrator-new-'
STAGING_NAME = re.compile(re.escape(STAGING) + r'[0-9a-f]{16}')
LOCKS = ('instance.lock', 'supervisor.lock')     # taken by every way of starting the engine; never moved
# Everything the engine, its command lines and this wizard write in a project folder.
KNOWN = {'project.json', 'plan.json', 'supervisor.json', 'templates', 'state', 'logs', 'control', 'questions',
         'storage', 'work', 'worktrees', 'tmp', 'manager', 'migration', 'reports', 'discarded', 'dashboard.html',
         'PROGRESS.md', 'QUESTIONS.md', 'notifications.jsonl', 'RUNNING.lock', '.nohooks', *LOCKS}
KNOWN_PATTERN = re.compile(r'(backup-\d{8}T.*|(project|plan)\.json.+|' + STAGING_NAME.pattern + ')')
SYSTEM_FILES = {'.DS_Store', 'desktop.ini', 'Thumbs.db'}
NEW_FILES = ('templates/coder.md', 'templates/reviewer.md', 'plan.json', 'project.json')  # project.json last
# Folders that hold a person's documents: a project is a folder inside them, never the whole of them.
PERSONAL = ('Documents', 'Desktop', 'Downloads', 'Pictures', 'Music', 'Videos', 'Movies', 'Public', 'Library',
            'AppData', 'OneDrive', 'Dropbox', 'Google Drive', 'My Drive', 'iCloudDrive')
PRIVATE = ('.ssh', '.gnupg', '.aws', '.azure', '.kube', '.docker', '.config')
SYSTEM_ROOTS = tuple('/' + name for name in ('etc', 'usr', 'var', 'opt', 'root', 'home', 'Users', 'Applications',
                                             'System'))
_FOLD = os.name == 'nt' or sys.platform == 'darwin'   # names usually ignore upper and lower case


# --- where a path really is ----------------------------------------------------------------------

def real(path):
    """Absolute path with every link followed (also when the last parts do not exist yet)."""
    return Path(os.path.realpath(path))


def same(a, b):
    """The same place on the disk, whatever the two paths look like."""
    try:
        return os.path.samefile(a, b)
    except OSError:
        x, y = str(real(a)), str(real(b))
        return x.casefold() == y.casefold() if _FOLD else x == y


def inside(path, folder):
    """``path`` is ``folder`` or is inside it."""
    path = real(path)
    return any(same(p, folder) for p in (path, *path.parents))


def typed_path(text, ctx):
    """Absolute path of a folder typed by a person: ``~`` is their home, a relative path starts from
    the folder where the command was given (never silently from the home folder)."""
    text = (text or '').strip().strip('"\'').strip()
    if '\0' in text:
        raise Stop('This is not a valid folder name. Nothing was created.', 2)
    if text == '~' or text.startswith(('~/', '~\\')):
        path = Path(ctx.home) / text[2:].lstrip('/\\')
    else:
        path = Path(os.path.expanduser(text))
    return Path(os.path.abspath(path if path.is_absolute() else ctx.cwd / path))


def folder_problem(folder):
    """Why ``folder`` cannot be used or created as a folder, or None."""
    try:
        if os.path.isdir(folder):
            os.listdir(folder)
            return None
        if os.path.lexists(folder):
            return f'{folder} is a file or a broken link, not a folder.'
        for parent in Path(folder).parents:
            if os.path.lexists(parent):
                return None if os.path.isdir(parent) else \
                    f'{folder} cannot be created: {parent} is a file, not a folder.'
    except (OSError, ValueError) as ex:
        return f'{folder} cannot be used: {plain_error(ex)}.'
    return None


def personal_folders(ctx):
    """Personal folders of this person, also with the names of their language (Linux desktops)."""
    home = Path(ctx.home)
    out = [home / name for name in PERSONAL]
    try:
        out += [cloud / name for cloud in home.glob('OneDrive*') for name in ('', *PERSONAL)]
    except OSError:
        pass
    config = ctx.env.get('XDG_CONFIG_HOME') or home / '.config'
    try:
        text = (Path(config) / 'user-dirs.dirs').read_text(encoding='utf-8', errors='replace')
    except OSError:
        text = ''
    for value in re.findall(r'^\s*XDG_\w+_DIR="([^"]+)"', text, re.M):
        out.append(Path(value.replace('$HOME', str(home), 1)))
    return out


def reserved_place(folder, ctx, drives=()):
    """Why ``folder`` can never be a project folder nor be published, or None. Only the folder itself
    (or what contains it) is refused: a project inside Documents is fine."""
    where = real(folder)
    if where.parent == where:
        return f'{folder} is a whole disk.'
    settings = Path(ctx.settings).parent
    for own, what in ((ctx.engine, 'Orchestrator itself is installed'),
                      (settings, "Orchestrator's own settings are kept")):
        if inside(own, where):
            return f'{what} in {folder}.'
    if inside(where, settings):
        return f"Orchestrator's own settings are kept in {settings}."
    if inside(ctx.home, where):
        return f'{folder} is your personal folder, or contains it.'
    if any(same(where, p) for p in (*personal_folders(ctx), *drives)):
        return f'{folder} is a general folder for all your documents, not the folder of one project.'
    if any(inside(where, Path(ctx.home) / name) for name in PRIVATE):
        return f'{folder} usually holds passwords, keys or private settings.'
    windows = ctx.env.get('SystemRoot')
    if (os.name != 'nt' and any(same(where, p) for p in SYSTEM_ROOTS)) or (windows and inside(where, windows)):
        return f'{folder} belongs to the computer, not to one project.'
    return None


def plain_error(ex):
    """An operating system error in a few English words."""
    if isinstance(ex, PermissionError):
        return 'there is no permission to read or write there, or the file is in use'
    if isinstance(ex, (NotADirectoryError, FileExistsError)):
        return 'a file with that name is in the way'
    if isinstance(ex, FileNotFoundError):
        return 'it was not found'
    if getattr(ex, 'errno', None) == errno.ENOSPC:
        return 'the disk is full'
    number = getattr(ex, 'errno', None)       # never the name of the exception (V38)
    return 'the computer reported an error' + (f' (number {number})' if number else '')


def shown_names(names, most=20):
    """File names for the screen: a few, one per line, without control characters."""
    lines = [''.join(c if c.isprintable() else '?' for c in one_line(n, 120)) for n in names[:most]]
    if len(names) > most:
        lines.append(f'... and {len(names) - most} more')
    return lines


# --- what a folder holds -------------------------------------------------------------------------

def _json(path):
    try:
        return json.loads(path.read_bytes().decode('utf-8-sig'))
    except (OSError, ValueError, RecursionError):
        return None


def _leftover(entry):
    """Something an interrupted creation, or a simple look at the project state, can leave behind."""
    if entry.is_symlink():
        return False
    if entry.name in LOCKS:
        return entry.is_file() and entry.stat().st_size == 0
    if entry.name == 'state' and entry.is_dir():
        return all(p.name == LAUNCHER_LOCK and p.stat().st_size == 0 for p in entry.iterdir())
    return entry.is_dir() and STAGING_NAME.fullmatch(entry.name) is not None


def _instruction_folders(data):
    """First folder of the instruction files named in the settings: part of the project."""
    agents = data.get('agents')
    groups = [data.get('instructions')]
    if isinstance(agents, dict):
        groups += [a.get('instructions') for a in agents.values() if isinstance(a, dict)]
    values = [Path(v) for g in groups if isinstance(g, dict) for v in g.values() if isinstance(v, str)]
    return {v.parts[0] for v in values if v.parts and not v.is_absolute()} - {'..'}


def look(instance):
    """(kind, names of the files that are not Orchestrator's). Kinds: ``empty``; ``project``; ``damaged``
    (surely a project, but its settings cannot be used); ``other`` (never touched)."""
    instance = Path(instance)
    entries = [e for e in instance.iterdir() if e.name not in SYSTEM_FILES]
    if all(_leftover(e) for e in entries):
        return 'empty', []
    settings = instance / 'project.json'
    data = _json(settings) if settings.is_file() and not settings.is_symlink() else None
    known = KNOWN | (_instruction_folders(data) if isinstance(data, dict) else set())
    foreign = sorted(e.name for e in entries
                     if (e.name not in known and not KNOWN_PATTERN.fullmatch(e.name))
                     or (e.name in LOCKS and e.is_symlink()))
    valid = False
    if isinstance(data, dict):
        try:
            load_config(instance)
            valid = True
        except (ConfigError, OSError, *STRUCTURE_ERRORS):
            pass
    plan = _json(instance / 'plan.json')
    evidence = ((isinstance(plan, dict) and isinstance(plan.get('tasks'), list))
                or isinstance(_json(instance / 'state' / 'service.json'), dict))
    if foreign or not (valid or evidence):
        return 'other', foreign
    return ('project' if valid else 'damaged'), []


def fingerprint(instance):
    """Changes when the folder is another one or holds another project."""
    st = os.stat(instance)
    digests = []
    for name in ('project.json', 'plan.json'):
        try:
            digests.append(hashlib.sha256((Path(instance) / name).read_bytes()).hexdigest())
        except FileNotFoundError:
            digests.append(None)
    return (st.st_dev, st.st_ino, *digests)


# --- the folder of the new project ---------------------------------------------------------------

class Destination:
    """The new project's folder, held from the final confirmation to the end.

    ``open`` creates the folder exclusively when it is missing and takes the locks that every way of
    starting the engine needs (``ork start``: launcher.lock; ``supervise``: supervisor.lock; ``start``:
    instance.lock). The lock files stay where they are and only the files around them move, so nobody
    can start the old project, or the new one before it is complete. Every step records its undo.
    """

    def __init__(self, instance, ctx, replace=False, before=None):
        self.path = Path(instance)
        self.ctx = ctx
        self.replace = replace
        self.before = before        # fingerprint of the project the person agreed to replace
        self.locks = []
        self.launcher = None
        self.undo = []
        self.staging = None
        self.backup_dir = None

    def changed(self):
        return Stop(f'The folder {self.path} changed while you were answering, so its files were not touched. '
                    'Look at what it holds, then run this again or choose another name.', 1)

    def busy(self):
        return Stop(f'A project with this name is running in {self.path}. Stop it first (ork stop), '
                    'or choose another name.', 1)

    # reservation
    def open(self):
        if not os.path.lexists(self.path):
            if self.replace:
                raise self.changed()
            try:
                self.make_folder(self.path)
            except FileExistsError as ex:
                raise self.changed() from ex
        self.check()
        starting = self.path / 'state' / LAUNCHER_LOCK
        if starting.is_file() and is_locked(starting):
            raise self.busy()                    # "ork start" is under way: do not disturb it
        for name in LOCKS:
            lock = ProcessLock(self.path / name)
            created = not os.path.lexists(lock.path)
            if not lock.try_acquire():
                raise self.busy()
            self.locks.append(lock)
            if created and not self.replace:     # no project was ever here: nobody else uses this file
                self.undo.append(lambda lock=lock: release_removing(lock))
        state = self.path / 'state'
        if not os.path.lexists(state):
            os.mkdir(state)
            self.undo.append(lambda: _rmdir(state))
        self.launcher = acquire_stable(state / LAUNCHER_LOCK)
        if self.launcher is None:
            raise self.busy()
        self.undo.append(lambda: release_removing(self.launcher))
        if start_in_progress(self.path, self.ctx):
            raise self.busy()
        self.check()

    def make_folder(self, folder):
        """Create ``folder`` (it must not exist) and its missing parents."""
        for parent in reversed(Path(folder).parents):
            if not os.path.lexists(parent):
                try:
                    os.mkdir(parent)
                except FileExistsError:
                    continue
                self.undo.append(lambda parent=parent: _rmdir(parent))
        os.mkdir(folder)
        self.undo.append(lambda: _rmdir(folder))

    def check(self):
        """The folder still is what the person agreed to. Repeated just before each action."""
        if self.path.is_symlink() or not self.path.is_dir():
            raise self.changed()
        kind = look(self.path)[0]
        if self.replace:
            if kind not in ('project', 'damaged') or fingerprint(self.path) != self.before:
                raise self.changed()
        elif kind != 'empty':
            raise self.changed()

    # preparation
    def prepare(self, texts):
        """Write the new files ({name: text}) in a private folder next to their final place."""
        for old in self.path.glob(STAGING + '*'):
            if STAGING_NAME.fullmatch(old.name):
                _remove_staging(old)             # from a creation interrupted earlier: we hold the locks
        staging = self.path / (STAGING + secrets.token_hex(8))
        os.mkdir(staging)
        self.staging = staging
        self.undo.append(lambda: _remove_staging(staging))
        for rel, text in texts.items():
            path = staging / rel
            path.parent.mkdir(exist_ok=True)
            path.write_text(text, encoding='utf-8')
        load_config(staging)

    # replacement
    def move(self, src, dst):
        if os.path.lexists(dst):
            raise FileExistsError(errno.EEXIST, 'File exists', str(dst))
        os.rename(src, dst)

        def back():
            if os.path.lexists(src):
                raise FileExistsError(errno.EEXIST, 'File exists', str(src))
            os.rename(dst, src)
        self.undo.append(back)

    def backup(self):
        """Move the old project (settings, plan, engine state, logs...) into backup-<time>/ in its folder.

        Only the settings would not be enough: the engine would go on with the old installed plan, task
        states and approvals. project.json goes first, so that an interruption never leaves a project
        that starts with half of its history. Older backups and the locks stay where they are."""
        base = target = self.path / f'backup-{stamp(self.ctx.now())}'
        n = 1
        while os.path.lexists(target):           # same time twice: never mix two backups
            n += 1
            target = base.with_name(f'{base.name}-{n}')
        os.mkdir(target)
        self.undo.append(lambda: _rmdir(target))
        self.backup_dir = target
        stay = {'state', target.name, self.staging.name, *LOCKS, *SYSTEM_FILES}
        entries = [e for e in self.path.iterdir()
                   if e.name not in stay and not (e.name.startswith('backup-') and e.is_dir())]
        for entry in sorted(entries, key=lambda p: (p.name != 'project.json', p.name)):
            self.move(entry, target / entry.name)
        # state/ holds a lock that is in use (Windows cannot move it): its content moves instead.
        state = [e for e in (self.path / 'state').iterdir() if e.name != LAUNCHER_LOCK]
        if state:
            os.mkdir(target / 'state')
            self.undo.append(lambda: _rmdir(target / 'state'))
            for entry in sorted(state):
                self.move(entry, target / 'state' / entry.name)
        return target

    # publication
    def publish(self):
        """Put the prepared files in place; a file that is already there is never replaced."""
        templates = self.path / 'templates'
        try:
            os.mkdir(templates)
            self.undo.append(lambda: _rmdir(templates))
            for rel in NEW_FILES:
                target = self.path / rel
                digest = hashlib.sha256((self.staging / rel).read_bytes()).digest()
                _replace(str(self.staging / rel), str(target))
                self.undo.append(lambda target=target, digest=digest: _remove_own(target, digest))
        except FileExistsError as ex:
            raise self.changed() from ex
        load_config(self.path)

    def done(self):
        """The project is complete: nothing is undone any more."""
        self.undo = []
        try:
            _remove_staging(self.staging)
        except OSError:
            pass                                 # an empty private folder; the next creation removes it
        release_removing(self.launcher)
        try:
            _rmdir(self.path / 'state')
        except OSError:
            pass
        self.release()

    def release(self):
        if self.launcher is not None:
            self.launcher.release()
        for lock in reversed(self.locks):
            lock.release()

    def rollback(self):
        """Undo everything done here, last step first, with the locks held. True if all went back."""
        ok = True
        steps, self.undo = self.undo, []
        for step in reversed(steps):
            try:
                step()
            except OSError:
                ok = False
        self.release()
        return ok


def _rmdir(folder):
    """Remove a folder created here. One that now holds somebody else's files stays."""
    try:
        os.rmdir(folder)
    except FileNotFoundError:
        pass
    except OSError:
        if not os.path.isdir(folder) or not os.listdir(folder):
            raise


def _remove_own(path, digest):
    """Remove a file written here, only if it still has the content written here."""
    try:
        if hashlib.sha256(path.read_bytes()).digest() == digest:
            path.unlink()
    except FileNotFoundError:
        pass


def _remove_staging(folder):
    """Remove a private folder of the wizard: only the files written there, then the empty folders."""
    if folder.is_symlink() or not folder.is_dir():
        return
    for rel in NEW_FILES:
        (folder / rel).unlink(missing_ok=True)
        for part in folder.glob(rel + '.*.tmp'):
            part.unlink(missing_ok=True)
    _rmdir(folder / 'templates')
    _rmdir(folder)
