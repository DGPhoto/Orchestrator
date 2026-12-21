"""Archiviazione v4 (V05): GitHub, Google Drive per desktop o cartella locale.

La cartella di progetto contiene sempre l'ultima versione approvata come file normali, senza `.git`.

- `github`: il remoto resta quello configurato; `project_dir` è facoltativa.
- `local` / `gdrive`: il remoto `origin` è un repository nudo dentro l'istanza
  (`storage/<repo>.git`), creato dal motore; i file già presenti nella cartella di progetto
  diventano il primo commit. In `gdrive` dopo ogni aggiornamento si salva anche un `git bundle`
  in `<cartella>/.orchestrator-backup/` (ultimi N).

Ogni aggiornamento della cartella passa da una copia completa in `.orchestrator-update/`
(stessa unità, quindi sostituzioni atomiche file per file) e da un journal persistito prima
di toccare un file: un'interruzione si riprende al giro successivo senza perdere nulla.
Un file la cui impronta non è né quella dell'ultima esportazione né quella di destinazione è
una modifica a mano: non si sovrascrive, si apre una domanda (importa / scarta / pausa).
Assenza di `storage` in project.json: nessuna di queste funzioni fa qualcosa (comportamento 3.x).

Esclusioni: un unico insieme (`Exclusions`) vale per il rilevamento delle modifiche a mano, per
l'importazione e per l'aggiornamento della cartella. Predefiniti in sintassi `.gitignore`
(`DEFAULT_IGNORE`), estesi dal `.gitignore` del repository e della cartella e da `storage.ignore`.
"""
import hashlib
import json
import ntpath
import os
import platform
import re
import shutil
import string
import sys
import tarfile
import time
import unicodedata
from pathlib import Path, PurePosixPath

from .util import OrchestratorError, iso, safe_name, stamp

MODES = ('github', 'gdrive', 'local')
LOCAL_MODES = ('gdrive', 'local')
BACKUP_DIR = '.orchestrator-backup'
UPDATE_DIR = '.orchestrator-update'
DEFAULT_KEEP = 5
DEFAULT_SCAN_SECONDS = 300
DEFAULT_BRANCH = 'main'
ENGINE_IDENTITY = {'name': 'Orchestrator', 'email': 'orchestrator@localhost'}
# Contenuto identico byte per byte fra commit e cartella, nomi non citati, percorsi lunghi su Windows.
GIT_OPTS = ('-c', 'core.autocrlf=false', '-c', 'core.quotepath=false', '-c', 'core.longpaths=true',
            '-c', 'core.precomposeunicode=true', '-c', 'commit.gpgsign=false')
DRIVE_NAMES = ('My Drive', 'Il mio Drive')
CHOICES = {
    'import': ('1', 'import', 'importa'),
    'discard': ('2', 'discard', 'scarta'),
    'pause': ('3', 'pause', 'pausa'),
}
OTHER = '<not a regular file>'
# `orch questions` mostra i primi 800 caratteri della domanda, la notifica i primi 300.
QUESTION_CHARS = 800
NOTICE_CHARS = 300
SHOWN_PATH_CHARS = 80
SHOWN_FOLDER_CHARS = 60
CHOICE_LINES = ('1 import: keep my changes as a new version (saved without a review)\n'
                '2 discard: restore the approved version, a copy of my changes is kept\n'
                '3 pause: leave everything as it is and pause all work')
# Predefiniti, sintassi .gitignore (documentati in docs/V4-V05.md). Mai copiati, importati, cancellati,
# sovrascritti o segnalati come modifiche a mano. I `.gitignore` e `storage.ignore` li estendono (anche `!`).
DEFAULT_IGNORE = r"""
# Files that the operating system creates by itself
.DS_Store
._*
.Spotlight-V100/
.Trashes/
.fseventsd/
.TemporaryItems/
Thumbs.db
ehthumbs.db
desktop.ini
$RECYCLE.BIN/
# Lock and temporary files of Office and LibreOffice
~$*
.~lock.*#
# Editor swap and backup files
*.swp
*.swo
*~
.#*
# Google Drive and other sync programs (temporary transfer folders)
.tmp.drivedownload/
.tmp.driveupload/
# Caches
__pycache__/
*.pyc
"""
# Scorciatoie di Google Drive (piccoli JSON che puntano a un documento online): escluse solo se lo sono.
DRIVE_SHORTCUT_SUFFIXES = ('.gdoc', '.gsheet', '.gslides', '.gdraw', '.gform', '.gmap', '.gsite',
                           '.gjam', '.gtable', '.gscript', '.gnote')
SHORTCUT_MAX_BYTES = 64 * 1024
GITIGNORE_MAX_BYTES = 1 << 20
RACY_NS = 2 * 10 ** 9  # un file cambiato da meno di 2 s rispetto alla lettura si rilegge sempre
_ICASE = os.name == 'nt' or sys.platform == 'darwin'  # file system di solito insensibile alle maiuscole
_replace = os.replace  # unico punto di sostituzione (i test simulano qui uno spegnimento)


class StorageError(OrchestratorError):
    pass


class StorageBusy(StorageError):
    """Un file della cartella è in uso (tipico su Windows): si riprova al giro successivo."""


class ImportConflict(StorageError):
    pass


class FolderUnavailable(StorageError):
    """Cartella di progetto assente a runtime (Drive non avviato, disco staccato): si riprova dopo."""


# ------------------------------------------------------------------ configurazione
def origin_path(instance_root, rid):
    return Path(instance_root).resolve() / 'storage' / f'{safe_name(rid)}.git'


def storage_repository(data):
    st = data.get('storage') or {}
    rid = st.get('repository')
    repos = data.get('repositories')
    if rid is None and isinstance(repos, dict) and len(repos) == 1:
        rid = next(iter(repos))
    return rid


def apply_defaults(data, root):
    """Completa `repositories` per i modi local/gdrive. Restituisce gli errori di configurazione."""
    st = data.get('storage')
    if st is None:
        return []
    errors = []
    if not isinstance(st, dict):
        return ['storage: write an object, for example {"mode": "local", "project_dir": "My Project"}']
    mode = st.get('mode')
    if mode not in MODES:
        errors.append('storage.mode: use "github", "gdrive" or "local"')
    pdir = st.get('project_dir')
    if pdir is not None and (not isinstance(pdir, str) or not pdir.strip() or '\x00' in pdir):
        errors.append('storage.project_dir: write the path of a folder, for example "My Project"')
    if mode == 'local' and pdir is None:
        errors.append('storage.project_dir is required with mode "local": '
                      'add the path of the folder that should hold your project')
    keep = st.get('backup_keep', DEFAULT_KEEP)
    if type(keep) is not int or keep < 1:
        errors.append('storage.backup_keep: use a whole number, 1 or more (default 5)')
    scan = st.get('scan_seconds', DEFAULT_SCAN_SECONDS)
    if type(scan) not in (int, float) or not 0 <= scan < float('inf'):
        errors.append('storage.scan_seconds: use a number of seconds, 0 or more (default 300)')
    ignore = st.get('ignore', [])
    if not isinstance(ignore, list) or any(not isinstance(x, str) or any(c in x for c in '\r\n\x00')
                                           for x in ignore):
        errors.append('storage.ignore: use a list of patterns, one per entry, for example ["build/", "*.log"]')
    repos = data.get('repositories')
    if mode in LOCAL_MODES and repos is None:
        repos = data['repositories'] = {'app': {}}
    rid = storage_repository(data)
    if not isinstance(repos, dict) or rid not in repos or not isinstance(repos.get(rid), dict):
        errors.append('storage.repository: write the id of one of the repositories in "repositories"')
        return errors
    repo = repos[rid]
    if mode in LOCAL_MODES:
        url = str(origin_path(root, rid))
        if repo.get('url') not in (None, url):
            errors.append(f'repositories.{rid}.url: remove this field. With storage mode "{mode}" the history '
                          'is kept inside the instance folder and Orchestrator sets the address itself')
        repo['url'] = url
        if repo.get('push', True) is not True:
            errors.append(f'repositories.{rid}.push: remove this field or set it to true; '
                          f'storage mode "{mode}" needs it')
        repo.setdefault('integration_branches', {st.get('branch') or DEFAULT_BRANCH: {}})
    branches = repo.get('integration_branches')
    branch = st.get('branch')
    if branch is not None and (not isinstance(branches, dict) or branch not in branches):
        names = ', '.join(branches) if isinstance(branches, dict) and branches else 'none configured'
        errors.append(f'storage.branch: use one of the integration branches of the repository ({names})')
    return errors


# ------------------------------------------------------------------ Google Drive per desktop
def detect_google_drive(system=None, env=None, home=None, drive_letters=None, is_dir=None, listdir=None):
    """Cartelle «My Drive» di Google Drive per desktop. Tutto iniettabile per i test.

    Windows: lettere di unità (`G:\\My Drive`, `G:\\Il mio Drive`) e cartelle in %USERPROFILE%;
    macOS: `~/Library/CloudStorage/GoogleDrive-*/My Drive`; Linux: nessun client ufficiale.
    """
    system = system or platform.system()
    env = os.environ if env is None else env
    is_dir = is_dir or os.path.isdir
    listdir = listdir or os.listdir
    found = []
    if system == 'Windows':
        letters = string.ascii_uppercase if drive_letters is None else drive_letters
        for letter in letters:
            for name in DRIVE_NAMES:
                candidate = f'{letter}:\\{name}'
                if is_dir(candidate):
                    found.append(candidate)
        profile = env.get('USERPROFILE')
        if profile:
            for parts in [('Google Drive', n) for n in DRIVE_NAMES] + [(n,) for n in DRIVE_NAMES] + [('Google Drive',)]:
                candidate = ntpath.join(profile, *parts)
                if is_dir(candidate) and not any(candidate.lower().startswith(f.lower()) for f in found):
                    found.append(candidate)
    elif system == 'Darwin':
        home = str(home) if home is not None else str(Path.home())
        cloud = os.path.join(home, 'Library', 'CloudStorage')
        if is_dir(cloud):
            try:
                entries = sorted(listdir(cloud))
            except OSError:
                entries = []
            for entry in entries:
                if entry.startswith('GoogleDrive-'):
                    for name in DRIVE_NAMES:
                        candidate = os.path.join(cloud, entry, name)
                        if is_dir(candidate):
                            found.append(candidate)
    return found


def folder_name(name, fallback):
    """Nome di cartella leggibile e valido su Windows, macOS e Linux (spazi e accenti ammessi)."""
    clean = ''.join('_' if c in '<>:"/\\|?*' or ord(c) < 32 else c for c in str(name)).strip(' .')
    return clean or fallback


def drive_note(system=None):
    if (system or platform.system()) == 'Linux':
        return ('Google Drive for desktop is not available for Linux. '
                'Use storage mode "local", or set storage.project_dir to a synced folder.')
    return ('Google Drive for desktop was not found on this computer. Install it and sign in, '
            'or set storage.project_dir, or use storage mode "local".')


def _inside(path, roots):
    p = os.path.normcase(os.path.abspath(str(path)))
    for r in roots:
        r = os.path.normcase(os.path.abspath(str(r)))
        if p == r or p.startswith(r.rstrip('\\/') + os.sep):
            return True
    return False


# ------------------------------------------------------------------ file della cartella di progetto
def _fs(path):
    """Percorso utilizzabile anche oltre MAX_PATH su Windows (prefisso \\\\?\\)."""
    p = os.path.abspath(str(path))
    if os.name == 'nt' and not p.startswith('\\\\?\\'):
        return '\\\\?\\UNC\\' + p[2:] if p.startswith('\\\\') else '\\\\?\\' + p
    return p


def _key(rel):
    rel = rel.replace('\\', '/')
    return unicodedata.normalize('NFC', rel) if sys.platform == 'darwin' else rel


def _link_key(rel):
    return _key(rel).casefold() if _ICASE else _key(rel)


def _glob_regex(pat):
    """Traduce un modello .gitignore (senza `!` e senza `/` iniziale o finale) in espressione regolare."""
    out, i, n = [], 0, len(pat)
    while i < n:
        c = pat[i]
        if c == '*':
            if pat.startswith('**', i) and (i == 0 or pat[i - 1] == '/'):
                if pat[i + 2:i + 3] == '/':
                    out.append('(?:[^/]*/)*')
                    i += 3
                    continue
                if i + 2 == n:
                    out.append('.*')
                    i += 2
                    continue
            while i < n and pat[i] == '*':
                i += 1
            out.append('[^/]*')
            continue
        if c == '?':
            out.append('[^/]')
        elif c == '[':
            j = i + 1
            if j < n and pat[j] in '!^':
                j += 1
            if j < n and pat[j] == ']':
                j += 1
            j = pat.find(']', j)
            if j < 0:
                out.append(re.escape(c))
            else:
                body = pat[i + 1:j].replace('\\', '\\\\')
                out.append('[^/' + body[1:] + ']' if body[:1] in ('!', '^') else '[' + body + ']')
                i = j + 1
                continue
        elif c == '\\' and i + 1 < n:
            out.append(re.escape(pat[i + 1]))
            i += 2
            continue
        else:
            out.append(re.escape(c))
        i += 1
    return ''.join(out)


def parse_ignore_line(line, icase=_ICASE):
    """Una riga in sintassi .gitignore -> (regex, negazione, solo cartelle) oppure None."""
    s = line.rstrip('\r\n')
    while s.endswith(' ') and not s.endswith('\\ '):
        s = s[:-1]
    if not s or s.startswith('#'):
        return None
    neg = s.startswith('!')
    if neg:
        s = s[1:]
    elif s.startswith(('\\!', '\\#')):
        s = s[1:]
    dir_only = s.endswith('/')
    s = s.rstrip('/')
    if not s:
        return None
    anchored = '/' in s
    s = s.lstrip('/')
    rx = _glob_regex(s)
    if not anchored:
        rx = '(?:.*/)?' + rx
    try:
        return re.compile('^' + rx + '$', re.S | (re.I if icase else 0)), neg, dir_only
    except re.error:
        return None  # modello non valido: ignorato, come fa Git


def _rules(lines, icase=_ICASE):
    return [r for r in (parse_ignore_line(x, icase) for x in lines) if r]


_DEFAULT_RULES = _rules(DEFAULT_IGNORE.splitlines(), icase=True)


def is_drive_shortcut(rel, data):
    """Scorciatoia di Google Drive (`*.gdoc`, `*.gsheet`, ...): piccolo JSON che punta al documento online."""
    if not rel.lower().endswith(DRIVE_SHORTCUT_SUFFIXES) or len(data) > SHORTCUT_MAX_BYTES:
        return False
    try:
        obj = json.loads(data.decode('utf-8-sig'))
    except (ValueError, UnicodeDecodeError):
        return False
    return isinstance(obj, dict) and any(k in obj for k in ('doc_id', 'resource_id', 'url'))


class Exclusions:
    """Un unico insieme di esclusioni per rilevamento, importazione e aggiornamento della cartella.

    Fissi e non annullabili: `.git`, cartelle del motore, segreti, istanza dentro la cartella.
    Poi i predefiniti (`DEFAULT_IGNORE`) e i modelli aggiuntivi in sintassi .gitignore, nell'ordine
    dato: decide l'ultimo modello che corrisponde; un file dentro una cartella esclusa è escluso.
    Le scorciatoie di Google Drive sono escluse in base al contenuto (`shortcut`).
    """

    def __init__(self, patterns=(), extra=()):
        self.extra = tuple(extra)
        self.patterns = tuple(patterns)
        self.rules = list(_DEFAULT_RULES) + _rules(self.patterns)

    def fixed(self, rel):
        parts = PurePosixPath(rel).parts
        if not parts:
            return True
        low = [p.lower() for p in parts]
        if '.git' in low or low[0] in (BACKUP_DIR, UPDATE_DIR):
            return True
        name = low[-1]
        if name == '.env' or name.startswith('.env.') or name.endswith(('.pem', '.key')):
            return True
        return any(rel == x or rel.startswith(x + '/') for x in self.extra)

    def _match(self, rel, is_dir):
        hit = False
        for rx, neg, dir_only in self.rules:
            if (is_dir or not dir_only) and rx.match(rel):
                hit = not neg
        return hit

    def excluded(self, rel, is_dir=False, parents=True):
        rel = rel.replace('\\', '/').strip('/')
        if self.fixed(rel):
            return True
        if parents:
            parts = rel.split('/')
            for i in range(1, len(parts)):
                sub = '/'.join(parts[:i])
                if self.fixed(sub) or self._match(sub, True):
                    return True
        return self._match(rel, is_dir)

    @staticmethod
    def shortcut(rel, data):
        return is_drive_shortcut(rel, data)

    def keep(self, files):
        """Le sole voci non escluse di un elenco {percorso: impronta}."""
        return {k: v for k, v in files.items() if not self.excluded(k)}


_DEFAULT_EXCLUSIONS = Exclusions()


def is_excluded(rel, extra=(), exclusions=None):
    """Mai copiati, importati, cancellati né segnalati: vedi `Exclusions`."""
    ex = exclusions or (Exclusions(extra=extra) if extra else _DEFAULT_EXCLUSIONS)
    return ex.excluded(rel)


def file_hash(path):
    """Impronta di un percorso: None se assente, OTHER se non è un file regolare."""
    p = _fs(path)
    try:
        if os.path.islink(p) or not os.path.isfile(p):
            return OTHER if os.path.lexists(p) else None
        h = hashlib.sha256()
        with open(p, 'rb') as f:
            for chunk in iter(lambda: f.read(1 << 20), b''):
                h.update(chunk)
        return h.hexdigest()
    except FileNotFoundError:
        return None


def scan(root, exclusions=None, cache=None):
    """Impronte dei file regolari della cartella (link simbolici ed esclusioni ignorati).

    `cache` (facoltativa) evita di rileggere i file con dimensione, date e inode invariati: un file di
    Drive solo online non viene scaricato a ogni controllo. Un file cambiato da meno di `RACY_NS`
    rispetto alla lettura non entra nella cache e viene sempre riletto (stessa regola di Git).
    """
    ex = exclusions or _DEFAULT_EXCLUSIONS
    base = _fs(root)
    out = {}
    if not os.path.isdir(base):
        return out
    seen = set()
    for dirpath, dirnames, filenames in os.walk(base):
        rel_dir = os.path.relpath(dirpath, base)
        rel_dir = '' if rel_dir == '.' else _key(rel_dir) + '/'
        keep = []
        for d in dirnames:
            if (not os.path.islink(os.path.join(dirpath, d))
                    and not ex.excluded(rel_dir + _key(d), True, parents=False)):
                keep.append(d)
        dirnames[:] = keep
        for f in filenames:
            rel = rel_dir + _key(f)
            full = os.path.join(dirpath, f)
            if ex.excluded(rel, parents=False) or os.path.islink(full):
                continue
            h = _cached_hash(full, cache, seen)
            if h in (None, OTHER):
                continue
            if rel.lower().endswith(DRIVE_SHORTCUT_SUFFIXES):
                try:
                    if os.path.getsize(full) <= SHORTCUT_MAX_BYTES and ex.shortcut(rel, _read(full)):
                        continue
                except OSError:
                    continue
            out[rel] = h
    if cache is not None:
        for k in set(cache) - seen:
            del cache[k]
    return out


def _cached_hash(full, cache, seen):
    if cache is None:
        return file_hash(full)
    try:
        st = os.stat(full, follow_symlinks=False)
    except OSError:
        return file_hash(full)
    sig = (st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_ino)
    seen.add(full)
    hit = cache.get(full)
    if hit and hit[0] == sig:
        return hit[1]
    started = time.time_ns()
    h = file_hash(full)
    if h not in (None, OTHER) and max(st.st_mtime_ns, st.st_ctime_ns) < started - RACY_NS:
        cache[full] = (sig, h)
    else:
        cache.pop(full, None)
    return h


def _remove_empty_parents(root, rel):
    base = _fs(root)
    parent = PurePosixPath(rel).parent
    while str(parent) not in ('.', ''):
        try:
            os.rmdir(os.path.join(base, *parent.parts))
        except OSError:
            return
        parent = parent.parent


def _rmtree(path):
    p = _fs(path)
    if os.path.lexists(p):
        shutil.rmtree(p, ignore_errors=False)


def parse_choice(text):
    word = (text or '').strip().lower().split()
    if not word:
        return None
    first = word[0].rstrip('.):-')
    for choice, words in CHOICES.items():
        if first in words:
            return choice
    return None


def _shorten(text, limit):
    """Conserva la fine: in un percorso è la parte che dice di quale file si tratta."""
    return text if len(text) <= limit else '...' + text[3 - limit:]


def list_paths(paths, limit, most=20, sep=', ', path_chars=SHOWN_PATH_CHARS):
    """Elenco leggibile entro `limit` caratteri; almeno un percorso compare sempre."""
    text = ''
    names = []
    for i, path in enumerate(paths[:most]):
        names.append(_shorten(path, path_chars))
        rest = len(paths) - i - 1
        candidate = sep.join(names) + (f' and {rest} more' if rest else '')
        if text and len(candidate) > limit:
            break
        text = candidate
    return text


# ------------------------------------------------------------------ gestione
class Storage:
    """Cartella di progetto e origine locale di un'istanza. `ctx` è il servizio."""

    def __init__(self, ctx, detector=None):
        self.ctx = ctx
        self.detector = detector
        self.project_dir = None
        self.ready = False
        self._last_scan = None
        self._reported = None
        self._hashes = {}  # prefiltro su dimensione/date: nessuna rilettura dei file invariati
        self._repo_ignore = {}  # commit -> righe del .gitignore del repository
        self._ex = None  # esclusioni del giro in corso: le stesse per rilevare, preparare, applicare
    # --- configurazione
    @property
    def cfg(self):
        return self.ctx.config.data.get('storage')

    @property
    def enabled(self):
        return bool(self.cfg) and (self.cfg.get('mode') in LOCAL_MODES or bool(self.cfg.get('project_dir')))

    @property
    def mode(self):
        return self.cfg.get('mode')

    @property
    def rid(self):
        return storage_repository(self.ctx.config.data)

    @property
    def branch(self):
        return self.cfg.get('branch') or next(iter(self.ctx.config.repo(self.rid)['integration_branches']))

    @property
    def origin(self):
        return origin_path(self.ctx.instance, self.rid)

    @property
    def work(self):
        return self.ctx.instance / 'tmp' / 'storage'

    @property
    def staging(self):
        return self.project_dir / UPDATE_DIR

    @property
    def backup_dir(self):
        return self.project_dir / BACKUP_DIR

    def state_key(self):
        return f'storage/{safe_name(self.rid)}.json'

    def load(self):
        return self.ctx.store.get(self.state_key(), None) or {}

    def save(self, st):
        self.ctx.store.put(self.state_key(), st)

    def git(self):
        return self.ctx.pipeline.git('_storage')

    def extra_excluded(self):
        """L'istanza dentro la cartella di progetto non viene mai copiata."""
        try:
            rel = Path(self.ctx.instance).resolve().relative_to(self.project_dir.resolve())
        except ValueError:
            return ()
        return (_key(rel.as_posix()),)

    def exclusions(self, commit=None):
        """Insieme unico di esclusioni: predefiniti, `.gitignore` del repository (al commit dato) e della
        cartella, `storage.ignore`. Lo stesso oggetto serve a rilevare, importare e aggiornare."""
        patterns = list(self._repo_gitignore(commit)) if commit else []
        try:
            p = _fs(self.project_dir / '.gitignore')
            if os.path.isfile(p) and not os.path.islink(p) and os.path.getsize(p) <= GITIGNORE_MAX_BYTES:
                patterns += _read(p).decode('utf-8', 'replace').splitlines()
        except OSError:
            pass
        patterns += list(self.cfg.get('ignore') or [])
        return Exclusions(patterns, self.extra_excluded())

    def _repo_gitignore(self, commit):
        if commit not in self._repo_ignore:
            d = self.ctx.pipeline.integration_dir(self.rid, self.branch)
            lines = []
            if d.exists():
                r = self.ctx.pipeline.git('_integration')._run_result(d, 'show', f'{commit}:.gitignore', check=False)
                if r.returncode == 0 and not r.timed_out:
                    lines = r.stdout.splitlines()
            self._repo_ignore = {commit: lines}  # solo l'ultimo: la testa cambia raramente
        return self._repo_ignore[commit]

    def scan(self, ex):
        return scan(self.project_dir, ex, self._hashes)

    def available(self):
        return os.path.isdir(_fs(self.project_dir))

    def require_folder(self):
        if not self.available():
            raise FolderUnavailable(
                f'The project folder {self.project_dir} is not available (for example Google Drive is not '
                'running or a disk is disconnected). Nothing was changed. Orchestrator will check again.')

    # --- avvio
    def resolve_project_dir(self):
        st = self.cfg
        system = platform.system()
        detect = self.detector or detect_google_drive
        if st.get('project_dir'):
            pdir = self.ctx.config.path(os.path.expanduser(st['project_dir']))
            if self.mode == 'gdrive':
                roots = detect()
                if not roots or not _inside(pdir, roots):
                    self.ctx.log.warn('STORAGE', f'Project folder {pdir} is not inside Google Drive. ' + drive_note(system),
                                      event='storage_no_drive')
            return Path(pdir)
        if self.mode == 'gdrive':
            roots = detect()
            if not roots:
                raise StorageError(drive_note(system))
            return Path(roots[0]) / folder_name(self.ctx.config.project_name, self.ctx.config.project_id)
        raise StorageError('storage.project_dir is missing: add the path of the folder that should hold your project')

    def prepare(self):
        if not self.enabled:
            return
        self.project_dir = self.resolve_project_dir()
        instance = Path(self.ctx.instance).resolve()
        if Path(os.path.abspath(self.project_dir)) == instance or _inside(self.project_dir, [instance]):
            raise StorageError('The project folder must not be the instance folder or inside it. '
                               'Choose another folder in storage.project_dir.')
        if self.work.exists():
            _rmtree(self.work)  # residui di un'operazione interrotta: solo file del motore
        st = self.load()
        used = st.get('project_dir') == str(self.project_dir) and (st.get('exported') or {}).get('commit')
        if used and not self.available():
            # Cartella già usata e ora assente (Drive non avviato, disco staccato): non ricrearla vuota.
            self.ctx.log.warn('STORAGE', f'Project folder {self.project_dir} is not available; will check again',
                              event='storage_unavailable')
        else:
            _mkdirs(self.project_dir)
        if self.mode in LOCAL_MODES and not (self.origin / 'HEAD').exists():
            self._initial_import()
            st = self.load()
        if st.get('project_dir') not in (None, str(self.project_dir)):
            # Cartella cambiata: nessuna impronta valida, ogni file presente va confrontato da capo.
            self.ctx.log.warn('STORAGE', f'Project folder changed to {self.project_dir}', event='storage_ready')
            st.update(exported={'commit': None, 'files': {}}, changes=None, decision=None)
            if (st.get('journal') or {}).get('op') == 'export':
                st['journal'] = None
        st['project_dir'] = str(self.project_dir)
        st.setdefault('exported', {'commit': None, 'files': {}})
        self.save(st)
        self.ready = True
        if (st.get('journal') or {}).get('op') == 'import':
            lk = self.ctx.pipeline.clone_lock(self.ctx.pipeline.integration_dir(self.rid, self.branch))
            with lk:
                try:
                    self._resume_import(st)
                except StorageError:
                    raise
                except OrchestratorError as ex:
                    # Prima di qualsiasi task: una storia a metà importazione porterebbe in quarantena.
                    raise StorageError(f'An interrupted import of your changes could not be completed yet: {ex}')
        self.ctx.log.info('STORAGE', f'Project folder {self.project_dir} ({self.mode})', event='storage_ready')

    def _initial_import(self):
        g = self.git()
        self.work.mkdir(parents=True, exist_ok=True)
        work = self.work / 'import'
        g.run(self.work, 'init', '-q', str(work))
        g.run(work, 'symbolic-ref', 'HEAD', f'refs/heads/{self.branch}')
        files = {}
        # Stesse esclusioni del rilevamento: file di sistema, temporanei, .gitignore e storage.ignore restano fuori.
        for rel in sorted(scan(self.project_dir, self.exclusions())):
            data = _read(self.project_dir / rel)
            files[rel] = hashlib.sha256(data).hexdigest()
            _write(work / rel, data)
        g.run(work, *GIT_OPTS, 'add', '-A', '-f')
        g.run(work, *GIT_OPTS, 'commit', '-q', '--allow-empty', '--no-verify', '-m',
              'Initial version from the project folder', identity=ENGINE_IDENTITY)
        sha = g.sha(work)
        bare = self.work / 'origin.git'
        g.run(self.work, 'init', '-q', '--bare', str(bare))
        g.run(self.work, '--git-dir', str(bare), 'symbolic-ref', 'HEAD', f'refs/heads/{self.branch}')
        g.run(work, 'push', '-q', str(bare), f'HEAD:refs/heads/{self.branch}')
        # Lo stato precede la comparsa del remoto: senza remoto lo stato non vale e l'importazione si ripete.
        st = self.load()
        st.update(project_dir=str(self.project_dir), exported={'commit': sha, 'files': files}, journal=None,
                  changes=None, decision=None, imported_at=iso(self.ctx.clock.now()))
        self.save(st)
        self.origin.parent.mkdir(parents=True, exist_ok=True)
        _replace(str(bare), str(self.origin))
        _rmtree(self.work)
        self.ctx.log.info('STORAGE', f'{len(files)} files of {self.project_dir} imported as {sha[:12]}',
                          event='storage_imported', sha=sha)
        self._backup()

    # --- ciclo
    def sync(self):
        if not self.ready:
            return
        p = self.ctx.pipeline
        lk = p.clone_lock(p.integration_dir(self.rid, self.branch))
        if not lk.acquire(blocking=False):
            return
        self._ex = None
        try:
            self._sync()
            self._reported = None
        except FolderUnavailable as ex:
            self._report('unavailable', ex)
        except StorageBusy as ex:
            self._report('busy', ex)
        except Exception as ex:  # la cartella di progetto non ferma mai il coordinatore
            self._report('error', ex)
        finally:
            self._ex = None
            lk.release()

    def _report(self, kind, ex):
        text = f'{type(ex).__name__}: {ex}'
        if self._reported == text:
            return
        self._reported = text
        if kind == 'unavailable':
            self.ctx.log.warn('STORAGE', str(ex), event='storage_unavailable')
        elif kind == 'busy':
            self.ctx.log.warn('STORAGE', text, event='storage_busy')
        else:
            self.ctx.log.error('STORAGE', text, event='storage_error')

    def _due(self, st):
        now = self.ctx.clock.now()
        every = self.cfg.get('scan_seconds', DEFAULT_SCAN_SECONDS)
        forced = st.pop('rescan', False)
        if forced:
            self.save(st)
        if forced or self._last_scan is None or now - self._last_scan >= every:
            self._last_scan = now
            return True
        return False

    def _sync(self):
        st = self.load()
        j = st.get('journal')
        if j and j.get('op') == 'import':
            self._resume_import(st)  # solo storia: non richiede la cartella
            st = self.load()
        # Cartella assente (Drive non avviato, disco staccato): niente domande di cancellazione, niente ricreazione.
        self.require_folder()
        if (st.get('journal') or {}).get('op') == 'export':
            self._apply(st, recovered=True)
            st = self.load()
        if st.get('decision'):
            return self._execute(st)
        if self._question(st):
            if self._due(st) and not self.changes(st):
                self.ctx.questions.withdraw(st['changes']['question'], 'The project folder matches the approved version again')
                st['changes'] = None
                self.save(st)
            return
        rec = self.ctx.store.integration(self.rid, self.branch)
        if rec is None or not self.ctx.pipeline.integration_dir(self.rid, self.branch).exists():
            _, rec = self.ctx.pipeline.ensure_integration(self.rid, self.branch)
        target = rec['head']
        if target == st['exported']['commit']:
            if not self._due(st):
                return
            if not st['exported'].get('incomplete'):
                self._ex = self.exclusions(target)
                changes = self.changes(st)
                if changes:
                    self._ask(st, changes)
                return
            # Alcuni file non erano stati scritti (errore del motore, non dell'utente): nuovo tentativo.
        ex = self._ex = self.exclusions(target)
        d, _ = self.ctx.pipeline.ensure_integration(self.rid, self.branch)
        new = self._stage(d, target, ex)
        changes = self.changes(st, new)
        if changes:
            _rmtree(self.staging)
            self._ask(st, changes)
            return
        st['journal'] = {'op': 'export', 'commit': target, 'old': st['exported']['files'], 'new': new,
                         'started': iso(self.ctx.clock.now())}
        self.save(st)
        self._apply(st, ex=ex)

    def changes(self, st, target_files=None):
        """Percorsi diversi dall'ultima esportazione (e, se data, dalla versione di destinazione).

        I file esclusi non contano mai: né quelli presenti nella cartella né quelli esportati in passato."""
        ex = self._ex or self.exclusions(st['exported']['commit'])  # insieme del giro in corso
        old = ex.keep(st['exported']['files'])
        cur = self.scan(ex)
        out = []
        for rel in sorted(set(cur) | set(old)):
            h = cur.get(rel)
            if h != old.get(rel) and (target_files is None or h != target_files.get(rel)):
                out.append(rel)
        return out

    def _question(self, st):
        ch = st.get('changes')
        if not ch:
            return None
        q = self.ctx.questions.get(ch.get('question'))
        if q and q['status'] == 'open':
            return q
        st['changes'] = None
        self.save(st)
        return None

    def _ask(self, st, paths, reason='changed', shown=None):
        """Domanda con tre scelte. Fatto, avviso e scelte precedono l'elenco dei file, che si accorcia:
        `orch questions` e le notifiche mostrano solo l'inizio del testo."""
        fact, label, recommendation = {
            'changed': ('Files in the project folder were changed by hand. Nothing was overwritten.', 'Files',
                        'Choose 1 if you made these changes on purpose.'),
            'conflict': ('Your changes in the project folder could not be combined with the latest approved version: '
                         'both changed the same parts. Nothing was overwritten.', 'Files you changed',
                         'Choose 2 to continue with the approved version. A copy of your changes is kept, so you '
                         'can add them again afterwards.'),
            'link': ('Your changes could not be saved: the project has a link with the same name as one of your '
                     'folders. Nothing was overwritten. Rename that folder before choosing 1.', 'Files in that folder',
                     'Rename the folder that contains these files, then choose 1.'),
        }[reason]
        missing = [p for p in paths if file_hash(self.project_dir / p) is None]
        total = len(st['exported']['files'])
        if missing and len(missing) >= max(3, (total + 1) // 2):
            # Molti file spariti insieme: più probabile una cartella non ancora sincronizzata che una scelta.
            fact += (f'\nWarning: do not choose 1 if files are missing by mistake (Google Drive still syncing, disk '
                     f'disconnected). {len(missing)} of the {total} project files are missing and choosing 1 would '
                     'delete them from the project as well.')
            recommendation = 'Choose 3 and check the folder first, unless you deleted these files on purpose.'
        shown = shown or paths
        head = f'{fact}\nChoose what to do:\n{CHOICE_LINES}\n{label}: '
        tail = f'\nFolder: {_shorten(str(self.project_dir), SHOWN_FOLDER_CHARS)}'
        problem = head + list_paths(shown, QUESTION_CHARS - len(head) - len(tail)) + tail
        q, new = self.ctx.questions.ask(
            task=None, recipient=self.ctx.config.route_question('technical'), kind='storage_changes',
            problem=problem,
            context=f'Project folder: {self.project_dir}\nFiles:\n'
                    + list_paths(shown, 3000, most=500, sep='\n', path_chars=1000),
            # Stesso testo delle righe nella domanda: `orch questions` non le ripete.
            alternatives=CHOICE_LINES.split('\n'),
            recommendation=recommendation + ' Answer with the number or the word.',
            consequences='The project folder is not updated until you answer. Other work continues. '
                         f'With 2, a copy of your changes is kept in {BACKUP_DIR}/discarded.',
            category='technical')
        q['storage'] = self.rid
        self.ctx.questions.save()
        st['changes'] = {'question': q['id'], 'paths': paths[:500], 'since': iso(self.ctx.clock.now())}
        self.save(st)
        if new:
            line = problem.replace('\n', ' ')
            self.ctx.log.warn('STORAGE', line, event='storage_changes', question=q['id'])
            self.ctx.notify('question', f"q:{q['id']}", f"{q['id']}: {line[:NOTICE_CHARS]}")
        return q

    # --- copia nella cartella
    def _stage(self, d, commit, ex=None):
        """Copia completa della versione in .orchestrator-update; restituisce le impronte.

        I file esclusi (stesso insieme del rilevamento) non vengono preparati, quindi mai scritti."""
        ex = ex or self.exclusions(commit)
        g = self.ctx.pipeline.git('_integration')
        _rmtree(self.staging)
        self.require_folder()
        os.mkdir(_fs(self.staging))  # mai ricreare la cartella di progetto se nel frattempo è sparita
        self.work.mkdir(parents=True, exist_ok=True)
        tar = self.work / 'export.tar'
        g.run(d, *GIT_OPTS, 'archive', '--format=tar', '-o', str(tar), commit)
        files = {}
        with tarfile.open(tar, encoding='utf-8') as tf:
            for m in tf:
                rel = m.name
                if (not m.isreg() or rel.startswith('/') or '..' in PurePosixPath(rel).parts
                        or (os.name == 'nt' and ':' in rel)):
                    continue
                rel = _key(rel)
                if ex.excluded(rel):
                    continue
                data = tf.extractfile(m).read()
                if ex.shortcut(rel, data):
                    continue
                _write(self.staging / rel, data, m.mode & 0o111)
                files[rel] = hashlib.sha256(data).hexdigest()
        tar.unlink()
        return files

    def _apply(self, st, recovered=False, discard=None, ex=None):
        j = st['journal']
        ex = ex or self.exclusions(j['commit'])
        if recovered:
            d, _ = self.ctx.pipeline.ensure_integration(self.rid, self.branch)
            staged = self._stage(d, j['commit'], ex)
            if staged != j['new']:
                # Esclusioni cambiate fra interruzione e ripresa: vale la copia appena preparata. Ogni file
                # viene comunque sostituito solo se ha l'impronta vecchia o già quella nuova.
                j['new'] = staged
                self.save(st)
        self.require_folder()
        old, new = j['old'], j['new']
        skipped = []
        failed = {}  # errori di scrittura del motore: non sono modifiche dell'utente
        for rel in sorted(new):
            dest = self.project_dir / rel
            cur = file_hash(dest)
            if cur == new[rel]:
                continue
            if cur != old.get(rel):
                skipped.append(rel)  # modificato a mano durante l'aggiornamento: mai sovrascritto
                continue
            try:
                os.makedirs(os.path.dirname(_fs(dest)), exist_ok=True)
                _replace(_fs(self.staging / rel), _fs(dest))
            except PermissionError as err:
                raise StorageBusy(f'{rel}: {err}')
            except OSError as err:
                failed[rel] = err
        for rel in sorted(set(old) - set(new)):
            if ex.excluded(rel):
                continue  # ora escluso: resta nella cartella, mai cancellato
            dest = self.project_dir / rel
            cur = file_hash(dest)
            if cur is None:
                continue
            if cur != old[rel]:
                skipped.append(rel)
                continue
            try:
                os.unlink(_fs(dest))
            except PermissionError as err:
                raise StorageBusy(f'{rel}: {err}')
            except OSError as err:
                failed[rel] = err
                continue
            _remove_empty_parents(self.project_dir, rel)
        files = dict(new)
        for rel in failed:
            # La cartella ha ancora la versione precedente: l'impronta registrata resta quella.
            if rel in old:
                files[rel] = old[rel]
            else:
                files.pop(rel, None)
        st['exported'] = {'commit': j['commit'], 'files': files}
        if failed:
            st['exported']['incomplete'] = True  # al giro dopo si riprova la stessa versione
        st['journal'] = None
        st['updated_at'] = iso(self.ctx.clock.now())
        if skipped:
            st['rescan'] = True
        self.save(st)
        _rmtree(self.staging)
        if failed:
            first = sorted(failed)[0]
            raise StorageError(
                f'{len(failed)} file(s) could not be written in the project folder and keep the previous '
                f'version; Orchestrator will try again. First: {first}: {failed[first]}')
        sha = j['commit']
        if discard is not None:
            self.ctx.log.warn('STORAGE', f'Changes set aside in {discard}', event='storage_discard')
        elif recovered:
            self.ctx.log.info('STORAGE', f'Interrupted update of {self.project_dir} completed ({sha[:12]})',
                              event='storage_recovered', sha=sha)
        else:
            self.ctx.log.info('STORAGE', f'{self.project_dir} updated to {sha[:12]}', event='storage_updated', sha=sha)
        self._backup()

    def _backup(self):
        if self.mode != 'gdrive' or not self.available():
            return
        try:
            _mkdirs(self.backup_dir)
            g = self.git()
            head = g.run(self.origin, '--git-dir', str(self.origin), 'rev-parse', f'refs/heads/{self.branch}')
            name = f'history-{stamp(self.ctx.clock.now())}-{head[:12]}.bundle'
            tmp = self.backup_dir / (name + '.tmp')
            g.run(self.origin, '--git-dir', str(self.origin), 'bundle', 'create', '-q', str(tmp), '--all')
            _replace(_fs(tmp), _fs(self.backup_dir / name))
            keep = self.cfg.get('backup_keep', DEFAULT_KEEP)
            bundles = sorted(p for p in os.listdir(_fs(self.backup_dir))
                             if p.startswith('history-') and p.endswith('.bundle'))
            for old in bundles[:-keep]:
                os.unlink(_fs(self.backup_dir / old))
            for leftover in os.listdir(_fs(self.backup_dir)):
                if leftover.startswith('history-') and leftover.endswith('.bundle.tmp') and leftover != name + '.tmp':
                    os.unlink(_fs(self.backup_dir / leftover))
            self.ctx.log.info('STORAGE', f'History backup {name}', event='storage_backup')
        except (OrchestratorError, OSError) as ex:
            self.ctx.log.warn('STORAGE', f'History backup failed: {ex}', event='storage_backup_failed')

    # --- risposte
    def record_decision(self, q, choice, who):
        """Registra la scelta (persistita): import e discard si eseguono nel ciclo, sotto il lock."""
        st = self.load()
        ch = st.get('changes') or {}
        if ch.get('question') != q['id'] or st.get('decision'):
            return
        if choice == 'pause':
            # Prima la pausa (persistita), poi si chiude la domanda: uno spegnimento in mezzo non la perde.
            self.ctx.svc.update(paused=True, paused_by=who, storage_paused=True)
            self.ctx.save_svc()
            st['changes'] = None
            self.save(st)
            self.ctx.log.warn('STORAGE', f'Work paused by {who}; project folder left as it is', event='storage_pause')
            return
        st['decision'] = {'choice': choice, 'by': who, 'question': q['id'], 'at': iso(self.ctx.clock.now())}
        self.save(st)

    def _execute(self, st):
        dec = st['decision']
        if dec['choice'] == 'discard':
            return self._discard(st)
        return self._import(st)

    def _discard(self, st):
        d, _ = self.ctx.pipeline.ensure_integration(self.rid, self.branch)
        exported = st['exported']
        ex = self.exclusions(exported['commit'])
        if exported['commit'] is None:
            staged = {}
            _rmtree(self.staging)
        else:
            staged = self._stage(d, exported['commit'], ex)
        self._ex = ex
        changes = self.changes(st)  # i file esclusi non vengono mai spostati
        aside = self.backup_dir / 'discarded' / stamp(self.ctx.clock.now())
        for rel in changes:
            src = self.project_dir / rel
            if file_hash(src) not in (None, OTHER):
                dst = aside / rel
                os.makedirs(os.path.dirname(_fs(dst)), exist_ok=True)
                try:
                    _replace(_fs(src), _fs(dst))
                except PermissionError as ex:
                    raise StorageBusy(f'{rel}: {ex}')
                _remove_empty_parents(self.project_dir, rel)
        old = {k: v for k, v in exported['files'].items() if k not in changes}
        st['journal'] = {'op': 'export', 'commit': exported['commit'], 'old': old, 'new': staged,
                         'started': iso(self.ctx.clock.now())}
        st['decision'] = None
        st['changes'] = None
        self.save(st)
        if exported['commit'] is None:
            st['journal'] = None
            self.save(st)
            _rmtree(self.staging)
            self.ctx.log.warn('STORAGE', f'Changes set aside in {aside}', event='storage_discard')
            return
        self._apply(st, discard=aside, ex=ex)

    def _import(self, st):
        p = self.ctx.pipeline
        if any(t.get('integration_journal') for t in self.ctx.store.tasks().values()):
            return  # un'integrazione interrotta va completata prima
        rc = self.ctx.config.repo(self.rid)
        d, rec = p.ensure_integration(self.rid, self.branch)
        gi = p.git('_integration')
        head = rec['head']
        if gi.sha(d) != head:
            raise StorageError('The project history changed outside Orchestrator; import postponed')
        exported = st['exported']
        base = exported['commit'] or head
        ex = self._ex = self.exclusions(head)
        changes = self.changes(st)  # nessun file escluso entra mai nella storia
        who = st['decision']['by']
        # I collegamenti della storia non arrivano nella cartella: un file dell'utente può averne il nome.
        # Si leggono da Git: su Windows il checkout può crearli come file normali.
        links = {_link_key(x): x for x in self._links(gi, d, base)}
        blocked = [rel for rel in changes
                   if any(_link_key(x.as_posix()) in links for x in PurePosixPath(rel).parents)]
        if blocked:
            # Scrivere lì modificherebbe la destinazione del collegamento: nessuna importazione parziale.
            return self._ask_again(st, changes, 'link', blocked)
        _rmtree(self.work)
        self.work.mkdir(parents=True)
        repo = self.work / 'import'
        gi.run(self.work, 'clone', '-q', '--no-checkout', str(d), str(repo))
        gi.run(repo, *GIT_OPTS, 'checkout', '-q', '--detach', base)
        files = ex.keep(exported['files'])
        for rel in changes:
            h = file_hash(self.project_dir / rel)
            target = repo / rel
            if h in (None, OTHER):
                files.pop(rel, None)
                if os.path.lexists(_fs(target)):
                    os.unlink(_fs(target))
            else:
                data = _read(self.project_dir / rel)
                link = links.get(_link_key(rel))
                if link is not None:
                    # Il file dell'utente prende il posto del collegamento, mai della sua destinazione.
                    gi.run(repo, 'update-index', '--force-remove', '--', link)
                    os.unlink(_fs(repo / link))
                _write(target, data)
                files[rel] = hashlib.sha256(data).hexdigest()
        gi.run(repo, *GIT_OPTS, 'add', '-A', '-f')
        if gi.rc(repo, 'diff', '--cached', '--quiet') != 0:
            gi.run(repo, *GIT_OPTS, 'commit', '-q', '--no-verify', '-m', 'Changes made in the project folder',
                   identity={'name': who, 'email': f'{safe_name(who)}@localhost'})
        commit = gi.sha(repo)
        if head != base:
            gi.run(repo, 'checkout', '-q', '-B', '_storage_merge', head)
            r = gi.rc(repo, *GIT_OPTS, '-c', f"user.name={ENGINE_IDENTITY['name']}",
                      '-c', f"user.email={ENGINE_IDENTITY['email']}", 'merge', '-q', '--no-ff', '--no-edit', commit)
            if r != 0:
                gi.run(repo, 'merge', '--abort', check=False)
                _rmtree(self.work)
                return self._ask_again(st, changes, 'conflict')
        merged = gi.sha(repo)
        gi.run(repo, 'branch', '-f', '_storage_import', merged)
        if merged != head:
            gi.run(d, 'fetch', '-q', str(repo), 'refs/heads/_storage_import')
        st['journal'] = {'op': 'import', 'prev': head, 'merge': merged, 'after': {'commit': commit, 'files': files},
                         'started': iso(self.ctx.clock.now())}
        self.save(st)
        if merged != head:
            gi.run(d, 'merge', '-q', '--ff-only', merged)
        self._resume_import(st, rc)

    def _ask_again(self, st, changes, reason, shown=None):
        st['decision'] = None
        st['changes'] = None
        self.save(st)
        self._ask(st, changes, reason, shown)
        if reason == 'link':
            self.ctx.log.warn('STORAGE', 'Import not possible: link', event='storage_link')
        else:
            self.ctx.log.warn('STORAGE', f'Import not possible: {reason}', event='storage_conflict')

    @staticmethod
    def _links(gi, d, commit):
        rows = (row.partition('\t') for row in gi.run(d, 'ls-tree', '-r', '-z', commit).split('\0'))
        return [name for meta, _, name in rows if meta.startswith('120000 ')]

    def _resume_import(self, st, rc=None):
        p = self.ctx.pipeline
        j = st['journal']
        rc = rc or self.ctx.config.repo(self.rid)
        d, rec = p.ensure_integration(self.rid, self.branch)
        gi = p.git('_integration')
        local = gi.sha(d)
        if local == j['prev'] and j['merge'] != j['prev']:
            st['journal'] = None  # interrotto prima di aggiornare la storia: la scelta resta e si ripete
            self.save(st)
            return
        if local != j['merge']:
            raise StorageError('Interrupted import: unexpected project history; check the open questions')
        gi.push(d, self.branch, list(rc['integration_branches']), rc.get('protected_branches', []))
        if rec['head'] != j['merge']:
            rec.update(head=j['merge'], updated=iso(self.ctx.clock.now()), storage_import=True)
            self.ctx.store.save_integration(self.rid, self.branch, rec)
        st.update(exported=j['after'], journal=None, decision=None, changes=None)
        self.save(st)
        if self.work.exists():
            _rmtree(self.work)
        self.ctx.log.info('STORAGE', f"Project folder changes saved as {j['merge'][:12]}", event='storage_import',
                          sha=j['merge'])

    def resumed(self):
        """Dopo un resume: nuovo controllo immediato della cartella."""
        self._last_scan = None


def _mkdirs(path):
    os.makedirs(_fs(path), exist_ok=True)


def _read(path):
    with open(_fs(path), 'rb') as f:
        return f.read()


def _write(path, data, executable=False):
    p = _fs(path)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, 'wb') as f:
        f.write(data)
    if executable and os.name != 'nt':
        os.chmod(p, 0o755)
