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
"""
import hashlib
import ntpath
import os
import platform
import shutil
import string
import sys
import tarfile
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
_replace = os.replace  # unico punto di sostituzione (i test simulano qui uno spegnimento)


class StorageError(OrchestratorError):
    pass


class StorageBusy(StorageError):
    """Un file della cartella è in uso (tipico su Windows): si riprova al giro successivo."""


class ImportConflict(StorageError):
    pass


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
        return ['storage: oggetto richiesto']
    mode = st.get('mode')
    if mode not in MODES:
        errors.append('storage.mode: github, gdrive o local')
    pdir = st.get('project_dir')
    if pdir is not None and (not isinstance(pdir, str) or not pdir.strip() or '\x00' in pdir):
        errors.append('storage.project_dir: percorso non vuoto')
    if mode == 'local' and pdir is None:
        errors.append('storage.project_dir obbligatorio con mode "local"')
    keep = st.get('backup_keep', DEFAULT_KEEP)
    if type(keep) is not int or keep < 1:
        errors.append('storage.backup_keep: intero >= 1')
    scan = st.get('scan_seconds', DEFAULT_SCAN_SECONDS)
    if type(scan) not in (int, float) or not 0 <= scan < float('inf'):
        errors.append('storage.scan_seconds: numero non negativo')
    repos = data.get('repositories')
    if mode in LOCAL_MODES and repos is None:
        repos = data['repositories'] = {'app': {}}
    rid = storage_repository(data)
    if not isinstance(repos, dict) or rid not in repos or not isinstance(repos.get(rid), dict):
        errors.append('storage.repository: indicare un repository configurato')
        return errors
    repo = repos[rid]
    if mode in LOCAL_MODES:
        url = str(origin_path(root, rid))
        if repo.get('url') not in (None, url):
            errors.append(f'repositories.{rid}.url: con storage "{mode}" il remoto è la copia locale '
                          'del motore; togliere url')
        repo['url'] = url
        if repo.get('push', True) is not True:
            errors.append(f'repositories.{rid}.push: deve restare true con storage "{mode}"')
        repo.setdefault('integration_branches', {st.get('branch') or DEFAULT_BRANCH: {}})
    branches = repo.get('integration_branches')
    branch = st.get('branch')
    if branch is not None and (not isinstance(branches, dict) or branch not in branches):
        errors.append('storage.branch: deve essere un branch di integrazione')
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


def is_excluded(rel, extra=()):
    """Mai copiati né importati: .git, cartelle del motore, file segreti, istanza nella cartella."""
    parts = PurePosixPath(rel).parts
    if not parts:
        return True
    low = [p.lower() for p in parts]
    if '.git' in low or low[0] in (BACKUP_DIR, UPDATE_DIR):
        return True
    name = low[-1]
    if name == '.env' or name.startswith('.env.') or name.endswith(('.pem', '.key')):
        return True
    return any(rel == x or rel.startswith(x + '/') for x in extra)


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


def scan(root, extra=()):
    """Impronte dei file regolari della cartella (link simbolici e esclusioni ignorati)."""
    base = _fs(root)
    out = {}
    if not os.path.isdir(base):
        return out
    for dirpath, dirnames, filenames in os.walk(base):
        rel_dir = os.path.relpath(dirpath, base)
        rel_dir = '' if rel_dir == '.' else _key(rel_dir) + '/'
        keep = []
        for d in dirnames:
            if not os.path.islink(os.path.join(dirpath, d)) and not is_excluded(rel_dir + _key(d), extra):
                keep.append(d)
        dirnames[:] = keep
        for f in filenames:
            rel = rel_dir + _key(f)
            full = os.path.join(dirpath, f)
            if is_excluded(rel, extra) or os.path.islink(full):
                continue
            h = file_hash(full)
            if h not in (None, OTHER):
                out[rel] = h
    return out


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
        raise StorageError('storage.project_dir is missing')

    def prepare(self):
        if not self.enabled:
            return
        self.project_dir = self.resolve_project_dir()
        instance = Path(self.ctx.instance).resolve()
        if Path(os.path.abspath(self.project_dir)) == instance or _inside(self.project_dir, [instance]):
            raise StorageError('The project folder must not be the instance folder or inside it. '
                               'Choose another folder in storage.project_dir.')
        _mkdirs(self.project_dir)
        if self.work.exists():
            _rmtree(self.work)  # residui di un'operazione interrotta: solo file del motore
        st = self.load()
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
        for rel in sorted(scan(self.project_dir, self.extra_excluded())):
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
        try:
            self._sync()
            self._reported = None
        except StorageBusy as ex:
            self._report('busy', ex)
        except Exception as ex:  # la cartella di progetto non ferma mai il coordinatore
            self._report('error', ex)
        finally:
            lk.release()

    def _report(self, kind, ex):
        text = f'{type(ex).__name__}: {ex}'
        if self._reported == text:
            return
        self._reported = text
        if kind == 'busy':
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
            self._resume_import(st)
            st = self.load()
        elif j:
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
            if self._due(st):
                changes = self.changes(st)
                if changes:
                    self._ask(st, changes)
            return
        d, _ = self.ctx.pipeline.ensure_integration(self.rid, self.branch)
        new = self._stage(d, target)
        changes = self.changes(st, new)
        if changes:
            _rmtree(self.staging)
            self._ask(st, changes)
            return
        st['journal'] = {'op': 'export', 'commit': target, 'old': st['exported']['files'], 'new': new,
                         'started': iso(self.ctx.clock.now())}
        self.save(st)
        self._apply(st)

    def changes(self, st, target_files=None):
        """Percorsi diversi dall'ultima esportazione (e, se data, dalla versione di destinazione)."""
        old = st['exported']['files']
        cur = scan(self.project_dir, self.extra_excluded())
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

    def _ask(self, st, paths, conflict=False):
        shown = ', '.join(paths[:20]) + (f' and {len(paths) - 20} more' if len(paths) > 20 else '')
        if conflict:
            problem = (f'Your changes in the project folder {self.project_dir} could not be combined with the latest '
                       f'approved version, because both changed the same parts: {shown}. Nothing was overwritten.')
        else:
            problem = (f'Some files in the project folder {self.project_dir} were changed by hand: {shown}. '
                       'Nothing was overwritten. Choose what to do.')
        q, new = self.ctx.questions.ask(
            task=None, recipient=self.ctx.config.route_question('technical'), kind='storage_changes',
            problem=problem,
            alternatives=['1 import: keep my changes and save them as a new version',
                          f'2 discard: restore the approved version (a copy of my changes is kept in {BACKUP_DIR}/discarded)',
                          '3 pause: leave everything as it is and pause all work'],
            recommendation='Choose 1 if you made these changes on purpose. Answer with the number or the word.',
            consequences='The project folder is not updated until you answer. Other work continues.',
            category='technical')
        q['storage'] = self.rid
        self.ctx.questions.save()
        st['changes'] = {'question': q['id'], 'paths': paths[:500], 'since': iso(self.ctx.clock.now())}
        self.save(st)
        if new:
            self.ctx.log.warn('STORAGE', problem, event='storage_changes', question=q['id'])
            self.ctx.notify('question', f"q:{q['id']}", f"{q['id']}: {problem[:300]}")
        return q

    # --- copia nella cartella
    def _stage(self, d, commit):
        """Copia completa della versione in .orchestrator-update; restituisce le impronte."""
        g = self.ctx.pipeline.git('_integration')
        _rmtree(self.staging)
        _mkdirs(self.staging)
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
                if is_excluded(rel, self.extra_excluded()):
                    continue
                data = tf.extractfile(m).read()
                _write(self.staging / rel, data, m.mode & 0o111)
                files[rel] = hashlib.sha256(data).hexdigest()
        tar.unlink()
        return files

    def _apply(self, st, recovered=False, discard=None):
        j = st['journal']
        if recovered:
            d, _ = self.ctx.pipeline.ensure_integration(self.rid, self.branch)
            staged = self._stage(d, j['commit'])
            if staged != j['new']:
                raise StorageError('Interrupted update: the prepared copy differs from the journal')
        old, new = j['old'], j['new']
        skipped = []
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
            except PermissionError as ex:
                raise StorageBusy(f'{rel}: {ex}')
            except OSError:
                skipped.append(rel)
        for rel in sorted(set(old) - set(new)):
            dest = self.project_dir / rel
            cur = file_hash(dest)
            if cur is None:
                continue
            if cur != old[rel]:
                skipped.append(rel)
                continue
            try:
                os.unlink(_fs(dest))
            except PermissionError as ex:
                raise StorageBusy(f'{rel}: {ex}')
            _remove_empty_parents(self.project_dir, rel)
        st['exported'] = {'commit': j['commit'], 'files': new}
        st['journal'] = None
        st['updated_at'] = iso(self.ctx.clock.now())
        if skipped:
            st['rescan'] = True
        self.save(st)
        _rmtree(self.staging)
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
        if self.mode != 'gdrive':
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
            st['changes'] = None
            self.save(st)
            self.ctx.svc.update(paused=True, paused_by=who, storage_paused=True)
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
        if exported['commit'] is None:
            staged = {}
            _rmtree(self.staging)
        else:
            staged = self._stage(d, exported['commit'])
        changes = self.changes(st)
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
        self._apply(st, discard=aside)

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
        changes = self.changes(st)
        who = st['decision']['by']
        _rmtree(self.work)
        self.work.mkdir(parents=True)
        repo = self.work / 'import'
        gi.run(self.work, 'clone', '-q', '--no-checkout', str(d), str(repo))
        gi.run(repo, *GIT_OPTS, 'checkout', '-q', '--detach', base)
        files = dict(exported['files'])
        for rel in changes:
            h = file_hash(self.project_dir / rel)
            target = repo / rel
            if h in (None, OTHER):
                files.pop(rel, None)
                if os.path.lexists(_fs(target)):
                    os.unlink(_fs(target))
            else:
                data = _read(self.project_dir / rel)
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
                st['decision'] = None
                st['changes'] = None
                self.save(st)
                self._ask(st, changes, conflict=True)
                self.ctx.log.warn('STORAGE', 'Import conflict', event='storage_conflict')
                return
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
