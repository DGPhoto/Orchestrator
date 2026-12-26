"""Files of the person that the project wizard must never lose or publish by mistake (V32, V39).

The rules, used by ``wizard.py`` (the invariants and why they hold are in docs/V4-V39.md):
  - where a path *really* is decides what is allowed, never its text; a link (symbolic link, junction)
    in a folder the wizard uses is refused, never followed;
  - what the person confirmed (folders, repository, files) is kept in a snapshot and checked again just
    before each action; if it changed, nothing is done;
  - the new project is built in a private folder created here, next to its final place, and put there
    with one rename; an old project is moved as a whole, with one rename, into the backup folder of the
    new one; nothing is ever deleted that was not written by this run and is still as it was written.
"""
import errno
import hashlib
import json
import os
import re
import secrets
import stat
import sys
from pathlib import Path

from ..core.config import STRUCTURE_ERRORS, ConfigError, load_config
from ..core.util import acquire_stable, release_removing, stamp
from .commands import LAUNCHER_LOCK, Stop, one_line, start_in_progress

STAGING = '.orchestrator-new-'
STAGING_NAME = re.compile(re.escape(STAGING) + r'[0-9a-f]{16}')
LOCKS = ('instance.lock', 'supervisor.lock')     # taken by every way of starting the engine
HELD = (*LOCKS, 'state/' + LAUNCHER_LOCK)         # what the wizard holds in an old project until it moves
# Everything the engine, its command lines and this wizard write at the top of a project folder.
KNOWN = {'project.json', 'plan.json', 'supervisor.json', 'templates', 'modes', 'state', 'logs', 'control', 'questions',
         'storage', 'worktrees', 'tmp', 'manager', 'migration', 'reports', 'discarded', 'dashboard.html',
         'PROGRESS.md', 'QUESTIONS.md', 'notifications.jsonl', 'RUNNING.lock', '.nohooks', *LOCKS}
# Backups and private folders of the wizard, and the temporary files of the engine's own writes
# (``<name>.<process number>.tmp``): never an arbitrary ending after a reserved name (V39, X10).
KNOWN_PATTERN = re.compile(r'(backup-\d{8}T[0-9A-Za-z-]*|(project|plan)\.json\.\d+\.tmp|'
                           + STAGING_NAME.pattern + ')')
SYSTEM_FILES = {'.DS_Store', 'desktop.ini', 'Thumbs.db'}
NEW_FILES = ('templates/author.md', 'templates/reviewer.md', 'plan.json', 'project.json')
# Folders that hold a person's documents: a project is a folder inside them, never the whole of them.
PERSONAL = ('Documents', 'Desktop', 'Downloads', 'Pictures', 'Music', 'Videos', 'Movies', 'Public', 'Library',
            'AppData', 'OneDrive', 'Dropbox', 'Google Drive', 'My Drive', 'iCloudDrive')
PRIVATE = ('.ssh', '.gnupg', '.aws', '.azure', '.kube', '.docker', '.config')
SYSTEM_ROOTS = tuple('/' + name for name in ('etc', 'usr', 'var', 'opt', 'root', 'home', 'Users', 'Applications',
                                             'System'))
_FOLD = os.name == 'nt' or sys.platform == 'darwin'   # names usually ignore upper and lower case
# Windows reparse points that lead somewhere else (symbolic link, junction). Cloud placeholders
# (OneDrive) are reparse points too, but they are the file itself: they are not links.
_REDIRECTS = (0xA000000C, 0xA0000003)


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
    the folder where the command was given (never silently from the home folder). ``..`` is kept as
    typed: only the disk can say where it leads (``physical``)."""
    text = (text or '').strip().strip('"\'').strip()
    if '\0' in text:
        raise Stop('This is not a valid folder name. Nothing was created.', 2)
    if text == '~' or text.startswith(('~/', '~\\')):
        path = Path(ctx.home) / text[2:].lstrip('/\\')
    else:
        path = Path(os.path.expanduser(text))
    return path if path.is_absolute() else Path(ctx.cwd) / path


def is_link(st):
    """A link of any kind (``lstat`` result): symbolic link, or a Windows junction."""
    return stat.S_ISLNK(st.st_mode) or getattr(st, 'st_reparse_tag', 0) in _REDIRECTS


def _fixed_link(path, st):
    """A link of the operating system that only the administrator can change (``/tmp`` and ``/var`` on
    macOS, ``/bin`` on Linux): it cannot be turned somewhere else while the wizard works."""
    if os.name == 'nt' or st.st_uid != 0:
        return False
    try:
        up = os.lstat(Path(path).parent)
    except OSError:
        return False
    return up.st_uid == 0 and not up.st_mode & 0o022


class LinkFound(Exception):
    def __init__(self, path, link):
        super().__init__(str(link))
        self.path, self.link = path, link

    def message(self):
        shown = f'{self.path} (really {real(self.path)})'
        where = '' if str(self.link) == str(self.path) else f': {self.link} is a link'
        return (f'{shown} is reached through a link (a shortcut to another place){where}. For the safety of your '
                'files Orkestrator never follows links here: type the real folder instead.')


def physical(path):
    """The folder ``path`` leads to, following the disk part by part (``..`` after a link is where the
    link really leads, not the text before it). Raises ``LinkFound`` at the first link; the parts that
    do not exist yet are taken as typed."""
    path = Path(path)
    parts = path.parts
    cur = Path(parts[0])
    exists = True
    for part in parts[1:]:
        if part == '..':
            cur = cur.parent
            continue
        if part == '.':
            continue
        nxt = cur / part
        if exists:
            try:
                st = os.lstat(nxt)
            except (FileNotFoundError, NotADirectoryError):
                exists = False
            else:
                if is_link(st):
                    if not _fixed_link(nxt, st):
                        raise LinkFound(path, nxt)
                    nxt = real(nxt)
        cur = nxt
    return cur


def identity(path):
    """(device, file number) of a real folder at ``path`` (never through a link), or None."""
    try:
        st = os.lstat(path)
    except OSError:
        return None
    if is_link(st) or not stat.S_ISDIR(st.st_mode):
        return None
    return st.st_dev, st.st_ino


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
    for own, what in ((ctx.engine, 'Orkestrator itself is installed'),
                      (settings, "Orkestrator's own settings are kept")):
        if inside(own, where):
            return f'{what} in {folder}.'
    if inside(where, settings):
        return f"Orkestrator's own settings are kept in {settings}."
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
    if getattr(ex, 'errno', None) == errno.ENOTEMPTY:
        return 'a folder with that name is in the way'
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
        if is_link(os.lstat(path)):
            return None
        return json.loads(Path(path).read_bytes().decode('utf-8-sig'))
    except (OSError, ValueError, RecursionError):
        return None


def _lstat(path):
    try:
        return os.lstat(path)
    except OSError:
        return None


def _leftover(entry):
    """Something an interrupted creation, or a simple look at the project state, can leave behind."""
    st = _lstat(entry)
    if st is None or is_link(st):
        return False
    if entry.name in SYSTEM_FILES:
        return True
    if entry.name in LOCKS:
        return stat.S_ISREG(st.st_mode) and st.st_size == 0
    if entry.name == 'state' and stat.S_ISDIR(st.st_mode):
        for p in entry.iterdir():
            inner = _lstat(p)
            if p.name != LAUNCHER_LOCK or inner is None or not stat.S_ISREG(inner.st_mode) or inner.st_size:
                return False
        return True
    return stat.S_ISDIR(st.st_mode) and STAGING_NAME.fullmatch(entry.name) is not None


def _instruction_folders(data):
    """First folder of the instruction files named in the settings: part of the project."""
    agents = data.get('agents')
    groups = [data.get('instructions')]
    if isinstance(agents, dict):
        groups += [a.get('instructions') for a in agents.values() if isinstance(a, dict)]
    values = [Path(v) for g in groups if isinstance(g, dict) for v in g.values() if isinstance(v, str)]
    return {v.parts[0] for v in values if v.parts and not v.is_absolute()} - {'..'}


def look(instance):
    """(kind, names that are not Orkestrator's). Kinds: ``empty`` (nothing at all); ``leftover`` (only
    what an interrupted creation leaves); ``project``; ``damaged`` (surely a project, but its settings
    cannot be used); ``other`` (never touched). A link at the top of the folder, or a ``state`` that is
    not a real folder, is never Orkestrator's."""
    instance = Path(instance)
    entries = list(instance.iterdir())
    if not entries:
        return 'empty', []
    if all(_leftover(e) for e in entries):
        return 'leftover', []
    settings = instance / 'project.json'
    data = _json(settings)
    known = KNOWN | (_instruction_folders(data) if isinstance(data, dict) else set())
    foreign = []
    for e in entries:
        st = _lstat(e)
        if e.name in SYSTEM_FILES and st is not None and not is_link(st):
            continue
        if st is None or is_link(st):
            foreign.append(f'{e.name} (a link to another place)')
        elif e.name == 'state' and not stat.S_ISDIR(st.st_mode):
            foreign.append(e.name)
        elif e.name not in known and not KNOWN_PATTERN.fullmatch(e.name):
            foreign.append(e.name)
    state = instance / 'state'
    if os.path.isdir(state) and not os.path.islink(state):
        foreign += [f'state/{p.name} (a link to another place)' for p in state.iterdir()
                    if _lstat(p) is None or is_link(_lstat(p))]
    foreign.sort()
    valid = False
    if isinstance(data, dict):
        try:
            load_config(instance)
            valid = True
        except (ConfigError, OSError, *STRUCTURE_ERRORS):
            pass
    plan = _json(instance / 'plan.json')
    evidence = ((isinstance(plan, dict) and isinstance(plan.get('tasks'), list))
                or isinstance(_json(state / 'service.json'), dict))
    if foreign or not (valid or evidence):
        return 'other', foreign
    return ('project' if valid else 'damaged'), []


def _digest(path):
    try:
        if is_link(os.lstat(path)):
            return 'link'
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except FileNotFoundError:
        return None


def inventory(instance):
    """Names and kinds at the top of a project folder. The lock files and ``state`` are left out: the
    wizard itself may create them when it takes the locks (their kind is checked by ``look``)."""
    out = []
    for e in Path(instance).iterdir():
        if e.name in (*LOCKS, 'state', *SYSTEM_FILES):
            continue
        st = _lstat(e)
        kind = 'gone' if st is None else 'link' if is_link(st) else 'dir' if stat.S_ISDIR(st.st_mode) else 'file'
        out.append((e.name, kind))
    return sorted(out)


def fingerprint(instance):
    """Changes when the folder is another one, holds another project or other entries."""
    ident = identity(instance)
    if ident is None:
        raise FileNotFoundError(errno.ENOENT, 'Not a folder', str(instance))
    return (*ident, _digest(Path(instance) / 'project.json'), _digest(Path(instance) / 'plan.json'),
            tuple(inventory(instance)))


def observe(instance):
    """What the person sees and agrees to about the destination: kept until the end and compared again
    before every action (V39). ``kind`` as ``look``, or ``absent``."""
    if not os.path.lexists(instance):
        return {'kind': 'absent'}
    kind = look(instance)[0]
    seen = {'kind': kind, 'identity': identity(instance)}
    if kind == 'empty':
        return seen
    seen['fingerprint'] = fingerprint(instance)
    return seen


# --- the folder of the new project ---------------------------------------------------------------

class Destination:
    """The new project's folder, from the final confirmation to the end.

    ``open`` takes the locks of an old project (with the identity of each lock file, never only its
    name) and creates the private folder next to the destination. ``prepare`` writes the new files
    there. ``publish`` moves the old project as a whole into ``backup-<time>`` of the private folder,
    then renames the private folder to the destination: the destination is never written file by file.
    Every step records how to undo it; nothing is ever deleted unless this run wrote it and it is still
    as it was written.
    """

    def __init__(self, instance, ctx, seen):
        self.path = Path(instance)
        self.parent = self.path.parent
        self.ctx = ctx
        self.seen = seen                # observe() at the confirmation
        self.old = seen['kind'] in ('project', 'damaged', 'leftover')
        self.locks = {}                 # name in the old project -> held lock
        self.undo = []
        self.kept = []                  # places with files that are kept for the person to look at
        self.staging = None
        self.staging_id = None
        self.written = {}               # file in the private folder -> digest of what was written
        self.backup_dir = None
        self.parent_id = None

    def changed(self):
        return Stop(f'The folder {self.path} changed while you were answering, so its files were not touched. '
                    'Look at what it holds, then run this again or choose another name.', 1)

    def busy(self):
        return Stop(f'A project with this name is running in {self.path}. Stop it first (ork stop), '
                    'or choose another name.', 1)

    # reservation
    def open(self):
        self.check_destination()
        if self.old:
            self.hold()
            if start_in_progress(self.path, self.ctx):
                raise self.busy()
            self.check_destination()
        self.make_parents()
        staging = self.parent / (STAGING + secrets.token_hex(8))
        os.mkdir(staging)
        self.staging, self.staging_id = staging, identity(staging)
        self.undo.append(self.discard_staging)

    def hold(self):
        """Take the locks of the old project. A lock file must be a real file, and the one at its path."""
        state = self.path / 'state'
        st = _lstat(state)
        if st is not None and (is_link(st) or not stat.S_ISDIR(st.st_mode)):
            raise self.changed()
        if st is None:
            os.mkdir(state)
            self.undo.append(lambda: _rmdir(state))
        for rel in HELD:
            path = self.path / rel
            st = _lstat(path)
            if st is not None and not stat.S_ISREG(st.st_mode):
                raise self.changed()
            lock = acquire_stable(path, make_parent=False)
            if lock is None:
                raise self.busy()
            self.locks[rel] = lock
            if st is None:                       # created now: removed on undo, if still the same empty file
                self.undo.append(lambda lock=lock: _remove_lock(lock))
            if not self.same_lock(self.path, rel):
                raise self.changed()

    def same_lock(self, base, rel):
        """The lock file at ``base/rel`` is the very file this run holds (V39, X07)."""
        lock = self.locks[rel]
        st = _lstat(Path(base) / rel)
        if st is None or lock.fd is None or not stat.S_ISREG(st.st_mode):
            return False
        held = os.fstat(lock.fd)
        return (st.st_dev, st.st_ino) == (held.st_dev, held.st_ino)

    def make_parents(self):
        """Create the missing folders above the destination; none of them may be a link."""
        try:
            physical(self.path)
        except LinkFound as ex:
            raise self.changed() from ex
        missing = []
        for folder in [self.parent, *self.parent.parents]:
            if os.path.lexists(folder):
                break
            missing.append(folder)
        for folder in reversed(missing):
            os.mkdir(folder)
            self.undo.append(lambda folder=folder: _rmdir(folder))
        self.parent_id = identity(self.parent)
        if self.parent_id is None:
            raise self.changed()

    def make_folder(self, folder):
        """Create the project folder of the person (it must not exist) and its missing parents."""
        missing = [folder]
        for parent in Path(folder).parents:
            if os.path.lexists(parent):
                break
            missing.append(parent)
        for path in reversed(missing):
            os.mkdir(path)
            self.undo.append(lambda path=path: _rmdir(path))

    def check_destination(self):
        """The destination still is what the person agreed to: the same folder (or still none), with
        the same content. Repeated just before each action."""
        try:
            physical(self.path)
        except LinkFound as ex:
            raise self.changed() from ex
        kind = self.seen['kind']
        if kind == 'absent':
            if os.path.lexists(self.path):
                raise self.changed()
            return
        if identity(self.path) != self.seen['identity']:
            raise self.changed()
        if kind == 'empty':
            if os.listdir(self.path):
                raise self.changed()
            return
        if look(self.path)[0] != kind or fingerprint(self.path) != self.seen['fingerprint']:
            raise self.changed()

    def check(self):
        """Everything still is as agreed: destination, locks, private folder."""
        self.check_destination()
        if any(not self.same_lock(self.path, rel) for rel in self.locks):
            raise self.changed()
        if self.staging is not None and (identity(self.staging) != self.staging_id
                                         or identity(self.parent) != self.parent_id):
            raise self.changed()

    # preparation
    def prepare(self, texts):
        """Write the new files ({name: text}) in the private folder, each one created here."""
        for rel, text in texts.items():
            path = self.staging / rel
            if not os.path.isdir(path.parent):
                os.mkdir(path.parent)            # removed with the private folder (discard_staging)
            if rel in self.written:
                if _digest(path) != self.written[rel]:
                    raise self.changed()
                os.unlink(path)                  # written by this run and unchanged: written again
                del self.written[rel]
            os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666))
            self.written[rel] = hashlib.sha256(b'').hexdigest()
            path.write_text(text, encoding='utf-8')
            self.written[rel] = _digest(path)
        load_config(self.staging)

    # the change itself
    def publish(self):
        """Move the old project into backup-<time> of the private folder (one rename), then the private
        folder to the destination (one rename). Each rename only goes to a place that is free."""
        self.check()
        for rel, digest in self.written.items():
            if _digest(self.staging / rel) != digest:
                raise self.changed()
        if self.old:
            self.move_old()
        if self.seen['kind'] == 'empty' and os.name == 'nt':
            os.rmdir(self.path)                  # Windows never renames onto a folder; fails if not empty
            self.undo.append(lambda: os.mkdir(self.path))
        self.undo.append(self.unpublish)         # before the rename: Ctrl+C can come right after it
        os.rename(self.staging, self.path)       # POSIX: fails unless the destination is missing or empty
        if identity(self.path) != self.staging_id:
            raise self.changed()
        if self.backup_dir is not None:
            self.backup_dir = self.path / self.backup_dir.name

    def move_old(self):
        name = f'backup-{stamp(self.ctx.now())}'
        target = self.staging / name
        if os.path.lexists(target):
            raise self.changed()
        if os.name == 'nt':
            # Windows cannot rename a folder with open files: the locks are given back just before, and a
            # project that starts meanwhile keeps its own lock open, so the rename fails and nothing moves.
            self.release_locks()
        moving = identity(self.path)
        self.undo.append(lambda: self.move_back(target, moving))   # before the rename: Ctrl+C can come right after
        self.backup_dir = target                 # where the old project is, until the last rename
        os.rename(self.path, target)
        # The folder moved is the one agreed, with the same content and the same locks (V39, X07, X10).
        if identity(target) != self.seen['identity'] or fingerprint(target) != self.seen['fingerprint']:
            raise self.changed()
        if os.name != 'nt' and any(not self.same_lock(target, rel) for rel in self.locks):
            raise self.changed()

    def move_back(self, target, moved):
        if moved is None or identity(target) != moved:
            if identity(self.path) == moved:     # the old project never moved
                self.backup_dir = None
                return
            raise FileNotFoundError(errno.ENOENT, 'Not found', str(target))
        if os.path.lexists(self.path):
            raise FileExistsError(errno.EEXIST, 'File exists', str(self.path))
        os.rename(target, self.path)
        self.backup_dir = None

    def unpublish(self):
        if identity(self.staging) == self.staging_id:
            return                               # the private folder never moved
        if identity(self.path) != self.staging_id or os.path.lexists(self.staging):
            raise FileExistsError(errno.EEXIST, 'File exists', str(self.staging))
        if self.backup_dir is not None:
            self.backup_dir = self.path / self.backup_dir.name
        os.rename(self.path, self.staging)
        if self.backup_dir is not None:
            self.backup_dir = self.staging / self.backup_dir.name

    def discard_staging(self):
        """Remove the private folder: only the files written here and still as written. A file that
        changed is kept, and so is the folder around it."""
        for rel, digest in self.written.items():
            path = self.staging / rel
            if _digest(path) == digest:
                os.unlink(path)
        self.written = {}
        folders = {p for rel in NEW_FILES for p in Path(rel).parents if str(p) != '.'}
        try:
            for folder in sorted(folders, key=lambda p: -len(p.parts)):
                _rmdir(self.staging / folder)
            _rmdir(self.staging)
        except OSError:
            self.kept.append(self.staging)
            raise
        if os.path.lexists(self.staging):
            self.kept.append(self.staging)

    # end
    def done(self):
        """The project is complete: nothing is undone any more."""
        self.undo = []
        self.release_locks()

    def release_locks(self):
        for lock in self.locks.values():
            lock.release()

    def rollback(self):
        """Undo everything done here, last step first. True if all went back."""
        ok = True
        steps, self.undo = self.undo, []
        for step in reversed(steps):
            try:
                step()
            except OSError:
                ok = False
        self.release_locks()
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


def _remove_lock(lock):
    """Remove a lock file created by this run, only if it still is that file and still empty."""
    try:
        if lock.fd is not None and os.fstat(lock.fd).st_size == 0:
            release_removing(lock)
    except OSError:
        pass
