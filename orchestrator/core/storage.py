"""Archiviazione v4 (V05): GitHub, Google Drive per desktop o cartella locale.

La cartella di progetto contiene sempre l'ultima versione approvata come file normali, senza `.git`.

- `github`: il remoto resta quello configurato; `project_dir` è facoltativa.
- `local` / `gdrive`: il remoto `origin` è un repository nudo dentro l'istanza
  (`storage/<repo>.git`), creato dal motore; i file già presenti nella cartella di progetto
  diventano il primo commit. In `gdrive` dopo ogni aggiornamento si salva anche un `git bundle`
  in `<cartella>/.orchestrator-backup/` (ultimi N, al più `backup_days` giorni). V30 (docs/V4-V30.md): il
  bundle non contiene i file esclusi né quelli cancellati dal progetto da più di `backup_days` giorni.

Ogni aggiornamento della cartella passa da una copia completa in una cartella univoca
`.orchestrator-update-<codice>/` creata in esclusiva e registrata nello stato prima di crearla (V19),
e da un journal persistito prima di toccare un file: un'interruzione si riprende al giro successivo.
Un file della cartella non viene mai sovrascritto né cancellato: si sposta atomicamente nella copia
di lavoro, si verificano i byte effettivamente spostati e la nuova versione si pubblica senza mai
rimpiazzare un file arrivato nel frattempo (`_replace`), solo se ha ancora l'impronta approvata (V24).
Si cancellano solo contenuti creati dal motore e inventariati nello stato, dopo averne ricontrollato
l'impronta; un file spostato dalla cartella dell'utente non si cancella mai (`previous/`, V24).
V37 (docs/V4-V37.md), un solo invariante per ogni spostamento e rimozione: verso un nome che può
esistere si usa una rinomina che il sistema rifiuta se il nome è occupato (`_rename_noreplace`), mai un
controllo seguito da una rinomina che sostituisce; un nome del motore si toglie solo dopo averlo
spostato in un nome privato e controllato lì (`_drop_name`), mai con una rimozione diretta; nel dubbio si
conservano entrambe le versioni.
Un file la cui impronta non è né quella dell'ultima esportazione né quella di destinazione è
una modifica a mano: non si sovrascrive, si apre una domanda (importa / scarta / pausa). La
risposta vale solo per i file e le impronte mostrati nella domanda.
Assenza di `storage` in project.json: nessuna di queste funzioni fa qualcosa (comportamento 3.x).

Esclusioni: un unico insieme (`Exclusions`) vale per il rilevamento delle modifiche a mano, per
l'importazione e per l'aggiornamento della cartella. Predefiniti in sintassi `.gitignore` nella
risorsa `storage_ignore.txt`, estesi dai `.gitignore` del repository e della cartella (anche nelle
sottocartelle, relativi alla loro posizione) e da `storage.ignore`.
"""
import errno
import hashlib
import json
import ntpath
import os
import platform
import re
import secrets
import shutil
import stat
import string
import sys
import tarfile
import threading
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from .procs import resolve_command, run_process
from .util import OrchestratorError, iso, safe_name, stamp

MODES = ('github', 'gdrive', 'local')
LOCAL_MODES = ('gdrive', 'local')
BACKUP_DIR = '.orchestrator-backup'
UPDATE_DIR = '.orchestrator-update'  # V05: nome fisso, mai più creato; ora `UPDATE_DIR-<codice>`
RESERVED_PREFIX = '.orchestrator-'  # nomi riservati al motore in cima alla cartella di progetto
RECOVERED_DIR = 'recovered'  # in BACKUP_DIR: file trovati dove il motore non se li aspettava
# V24 (X01): in BACKUP_DIR, le versioni precedenti spostate fuori dalla cartella da un aggiornamento. Sono
# file dell'utente (stesso inode): un programma con il file ancora aperto può scriverci, quindi non si
# cancellano mai automaticamente.
PREVIOUS_DIR = 'previous'
# Per quanto tempo, dopo l'aggiornamento, una versione precedente si ricontrolla (a ogni `scan_seconds`):
# un programma che la tiene aperta può salvarci anche molto dopo. Poi resta comunque in PREVIOUS_DIR.
PREVIOUS_WATCH_SECONDS = 7 * 24 * 3600
DEFAULT_KEEP = 5
# V30 (V4UX-28): giorni dopo i quali un file cancellato dal progetto esce dai backup e un vecchio bundle si toglie.
DEFAULT_BACKUP_DAYS = 30
DAY_SECONDS = 24 * 3600
_BUNDLE_TIME = re.compile(r'history-(\d{8}T\d{12}Z)-')
# `git fast-import` legge solo da stdin e `run_process` vi scrive solo testo: qui servono i byte di un file.
_STDIN_RUNNER = ('import subprocess,sys\n'
                 'with open(sys.argv[1],"rb") as f: sys.exit(subprocess.call(sys.argv[2:],stdin=f))')
DEFAULT_SCAN_SECONDS = 300
DEFAULT_BRANCH = 'main'
# V22 (X15): metadati tecnici Git, mai mostrati all'utente. Un solo indirizzo impersonale per tutti i
# commit del motore (dominio riservato `.invalid`, RFC 2606), definito solo qui. Eccezione in docs/V4-V22.md.
GIT_EMAIL = 'engine@orchestrator.invalid'
ENGINE_IDENTITY = {'name': 'Orchestrator', 'email': GIT_EMAIL}
# Contenuto identico byte per byte fra commit e cartella, nomi non citati, percorsi lunghi su Windows.
GIT_OPTS = ('-c', 'core.autocrlf=false', '-c', 'core.quotepath=false', '-c', 'core.longpaths=true',
            '-c', 'core.precomposeunicode=true', '-c', 'commit.gpgsign=false')
DRIVE_NAMES = ('My Drive', 'Il mio Drive')
DRIVE_FIXED = 3  # Windows, GetDriveTypeW: disco locale (così si presenta anche Google Drive per desktop)
DETECT_SECONDS = 5  # attesa massima complessiva della ricerca di Google Drive (V30, V4UX-25)
CHOICES = {
    'import': ('1', 'import', 'importa'),
    'discard': ('2', 'discard', 'scarta'),
    'pause': ('3', 'pause', 'pausa'),
}
OTHER = '<not a regular file>'
# `ork questions` mostra i primi 800 caratteri della domanda, la notifica i primi 300.
QUESTION_CHARS = 800
NOTICE_CHARS = 300
SHOWN_PATH_CHARS = 80
SHOWN_FOLDER_CHARS = 60
CHOICE_LINES = ('1 import: keep my changes as a new version (saved without a review)\n'
                '2 discard: restore the approved version, a copy of my changes is kept\n'
                '3 pause: leave everything as it is and pause all work')
# Predefiniti, sintassi .gitignore (documentati in docs/V4-V05.md), in una risorsa del pacchetto (V19).
# Mai copiati, importati, cancellati, sovrascritti o segnalati come modifiche a mano.
# I `.gitignore` e `storage.ignore` li estendono (anche `!`).
DEFAULT_IGNORE_FILE = Path(__file__).with_name('storage_ignore.txt')


def _load_default_ignore(path=DEFAULT_IGNORE_FILE):
    try:
        return path.read_text(encoding='utf-8')
    except OSError as ex:  # installazione incompleta: meglio fermarsi che copiare file di sistema
        raise ImportError(f'Orchestrator is incomplete: {path} is missing ({ex}). Install it again.') from ex


DEFAULT_IGNORE = _load_default_ignore()
# Scorciatoie di Google Drive (piccoli JSON che puntano a un documento online): escluse solo se lo sono.
DRIVE_SHORTCUT_SUFFIXES = ('.gdoc', '.gsheet', '.gslides', '.gdraw', '.gform', '.gmap', '.gsite',
                           '.gjam', '.gtable', '.gscript', '.gnote')
SHORTCUT_MAX_BYTES = 64 * 1024
GITIGNORE_MAX_BYTES = 1 << 20
RACY_NS = 2 * 10 ** 9  # un file cambiato da meno di 2 s rispetto alla lettura si rilegge sempre
_ICASE = os.name == 'nt' or sys.platform == 'darwin'  # file system di solito insensibile alle maiuscole
_NO_LINK = {errno.EPERM, errno.EXDEV, errno.EMLINK, errno.ENOSYS, getattr(errno, 'ENOTSUP', -1),
            getattr(errno, 'EOPNOTSUPP', -1), errno.EACCES, errno.EINVAL}
_UNSUPPORTED = {errno.EINVAL, errno.ENOSYS, getattr(errno, 'ENOTSUP', -1), getattr(errno, 'EOPNOTSUPP', -1)}
_AT_FDCWD = -100
_RENAME_NOREPLACE = 1  # Linux, renameat2
_RENAME_EXCL = 0x4  # macOS, renamex_np
_NOREPLACE = []  # [funzione o None]: la rinomina senza sostituzione del sistema, cercata una volta
DROP_SUFFIX = '.orchestrator-drop'  # nome privato di un file del motore da togliere (`_drop_name`)
TAKE_SUFFIX = '.orchestrator-take'  # nome privato di passaggio di un file appena spostato (`_move_aside`)
# V37 (X05): durante un aggiornamento lungo heartbeat e comando di arresto si servono a questo intervallo.
PULSE_SECONDS = 1
# Pulizia delle copie del motore per giro: oltre, prosegue al giro successivo (i comandi si leggono in mezzo).
CLEANUP_SLICE_SECONDS = 2
DROP_PREFIX = '.drop-'  # cartella privata di copie del motore da togliere (`_drop_copies`)


class NoAtomicRename(OSError):
    """Il disco o il sistema non offre una rinomina atomica che fallisca se la destinazione esiste."""


def _noreplace_call():
    if _NOREPLACE:
        return _NOREPLACE[0]
    fn = None
    try:
        import ctypes
        libc = ctypes.CDLL(None, use_errno=True)
        if sys.platform.startswith('linux'):
            try:
                f = libc.renameat2
                f.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
                f.restype = ctypes.c_int

                def fn(src, dst):
                    return f(_AT_FDCWD, src, _AT_FDCWD, dst, _RENAME_NOREPLACE)
            except AttributeError:  # libc senza renameat2 (glibc < 2.28): chiamata di sistema diretta
                nr = {'x86_64': 316, 'amd64': 316, 'aarch64': 276, 'arm64': 276,
                      'riscv64': 276}.get(platform.machine().lower())
                if nr is not None:
                    sc = libc.syscall
                    sc.restype = ctypes.c_long

                    def fn(src, dst):
                        return sc(ctypes.c_long(nr), ctypes.c_int(_AT_FDCWD), ctypes.c_char_p(src),
                                  ctypes.c_int(_AT_FDCWD), ctypes.c_char_p(dst), ctypes.c_uint(_RENAME_NOREPLACE))
        elif sys.platform == 'darwin':
            f = libc.renamex_np
            f.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
            f.restype = ctypes.c_int

            def fn(src, dst):
                return f(src, dst, _RENAME_EXCL)
    except (OSError, AttributeError, ImportError):
        fn = None
    _NOREPLACE.append(fn)
    return fn


def _rename_noreplace(src, dst):
    """V37: rinomina atomica che NON sostituisce mai. Se `dst` esiste solleva FileExistsError nella stessa
    operazione del sistema: nessuna finestra fra controllo e rinomina. Windows: `os.rename` (MoveFileEx
    senza sostituzione). Linux: renameat2(RENAME_NOREPLACE). macOS: renamex_np(RENAME_EXCL). Dove il disco
    non la ammette solleva NoAtomicRename e il chiamante sceglie una via che non sostituisce."""
    if os.name == 'nt':
        os.rename(src, dst)
        return
    fn = _noreplace_call()
    if fn is None:
        raise NoAtomicRename(errno.ENOSYS, 'rename without replacing is not available here', str(src))
    import ctypes
    if fn(os.fsencode(src), os.fsencode(dst)) != 0:
        e = ctypes.get_errno()
        if e in _UNSUPPORTED:
            raise NoAtomicRename(e, os.strerror(e), str(src))
        raise OSError(e, os.strerror(e), str(src), None, str(dst))


def _move_aside(src, dst):
    """Sposta un file DELL'UTENTE (`src`, nella cartella di progetto) in un percorso nuovo `dst` dentro
    una cartella del motore (`<copia>/old/`, `discarded/`), con una sola `os.rename`.

    La rinomina è atomica: il file spostato è esattamente quello presente in quell'istante e un
    salvataggio successivo (anche con file temporaneo e rinomina) crea un file nuovo al suo posto, che
    resta all'utente. Mai collegamento+rimozione né copia+rimozione su un file dell'utente: fra le due
    operazioni un salvataggio andrebbe perso. Se la rinomina non riesce (disco che non la ammette,
    file in uso) il file resta dov'è e l'errore risale al chiamante.
    V37: neanche la destinazione si sostituisce mai. Su Windows `os.rename` rifiuta da sé. Altrove il file
    passa da un nome casuale nella stessa cartella di `dst`, che nessun altro può conoscere, e da lì a `dst`
    con la rinomina che il sistema rifiuta se il nome è occupato; in quel caso torna al suo posto (o resta
    al nome casuale, che la pulizia conserva) e si solleva FileExistsError. Solo dove il disco non offre
    quella rinomina si controlla e poi si rinomina, verso un nome nuovo di una cartella del motore.
    """
    src, dst = str(src), str(dst)
    if os.name == 'nt':
        os.rename(src, dst)
        return
    if os.path.lexists(dst):
        raise FileExistsError(errno.EEXIST, 'File exists', dst)
    private = os.path.join(os.path.dirname(dst), f'.{secrets.token_hex(8)}{TAKE_SUFFIX}')
    os.rename(src, private)
    try:
        try:
            _rename_noreplace(private, dst)
        except NoAtomicRename:
            if os.path.lexists(dst):
                raise FileExistsError(errno.EEXIST, 'File exists', dst)
            os.rename(private, dst)
    except OSError:
        try:
            _rename_noreplace(private, src)
        except OSError:
            pass  # il posto è di nuovo occupato: il file resta, al nome casuale, nella cartella del motore
        raise


def _drop_name(path, check, near=None):
    """V37: toglie un nome del MOTORE senza mai cancellare il file di un altro.

    Il nome non si cancella mai direttamente. Il file si rinomina prima (atomico rispetto alla sorgente) in
    un nome nuovo e casuale accanto a `near` (cartella del motore; predefinito: accanto a `path`), poi si
    controlla QUEL file con `check(percorso privato)` e solo allora si cancella il nome privato, che nessun
    altro programma conosce. Un file arrivato al posto di `path` prima della rinomina viene preso e
    controllato (non passa: si conserva); uno arrivato dopo resta a `path`, mai toccato.
    Restituisce None se tolto (o già assente), altrimenti il percorso privato del file da conservare.
    Se la cancellazione non riesce il file torna, se possibile, al suo nome e l'errore risale."""
    path = str(path)
    label = os.path.basename(path)
    if len(os.fsencode(label)) > 200:
        label = 'file'  # il nome privato resterebbe oltre il limite del file system (255)
    tmp = os.path.join(os.path.dirname(str(near or path)), f'{label}.{secrets.token_hex(4)}{DROP_SUFFIX}')
    try:
        _move_aside(path, tmp)
    except FileNotFoundError:
        return None
    try:
        ok = check(tmp)
    except OSError:
        ok = False
    if not ok:
        return tmp
    try:
        os.unlink(tmp)
    except OSError:
        try:
            _rename_noreplace(tmp, path)  # si riprova dopo, dal nome registrato; mai sopra un file arrivato ora
        except OSError:
            pass
        raise
    return None


def _same_file(path, before):
    """`path` è un altro nome dello stesso file di `before` (lstat) e quel file ha ancora un altro nome."""
    s = os.lstat(path)
    return (s.st_dev, s.st_ino) == (before.st_dev, before.st_ino) and s.st_nlink > 1


def _copy_new(src, dst):
    """Copia in un file nuovo (creazione esclusiva, mai sopra un file esistente); restituisce l'impronta.
    Se la copia fallisce a metà, il file troncato si toglie solo se contiene ancora soltanto byte iniziali
    di `src`, passando da un nome privato accanto a `src` (`_drop_name`)."""
    mine = []
    try:
        return _copy_exclusive(src, dst, created=lambda: mine.append(True))
    except OSError:
        if mine:
            try:
                _drop_name(dst, lambda t: _prefix_hash(t, src) is not None, near=src)
            except OSError:
                pass  # conta l'errore della copia
        raise


def _replace(src, dst):
    """Sposta un file DEL MOTORE `src` in `dst` SENZA mai rimpiazzare: se `dst` esiste solleva
    FileExistsError. Per spostare un file dell'utente si usa `_move_aside`.

    Unico punto di pubblicazione (i test simulano qui uno spegnimento o un salvataggio concorrente).
    V37: rinomina atomica senza sostituzione (`_rename_noreplace`). Dove il disco non la offre: collegamento
    fisico (atomico, fallisce se `dst` esiste) e rimozione del nome sorgente con `_drop_name`, solo se è
    ancora lo stesso file; senza collegamenti, copia in creazione esclusiva e rimozione della sorgente solo
    se ha ancora i byte copiati. Mai un controllo
    seguito da una rinomina che sostituisce. Le cartelle (solo nell'istanza): una rinomina può al più
    sostituire una cartella vuota. Restituisce None, o il percorso privato di una sorgente cambiata.
    """
    if os.path.isdir(src) and not os.path.islink(src):
        try:
            _rename_noreplace(src, dst)
        except NoAtomicRename:
            _move_aside(src, dst)
        return None
    try:
        _rename_noreplace(src, dst)
        return None
    except NoAtomicRename:
        pass
    before = os.lstat(src)
    try:
        os.link(src, dst, follow_symlinks=False)
    except FileExistsError:
        raise
    except OSError as err:
        if err.errno not in _NO_LINK:
            raise
        made = _copy_new(src, dst)
        return _drop_name(src, lambda t: file_hash(t) == made)
    return _drop_name(src, lambda t: _same_file(t, before))


def _restore(src, dst):
    """Riporta in `dst` (cartella visibile) un file che può essere dell'utente, SENZA mai rimpiazzare e
    senza copiarlo: resta lo stesso file, anche per chi lo tiene aperto. FileExistsError se `dst` esiste.
    Rinomina atomica senza sostituzione; altrimenti collegamento fisico e rimozione del nome sorgente con
    `_drop_name`. Senza nessuna delle due solleva NoAtomicRename (V37, X01): il chiamante conserva il file;
    mai un controllo seguito da una rinomina che sostituisce.
    Restituisce None, o il percorso privato di una sorgente cambiata nel frattempo."""
    try:
        _rename_noreplace(src, dst)
        return None
    except NoAtomicRename:
        pass
    before = os.lstat(src)
    try:
        os.link(src, dst, follow_symlinks=False)
    except FileExistsError:
        raise
    except OSError as err:
        if err.errno not in _NO_LINK:
            raise
        raise NoAtomicRename(err.errno, 'neither rename without replacing nor hard links are available', str(src))
    return _drop_name(src, lambda t: _same_file(t, before))


def _relocate(src, dst):
    """Sposta un file che può appartenere all'utente (`src`, in una cartella del motore) in un percorso nuovo
    `dst` di una cartella del motore SENZA copiarlo e senza mai rimpiazzare: resta lo stesso file, quindi un
    programma che lo tiene aperto continua a scrivere nel file conservato. V37: mai collegamento+rimozione
    (la rimozione per nome può togliere un file arrivato nel frattempo, X02). Rinomina atomica senza
    sostituzione; dove manca, `_move_aside` (nome nuovo in una cartella del motore). Anche cartelle."""
    try:
        _rename_noreplace(src, dst)
    except NoAtomicRename:
        _move_aside(src, dst)


class StaleCopy(OSError):
    """La copia preparata non ha più l'impronta della versione approvata (V24, X05): non si pubblica."""


def _copy_exclusive(src, dst, created=None):
    """Copia in un file creato in esclusiva (mai sopra un file esistente); restituisce l'impronta.
    `created()` è chiamata appena il file esiste ed è del motore, prima di scriverci (V24, X04)."""
    h = hashlib.sha256()
    with open(src, 'rb') as fi, open(dst, 'xb') as fo:
        if created is not None:
            created()
        for chunk in iter(lambda: fi.read(1 << 20), b''):
            h.update(chunk)
            fo.write(chunk)
        fo.flush()
        os.fsync(fo.fileno())
    try:
        shutil.copymode(src, dst)
    except OSError:
        pass
    return h.hexdigest()


def _prefix_hash(path, source):
    """Impronta di `path` se contiene solo byte iniziali di `source` (copia del motore, anche interrotta a
    metà); None se contiene altro."""
    if os.path.islink(path) or not os.path.isfile(path):
        return None
    h = hashlib.sha256()
    with open(path, 'rb') as f, open(source, 'rb') as src:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            if src.read(len(chunk)) != chunk:
                return None
            h.update(chunk)
    return h.hexdigest()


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
    days = st.get('backup_days', DEFAULT_BACKUP_DAYS)
    if type(days) not in (int, float) or not 0 <= days < float('inf'):
        errors.append('storage.backup_days: use a number of days, 0 or more (default 30)')
    if type(st.get('backup', True)) is not bool:
        errors.append('storage.backup: use true or false (default true; false deletes the history backups)')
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


def git_identity(who):
    """Identità tecnica di un commit fatto per conto di una persona: il suo ID come nome, l'indirizzo
    impersonale del motore come email (mai uno costruito dal nome)."""
    return {'name': str(who), 'email': GIT_EMAIL}


# ------------------------------------------------------------------ Google Drive per desktop
def _present_letters():
    """Lettere di unità presenti, dall'elenco di Windows: nessun disco viene toccato."""
    if os.name != 'nt':
        return ''
    import ctypes
    mask = ctypes.windll.kernel32.GetLogicalDrives()
    return ''.join(c for i, c in enumerate(string.ascii_uppercase) if mask >> i & 1)


def _drive_type(letter):
    import ctypes
    return ctypes.windll.kernel32.GetDriveTypeW(f'{letter}:\\')


def _finished(thread, seconds):
    """Attende la ricerca in un posto al più `seconds` (i test simulano qui un disco che non risponde)."""
    thread.join(seconds)
    return not thread.is_alive()


def _probe_all(probes, timeout):
    """Esegue insieme le ricerche `(nome, funzione)`; restituisce i risultati, nello stesso ordine, di quelle
    finite entro `timeout` secondi in tutto. Un disco che non risponde non ferma né nasconde gli altri."""
    def run(fn, out):
        try:
            out.append(fn())
        except Exception:
            pass  # posto illeggibile: come se Google Drive non ci fosse
    started = []
    for name, fn in probes:
        out = []
        t = threading.Thread(target=run, args=(fn, out), name=f'find-drive {name}', daemon=True)
        t.start()
        started.append((t, out))
    end = time.monotonic() + timeout
    return [out[0] for t, out in started if _finished(t, max(0.0, end - time.monotonic())) and out]


def detect_google_drive(system=None, env=None, home=None, drive_letters=None, is_dir=None, listdir=None,
                        drive_type=None, timeout=DETECT_SECONDS):
    """Cartelle «My Drive» di Google Drive per desktop. Tutto iniettabile per i test.

    Windows: lettere di unità (`G:\\My Drive`, `G:\\Il mio Drive`) e cartelle in %USERPROFILE%;
    macOS: `~/Library/CloudStorage/GoogleDrive-*/My Drive`; Linux: nessun client ufficiale.
    V30 (V4UX-25): solo lettere presenti e dischi locali; mai unità rimovibili, ottiche o di rete, che
    possono essere lente o chiedere un disco. Tutta la ricerca dura al più `timeout` secondi.
    """
    system = system or platform.system()
    env = os.environ if env is None else env
    is_dir = is_dir or os.path.isdir
    listdir = listdir or os.listdir
    if system == 'Windows':
        if drive_type is None:
            drive_type = _drive_type if drive_letters is None else (lambda letter: DRIVE_FIXED)

        def on_letter(letter):
            if drive_type(letter) != DRIVE_FIXED:
                return []
            return [c for c in (f'{letter}:\\{name}' for name in DRIVE_NAMES) if is_dir(c)]

        def in_profile():
            parts = [('Google Drive', n) for n in DRIVE_NAMES] + [(n,) for n in DRIVE_NAMES] + [('Google Drive',)]
            return [c for c in (ntpath.join(env['USERPROFILE'], *p) for p in parts) if is_dir(c)]
        probes = [(letter, lambda letter=letter: on_letter(letter))
                  for letter in (_present_letters() if drive_letters is None else drive_letters)]
        if env.get('USERPROFILE'):
            probes.append(('profile', in_profile))
    elif system == 'Darwin':
        cloud = os.path.join(str(home) if home is not None else str(Path.home()), 'Library', 'CloudStorage')

        def in_cloud():
            if not is_dir(cloud):
                return []
            return [c for entry in sorted(listdir(cloud)) if entry.startswith('GoogleDrive-')
                    for c in (os.path.join(cloud, entry, name) for name in DRIVE_NAMES) if is_dir(c)]
        probes = [('cloud', in_cloud)]
    else:
        return []
    found = []
    for candidates in _probe_all(probes, timeout):
        for c in candidates:
            if not any(c.lower().startswith(f.lower()) for f in found):
                found.append(c)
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


def _rules(lines, icase=_ICASE, base=''):
    """Regole (regex, negazione, solo cartelle, origine). `base` è la cartella del `.gitignore`
    (`''` in cima, altrimenti `sotto/cartella/`): i modelli valgono solo sotto di essa, relativi a essa."""
    return [(*r, base) for r in (parse_ignore_line(x, icase) for x in lines) if r]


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

    Fissi e non annullabili: `.git`, nomi riservati `.orchestrator-*` in cima alla cartella, segreti,
    istanza dentro la cartella. Poi i predefiniti (`DEFAULT_IGNORE`), i `.gitignore` (`sources`:
    coppie (cartella, righe), dalla cima verso il basso; ogni modello vale relativo alla sua cartella)
    e infine i modelli aggiuntivi (`patterns`, relativi alla cima): decide l'ultimo modello che
    corrisponde; un file dentro una cartella esclusa è escluso.
    Le scorciatoie di Google Drive sono escluse in base al contenuto (`shortcut`).
    """

    def __init__(self, patterns=(), extra=(), sources=()):
        self.extra = tuple(extra)
        self.patterns = tuple(patterns)
        self.sources = tuple((_base(b), tuple(lines)) for b, lines in sources)
        self.rules = list(_DEFAULT_RULES)
        for base, lines in sorted(self.sources, key=lambda s: s[0].count('/')):  # stabile: cima prima
            self.rules += _rules(lines, base=base)
        self.rules += _rules(self.patterns)

    def fixed(self, rel):
        parts = PurePosixPath(rel).parts
        if not parts:
            return True
        low = [p.lower() for p in parts]
        if '.git' in low or low[0] in (BACKUP_DIR, UPDATE_DIR) or low[0].startswith(RESERVED_PREFIX):
            return True
        name = low[-1]
        if name == '.env' or name.startswith('.env.') or name.endswith(('.pem', '.key')):
            return True
        return any(rel == x or rel.startswith(x + '/') for x in self.extra)

    def _match(self, rel, is_dir):
        hit = False
        folded = None
        for rx, neg, dir_only, base in self.rules:
            if dir_only and not is_dir:
                continue
            sub = rel
            if base:
                if _ICASE:
                    folded = folded or rel.casefold()
                    if not folded.startswith(base.casefold()):
                        continue
                elif not rel.startswith(base):
                    continue
                sub = rel[len(base):]
            if rx.match(sub):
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


def _base(folder):
    folder = (folder or '').replace('\\', '/').strip('/')
    return folder + '/' if folder else ''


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


def scan(root, exclusions=None, cache=None, by_content=None, pulse=None):
    """Impronte dei file regolari della cartella (link simbolici ed esclusioni ignorati).

    `cache` (facoltativa) evita di rileggere i file con dimensione, date e inode invariati: un file di
    Drive solo online non viene scaricato a ogni controllo. Un file cambiato da meno di `RACY_NS`
    rispetto alla lettura non entra nella cache e viene sempre riletto (stessa regola di Git).
    `by_content` (insieme facoltativo) riceve i percorsi presenti ma esclusi per il contenuto
    (scorciatoie di Google Drive): non sono assenti, quindi non sono cancellazioni (V19).
    `pulse` (facoltativa) è chiamata prima di ogni file (V37, X05).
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
            if pulse is not None:
                pulse()
            h = _cached_hash(full, cache, seen)
            if h in (None, OTHER):
                continue
            if rel.lower().endswith(DRIVE_SHORTCUT_SUFFIXES):
                try:
                    if os.path.getsize(full) <= SHORTCUT_MAX_BYTES and ex.shortcut(rel, _read(full)):
                        if by_content is not None:
                            by_content.add(rel)
                        continue
                except OSError:
                    if by_content is not None:
                        by_content.add(rel)  # illeggibile ora: mai trattato come cancellato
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
    """Solo per cartelle dell'istanza (`tmp/storage`), mai nella cartella di progetto (V19)."""
    p = _fs(path)
    if os.path.lexists(p):
        if os.name == 'nt':  # Git crea i suoi file in sola lettura: Windows non li cancella così
            for dirpath, _, names in os.walk(p):
                for name in names:
                    os.chmod(os.path.join(dirpath, name), stat.S_IWRITE)
        shutil.rmtree(p, ignore_errors=False)


def _hash_bytes(data):
    return hashlib.sha256(data).hexdigest()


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


# ------------------------------------------------------------------ storia senza alcuni file (V30)
_C_ESCAPES = {b'a': b'\a', b'b': b'\b', b't': b'\t', b'n': b'\n', b'v': b'\v', b'f': b'\f', b'r': b'\r'}


def _unquote(raw):
    """Percorso come scritto da `git fast-export`: tra virgolette, con sequenze C, se ha caratteri speciali."""
    if not raw.startswith(b'"'):
        return raw
    return re.sub(rb'\\([0-7]{3}|.)', lambda m: bytes([int(m[1], 8)]) if len(m[1]) == 3
                  else _C_ESCAPES.get(m[1], m[1]), raw[1:-1], flags=re.S)


def _filter_stream(src, dst, dropped):
    """Copia un flusso di `git fast-export` senza le righe dei file per cui `dropped(commit, percorso)`."""
    commit = None
    for line in iter(src.readline, b''):
        if line.startswith(b'original-oid '):
            commit = line.split()[1].decode('ascii')
            continue
        if line.startswith((b'M ', b'D ')):
            raw = line.rstrip(b'\n').split(b' ', 3 if line.startswith(b'M ') else 1)[-1]
            if dropped(commit, _unquote(raw).decode('utf-8', 'replace')):
                continue
        dst.write(line)
        if line.startswith(b'data '):  # contenuto (messaggio): mai interpretato
            left = int(line[5:])
            while left:
                chunk = src.read(min(left, 1 << 20))
                if not chunk:
                    raise StorageError('the project history could not be read completely')
                dst.write(chunk)
                left -= len(chunk)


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
        self._repo_ignore = {}  # commit -> [(cartella, righe)] dei .gitignore della storia
        self._ex = None  # esclusioni del giro in corso: le stesse per rilevare, preparare, applicare
        self._snap = {}  # impronte dei percorsi cambiati trovati dall'ultimo `changes` (None = assente)
        self._backup_retry_at = None  # dopo un errore del backup: prossimo tentativo (orologio del servizio)
        self._backup_error = None
        self._last_retention = None  # V30: ultimo controllo di ciò che i backup non devono contenere
        self._origin_ignore = (None, ())  # (commit, `.gitignore` della storia letti dall'origine)
        self._unsettled = None  # parziale creato da questo processo e fallito prima di registrarne l'impronta
        self._last_previous = None  # ultimo controllo delle versioni precedenti
        self._previous_hashes = {}  # stesso prefiltro di `_hashes`, per le versioni precedenti
        self._pulsed = None  # ultimo `_pulse`; None fuori da `sync`
        self._slice_until = None  # fine del tempo di pulizia di questo giro
        self._previous_errors = {}  # percorso -> ultimo errore segnalato (un avviso, non uno per giro)
        self._refreshed = set()  # copie preparate già rifatte dal commit in questo processo (una volta sola)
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
        """Insieme unico di esclusioni: predefiniti, `.gitignore` della storia (al commit dato) e della
        cartella, in cima e nelle sottocartelle, `storage.ignore`. Lo stesso oggetto serve a rilevare,
        importare e aggiornare."""
        sources = list(self._repo_gitignore(commit)) if commit else []
        patterns = list(self.cfg.get('ignore') or [])
        extra = self.extra_excluded()
        sources += self._folder_gitignore(sources, patterns, extra)
        return Exclusions(patterns, extra, sources)

    def _folder_gitignore(self, sources, patterns, extra):
        """I `.gitignore` della cartella (cima e sottocartelle). Non si entra nelle cartelle escluse."""
        found = []
        base = _fs(self.project_dir)
        if not os.path.isdir(base):
            return found
        prune = None
        for dirpath, dirnames, filenames in os.walk(base):
            rel_dir = os.path.relpath(dirpath, base)
            rel_dir = '' if rel_dir == '.' else _key(rel_dir) + '/'
            if '.gitignore' in filenames:
                lines = _read_gitignore(os.path.join(dirpath, '.gitignore'))
                if lines is not None:
                    found.append((rel_dir, lines))
                    prune = None
            if prune is None:
                prune = Exclusions(patterns, extra, sources + found)
            dirnames[:] = [d for d in dirnames if not os.path.islink(os.path.join(dirpath, d))
                           and not prune.excluded(rel_dir + _key(d), True, parents=False)]
        return found

    def _repo_gitignore(self, commit):
        if commit not in self._repo_ignore:
            d = self.ctx.pipeline.integration_dir(self.rid, self.branch)
            out = self._gitignore_at(self.ctx.pipeline.git('_integration'), d, commit) if d.exists() else []
            self._repo_ignore = {commit: out}  # solo l'ultimo: la testa cambia raramente
        return self._repo_ignore[commit]

    @staticmethod
    def _gitignore_at(g, d, commit, *opts, check=False):
        out = []
        r = g._run_result(d, *opts, 'ls-tree', '-r', '-z', '--name-only', commit, check=check)
        if r.returncode == 0 and not r.timed_out:
            for name in r.stdout.split('\0'):
                if name != '.gitignore' and not name.endswith('/.gitignore'):
                    continue
                folder = name[:-len('.gitignore')]
                if folder and _DEFAULT_EXCLUSIONS.fixed(folder.rstrip('/')):
                    continue
                s = g._run_result(d, *opts, 'show', f'{commit}:{name}', check=check)
                if s.returncode == 0 and not s.timed_out:
                    out.append((_key(folder), s.stdout.splitlines()))
        return out

    def scan(self, ex, by_content=None):
        return scan(self.project_dir, ex, self._hashes, by_content, self._pulse)

    def _pulse(self):
        """V37 (X05): fra un file e l'altro di un'operazione lunga, al più ogni PULSE_SECONDS, aggiorna
        l'heartbeat ed esegue un eventuale comando di arresto. Solo l'arresto: gli altri comandi possono
        cambiare lo stato della cartella e si leggono fra due giri."""
        now = self.ctx.clock.monotonic()
        if self._pulsed is None or now - self._pulsed < PULSE_SECONDS:
            return
        self._pulsed = now
        self.ctx.heartbeat()
        try:
            self.ctx.process_control(only_stop=True)
        except OSError:
            pass  # l'esito non si scrive ora: il comando resta in attesa e si riprende al giro normale

    def _slice_over(self):
        """La pulizia si ferma qui e prosegue al giro successivo (o al prossimo avvio, se c'è un arresto)."""
        return self.ctx.stopping or (self._slice_until is not None
                                     and self.ctx.clock.monotonic() >= self._slice_until)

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
            _rmtree(self.work)  # residui di un'operazione interrotta: cartella dell'istanza, solo file del motore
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
            st.update(exported={'commit': None, 'files': {}}, changes=None, decision=None, stagings={},
                      previous=[])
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
        ex = self.exclusions()
        for rel in sorted(scan(self.project_dir, ex)):
            data = _read(self.project_dir / rel)
            if ex.shortcut(rel, data):
                continue  # diventato una scorciatoia dopo l'elenco: mai nella storia
            files[rel] = _hash_bytes(data)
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
        if self.origin.is_dir() and not any(self.origin.iterdir()):
            self.origin.rmdir()  # cartella vuota lasciata da un tentativo precedente (dentro l'istanza)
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
        self._pulsed = self.ctx.clock.monotonic()
        self._slice_until = None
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
            self._ex = self._pulsed = None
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
        self._check_previous(st)
        if (st.get('journal') or {}).get('op') == 'export':
            self._apply(st, recovered=True)
            st = self.load()
        self._cleanup_stagings(st)
        # Il backup si recupera da sé, indipendentemente da aggiornamenti, domande e scelte (V19).
        self._backup_if_due()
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
        name, new = self._stage(d, target, ex, st)
        changes = self.changes(st, new)
        if changes:
            self._cleanup_stage(st, name)
            self._ask(st, changes)
            return
        st['journal'] = {'op': 'export', 'commit': target, 'old': st['exported']['files'], 'new': new,
                         'staging': name, 'started': iso(self.ctx.clock.now())}
        st['stagings'][name]['old'] = st['exported']['files']
        self.save(st)
        self._apply(st, ex=ex)

    def changes(self, st, target_files=None):
        """Percorsi diversi dall'ultima esportazione (e, se data, dalla versione di destinazione).

        I file esclusi non contano mai: né quelli presenti nella cartella né quelli esportati in passato.
        Un file escluso per il contenuto (scorciatoia di Drive) è presente, non cancellato (V19).
        Le impronte trovate restano in `self._snap` (None = assente): la domanda le conserva."""
        ex = self._ex or self.exclusions(st['exported']['commit'])  # insieme del giro in corso
        old = ex.keep(st['exported']['files'])
        by_content = set()
        cur = self.scan(ex, by_content)
        out, snap = [], {}
        for rel in sorted(set(cur) | set(old)):
            if rel in by_content:
                continue
            h = cur.get(rel)
            if h != old.get(rel) and (target_files is None or h != target_files.get(rel)):
                out.append(rel)
                snap[rel] = h
        self._snap = snap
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
        `ork questions` e le notifiche mostrano solo l'inizio del testo.

        Con la domanda si conserva la fotografia completa dei percorsi e delle impronte mostrati: la
        risposta vale solo per quella (V19)."""
        fact, label, recommendation = {
            'changed': ('Files in the project folder were changed by hand. Nothing was overwritten.', 'Files',
                        'Choose 1 if you made these changes on purpose.'),
            'changed_again': ('Files in the project folder changed again after your answer, so nothing was done. '
                              'Nothing was overwritten. Please choose again.', 'Files',
                              'Choose 1 if you made these changes on purpose.'),
            'confirm': ('Orchestrator was updated after your answer and cannot tell whether these files are still '
                        'the ones you saw, so nothing was done. Nothing was overwritten. Please choose again.',
                        'Files', 'Choose 1 if you made these changes on purpose.'),
            'conflict': ('Your changes in the project folder could not be combined with the latest approved version: '
                         'both changed the same parts. Nothing was overwritten.', 'Files you changed',
                         'Choose 2 to continue with the approved version. A copy of your changes is kept, so you '
                         'can add them again afterwards.'),
            'link': ('Your changes could not be saved: the project has a link with the same name as one of your '
                     'folders. Nothing was overwritten. Rename that folder before choosing 1.', 'Files in that folder',
                     'Rename the folder that contains these files, then choose 1.'),
        }[reason]
        files = {p: self._snap[p] if p in self._snap else _present_hash(self.project_dir / p) for p in paths}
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
            # Stesso testo delle righe nella domanda: `ork questions` non le ripete.
            alternatives=CHOICE_LINES.split('\n'),
            recommendation=recommendation + ' Answer with the number or the word.',
            consequences='The project folder is not updated until you answer. Other work continues. '
                         f'With 2, a copy of your changes is kept in {BACKUP_DIR}/discarded.',
            category='technical')
        q['storage'] = self.rid
        self.ctx.questions.save()
        st['changes'] = {'question': q['id'], 'paths': paths[:500], 'files': files,
                         'since': iso(self.ctx.clock.now())}
        if reason == 'link':
            st['changes']['rename'] = list(shown)  # file da spostare con la cartella da rinominare
        self.save(st)
        if new:
            line = problem.replace('\n', ' ')
            self.ctx.log.warn('STORAGE', line, event='storage_changes', question=q['id'])
            self.ctx.notify('question', f"q:{q['id']}", f"{q['id']}: {line[:NOTICE_CHARS]}")
        return q

    # --- copia nella cartella
    @staticmethod
    def _members(tf, ex):
        for m in tf:
            rel = m.name
            if (not m.isreg() or rel.startswith('/') or '..' in PurePosixPath(rel).parts
                    or (os.name == 'nt' and ':' in rel)):
                continue
            rel = _key(rel)
            if not ex.excluded(rel):
                yield m, rel

    def _stage(self, d, commit, ex, st):
        """Copia completa della versione in una cartella univoca `.orchestrator-update-<codice>/new/`.

        La cartella è registrata nello stato con l'impronta di ogni file PRIMA di essere creata, ed è
        creata in esclusiva: una cartella omonima non creata dal motore non viene mai toccata. I file
        esclusi (stesso insieme del rilevamento) non vengono preparati, quindi mai scritti.
        Restituisce (nome della cartella, impronte)."""
        tar = self._archive(d, commit)
        files = {}
        with tarfile.open(tar, encoding='utf-8') as tf:
            for m, rel in self._members(tf, ex):
                data = tf.extractfile(m).read()
                if not ex.shortcut(rel, data):
                    files[rel] = _hash_bytes(data)
        self.require_folder()  # mai ricreare la cartella di progetto se nel frattempo è sparita
        name = f'{UPDATE_DIR}-{_token()}'
        st.setdefault('stagings', {})[name] = {'commit': commit, 'new': files, 'old': {}}
        self.save(st)
        try:
            os.mkdir(_fs(self.project_dir / name))
        except FileExistsError:
            st['stagings'].pop(name, None)
            self.save(st)
            raise StorageError(f'{name} already exists in the project folder and was not made by Orchestrator. '
                               'Nothing was removed. Orchestrator will try again with another name.')
        root = self.project_dir / name / 'new'
        with tarfile.open(tar, encoding='utf-8') as tf:
            for m, rel in self._members(tf, ex):
                if rel in files:
                    self._pulse()
                    try:
                        _write(root / rel, tf.extractfile(m).read(), m.mode & 0o111, exclusive=True)
                    except FileExistsError:
                        pass  # nomi che differiscono solo per maiuscole: quel file non si scrive (errore dopo)
        tar.unlink()
        return name, files

    def _archive(self, d, commit):
        g = self.ctx.pipeline.git('_integration')
        self.work.mkdir(parents=True, exist_ok=True)
        tar = self.work / 'export.tar'
        g.run(d, *GIT_OPTS, 'archive', '--format=tar', '-o', str(tar), commit)
        return tar

    def _refresh_stage(self, st, j, stage, ex):
        """Ripresa di un aggiornamento interrotto (V24 X05, V37): la copia preparata è rimasta nella cartella
        di progetto e qualcuno può averla modificata, o tenerla aperta e scriverci più tardi. Non si
        riusa MAI un file preparato prima dell'interruzione: `new/` e `pub/` si spostano interi (una
        rinomina ciascuna) in `stale-<codice>/` e ogni file non ancora pubblicato si scrive di nuovo dal
        commit, in un file nuovo. Alla pulizia le copie vecchie identiche a quella approvata si tolgono,
        le altre si conservano in `recovered/`."""
        for part in ('new', 'pub'):
            if os.path.lexists(_fs(stage / part)):
                _relocate(_fs(stage / part), _fs(stage / f'stale-{secrets.token_hex(4)}'))
        rewrite = {rel for rel, want in j['new'].items()
                   if not ex.excluded(rel) and file_hash(self.project_dir / rel) != want}
        if not rewrite:
            return
        d, _ = self.ctx.pipeline.ensure_integration(self.rid, self.branch)
        tar = self._archive(d, j['commit'])
        with tarfile.open(tar, encoding='utf-8') as tf:
            for m, rel in self._members(tf, ex):
                if rel in rewrite:
                    self._pulse()
                    data = tf.extractfile(m).read()
                    if _hash_bytes(data) != j['new'][rel]:
                        continue
                    try:
                        _write(stage / 'new' / rel, data, m.mode & 0o111, exclusive=True)
                    except FileExistsError:
                        pass  # comparso ora: non è del motore, la verifica prima della pubblicazione decide
        tar.unlink()

    def _apply(self, st, recovered=False, discard=None, ex=None):
        j = st['journal']
        ex = ex or self.exclusions(j['commit'])
        name = j.get('staging')
        fresh = False
        if recovered and name not in (st.get('stagings') or {}):
            fresh = True
            # Journal della V05 (cartella fissa) o copia non registrata: nuova copia univoca. La vecchia
            # cartella fissa perde solo i file identici a quelli preparati allora dal motore.
            d, _ = self.ctx.pipeline.ensure_integration(self.rid, self.branch)
            if not name:
                legacy = dict(j['new'])
                self._cleanup_dir(self.project_dir / UPDATE_DIR, lambda rel, h: h == legacy.get(rel))
            name, staged = self._stage(d, j['commit'], ex, st)
            j.update(new=staged, staging=name)
            st['stagings'][name]['old'] = j['old']
            self.save(st)
        self.require_folder()
        stage = self.project_dir / name
        if recovered and not fresh and name not in self._refreshed:
            # Una volta per copia e per processo: la minaccia (copia preparata prima di un'interruzione e
            # tenuta aperta) riguarda la ripresa. Nei ritentativi dello stesso processo (file occupato) si
            # riusa `new/`: `_claim` verifica l'impronta e la pubblicazione si ricontrolla subito dopo;
            # rifarla a ogni giro accumulerebbe copie complete `stale-*` nella cartella del progetto.
            self._refresh_stage(st, j, stage, ex)
            self._refreshed.add(name)
        old, new = j['old'], j['new']
        skipped = []
        failed = {}  # errori di scrittura del motore: non sono modifiche dell'utente
        for rel in sorted(set(new) | set(old)):
            if ex.excluded(rel):
                continue  # ora escluso: resta nella cartella com'è, mai scritto, spostato o cancellato
            self._pulse()
            try:
                if self._place(rel, old.get(rel), new.get(rel), stage) == 'skipped':
                    skipped.append(rel)  # modificato a mano durante l'aggiornamento: mai sovrascritto
            except PermissionError as err:
                raise StorageBusy(f'{rel}: {err}')
            except OSError as err:
                failed[rel] = err
        files = {k: v for k, v in new.items() if not ex.excluded(k)}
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
        self._cleanup_stage(st, name)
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
        self._backup_if_due()

    def _place(self, rel, prev, want, stage):
        """Porta un percorso dalla versione `prev` alla versione `want` (None = da togliere).

        Il file presente non viene mai sovrascritto né cancellato: si sposta atomicamente in
        `<copia>/old/` e si verificano i byte spostati davvero; se non sono quelli scritti dal motore
        (salvataggio arrivato un istante prima) tornano al loro posto. La nuova versione si pubblica
        senza mai rimpiazzare un file arrivato nel frattempo. Idempotente: un'interruzione in qualsiasi
        punto si riprende. Restituisce 'done' o 'skipped' (lasciato all'utente, nuova domanda dopo).

        V24 (X05): si pubblicano solo i byte approvati. La copia preparata si sposta prima in
        `<copia>/pub/` (un salvataggio successivo nel percorso `new/` crea un file nuovo, che resta fuori)
        e se ne verifica l'impronta; se è diversa non si pubblica (StaleCopy) e il file resta nella copia
        di lavoro, che lo conserva in `recovered/` alla pulizia."""
        dest = self.project_dir / rel
        parked = stage / 'old' / rel
        incoming = stage / 'new' / rel
        claimed = stage / 'pub' / rel
        moved = os.path.lexists(_fs(parked))
        if moved and file_hash(parked) != prev:
            self._put_back(parked, dest, rel)  # byte dell'utente presi da uno spostamento interrotto
            return 'skipped'
        cur = file_hash(dest)
        if want is not None and cur == want:
            return 'done'
        if moved and cur is not None:
            return 'skipped'  # dopo lo spostamento è arrivato un file nuovo: è dell'utente
        if not moved:
            if want is None and cur is None:
                return 'done'  # già tolto, anche dall'utente: niente da fare
            if cur != prev:
                return 'skipped'
            if cur is not None and self._shortcut_file(rel, dest):
                return 'done'  # scorciatoia di Drive: esclusa per contenuto, mai spostata
        if want is not None:
            staged = claimed if os.path.lexists(_fs(claimed)) else incoming
            if file_hash(staged) != want:
                # Prima di spostare il file dell'utente: la copia preparata non è quella approvata.
                if moved:
                    self._put_back(parked, dest, rel)
                raise StaleCopy(errno.EINVAL, 'the prepared copy is missing or is not the approved version',
                                str(staged))
        if not moved:
            if cur is not None:
                os.makedirs(os.path.dirname(_fs(parked)), exist_ok=True)
                try:
                    _move_aside(_fs(dest), _fs(parked))
                except FileNotFoundError:
                    return 'skipped'  # tolto a mano proprio ora
                if file_hash(parked) != prev or self._shortcut_file(rel, parked):
                    self._put_back(parked, dest, rel)  # salvato a mano proprio ora: vince l'utente
                    return 'skipped'
                moved = True
        if want is None:
            if moved:
                _remove_empty_parents(self.project_dir, rel)
            return 'done'
        try:
            os.makedirs(os.path.dirname(_fs(dest)), exist_ok=True)
            _replace(_fs(self._claim(incoming, claimed, want)), _fs(dest))
        except FileExistsError:
            return 'skipped'  # salvato a mano proprio ora: vince l'utente, la versione resta nella storia
        except OSError:
            if moved:
                self._put_back(parked, dest, rel)  # la cartella conserva la versione precedente
            raise
        if file_hash(dest) != want:
            # Scritto fra l'ultima verifica e ora (anche da chi teneva aperta la copia): domanda al giro dopo.
            return 'skipped'
        return 'done'

    @staticmethod
    def _claim(incoming, claimed, want):
        """La copia da pubblicare, spostata in `pub/` e verificata subito prima della pubblicazione."""
        if not os.path.lexists(_fs(claimed)):
            if not os.path.lexists(_fs(incoming)):
                raise FileNotFoundError(errno.ENOENT, 'the prepared copy is missing', str(incoming))
            os.makedirs(os.path.dirname(_fs(claimed)), exist_ok=True)
            _move_aside(_fs(incoming), _fs(claimed))
        if file_hash(claimed) != want:
            raise StaleCopy(errno.EINVAL, 'the prepared copy is not the approved version', str(claimed))
        return claimed

    @staticmethod
    def _shortcut_file(rel, path):
        if not rel.lower().endswith(DRIVE_SHORTCUT_SUFFIXES):
            return False
        try:
            return os.path.getsize(_fs(path)) <= SHORTCUT_MAX_BYTES and is_drive_shortcut(rel, _read(path))
        except OSError:
            return False

    def _put_back(self, src, dest, rel):
        """Riporta al suo posto un file spostato dal motore, senza rimpiazzare nulla e senza spostarne
        un'altra copia (`_restore`: è lo stesso file, anche per chi lo tiene aperto). Se il posto è occupato
        (un salvataggio arrivato nel frattempo) lo conserva in `.orchestrator-backup/recovered/`.
        V37 (X01): dove il disco non offre né la rinomina senza sostituzione né i collegamenti fisici, al
        suo posto va una copia in un file nuovo (mai sopra un file esistente) e l'originale si conserva in
        `recovered/`: entrambe le versioni restano. Se lo spostamento non riesce il file resta nella
        cartella di lavoro registrata e il giro successivo lo riprende (mai cancellato)."""
        try:
            os.makedirs(os.path.dirname(_fs(dest)), exist_ok=True)
            left = _restore(_fs(src), _fs(dest))
        except FileExistsError:
            self._keep(src, rel)
            return
        except NoAtomicRename:
            try:
                _copy_new(_fs(src), _fs(dest))
            except FileExistsError:
                pass  # salvato proprio ora: resta quello, l'originale si conserva
            self._keep(src, rel)
            return
        if left:
            self._keep(left, rel)  # arrivato al posto del nome di lavoro: conservato

    def _keep(self, src, rel):
        """Conserva (mai cancella) un file trovato dove il motore non se lo aspettava."""
        dst = self._set_aside(src, rel, RECOVERED_DIR)
        self.ctx.log.warn('STORAGE', f'{rel} was kept in {dst}', event='storage_kept', path=str(dst))
        return dst

    def _set_aside(self, src, rel, folder, date=None):
        """Sposta in `.orchestrator-backup/<folder>/<data>/<rel>`: stesso file, mai copiato né rimpiazzato."""
        base = self.backup_dir / folder / (date or stamp(self.ctx.clock.now()))
        for attempt in range(2):
            dst = (base if not attempt else base.with_name(f'{base.name}-{secrets.token_hex(3)}')) / rel
            try:
                os.makedirs(os.path.dirname(_fs(dst)), exist_ok=True)
                _relocate(_fs(src), _fs(dst))
            except FileExistsError:
                continue
            return dst
        raise StorageError(f'{rel} could not be kept aside; it was left where it is ({src})')

    def _watch_previous(self, st, root, files):
        """V24 (X01): le versioni precedenti spostate fuori dalla cartella sono gli stessi file dell'utente e
        un programma può averne uno ancora aperto e scriverci: non si cancellano mai, restano in
        `.orchestrator-backup/previous/<cartella>/` e si ricontrollano (`_check_previous`). V37: una sola voce
        per aggiornamento ({percorso: impronta}), non una per file."""
        st.setdefault('previous', []).append({'dir': str(root), 'files': files,
                                              'until': self.ctx.clock.now() + PREVIOUS_WATCH_SECONDS})

    @staticmethod
    def _previous_entry(item):
        """Voce del primo giro di V24 (un file per voce) nella forma attuale."""
        rel = item['rel']
        root = Path(item['path']).parents[len(PurePosixPath(rel).parts) - 1]
        out = {'dir': str(root), 'files': {rel: item.get('sha256')}}
        if 'until' in item:
            out['until'] = item['until']
        return out

    def _check_previous(self, st):
        """Versioni precedenti scritte dopo lo spostamento da un programma che le teneva aperte: passano in
        `recovered/` con un avviso. Controllo ogni `scan_seconds`, per PREVIOUS_WATCH_SECONDS. Un file si
        toglie dall'elenco solo dopo un controllo riuscito: se non si legge o non si sposta si riprova.
        Lo stato si salva solo se l'elenco cambia."""
        items = st.get('previous')
        now = self.ctx.clock.now()
        if not items or (self._last_previous is not None
                         and now - self._last_previous < self.cfg.get('scan_seconds', DEFAULT_SCAN_SECONDS)):
            return
        self._last_previous = now
        left, dirty = [], False
        for item in items:
            if 'files' not in item:
                item, dirty = self._previous_entry(item), True
            if 'until' not in item:  # voce senza scadenza: il periodo parte ora
                item['until'] = now + PREVIOUS_WATCH_SECONDS
                dirty = True
            files = item['files']
            for rel in sorted(files):
                self._pulse()
                path = _fs(Path(item['dir']).joinpath(*PurePosixPath(rel).parts))
                try:
                    h = _cached_hash(path, self._previous_hashes, set())
                    if h not in (None, OTHER, files[rel]):
                        self._keep(path, rel)  # salvato da un programma che lo teneva aperto
                        h = None
                except (OSError, StorageError) as err:
                    if self._previous_errors.get(path) != str(err):
                        self._previous_errors[path] = str(err)
                        self.ctx.log.warn('STORAGE', f'{rel}: {err}', event='storage_busy')
                    continue
                self._previous_errors.pop(path, None)
                if h in (None, OTHER) or now >= item['until']:
                    del files[rel]
                    self._previous_hashes.pop(path, None)
                    dirty = True
            if files:
                left.append(item)
        if dirty or len(left) != len(items):
            st['previous'] = left
            self.save(st)

    def _cleanup_dir(self, root, known):
        """Cartella fissa della V05 (`.orchestrator-update/`): si tolgono solo i file che `known(percorso,
        impronta)` riconosce come preparati allora dal motore, passando da un nome privato (`_drop_name`);
        tutto il resto resta dov'è. Le cartelle si tolgono solo se vuote."""
        base = _fs(root)
        if os.path.islink(base) or not os.path.isdir(base):
            return
        for dirpath, dirnames, filenames in os.walk(base, topdown=False):
            for f in filenames:
                full = os.path.join(dirpath, f)
                rel = _key(os.path.relpath(full, base))
                try:
                    h = file_hash(full)
                    if h in (None, OTHER) or not known(rel, h):
                        continue
                    left = _drop_name(full, lambda t, h=h: file_hash(t) == h)
                    if left:
                        self._keep(left, f'{root.name}/{rel}')  # cambiato proprio ora: conservato
                except (OSError, StorageError) as err:
                    self.ctx.log.warn('STORAGE', f'{root.name}/{rel}: {err}', event='storage_busy')
            for dname in dirnames:
                try:
                    os.rmdir(os.path.join(dirpath, dname))
                except OSError:
                    pass
        try:
            os.rmdir(base)
        except OSError:
            pass

    def _cleanup_stage(self, st, name):
        """Svuota una cartella di lavoro registrata (V37). Nessun salvataggio dello stato per file.

        1. `old/` (versioni precedenti dell'utente, mai cancellate) si sposta INTERA con una sola rinomina
           atomica in `.orchestrator-backup/previous/<data>-<codice>/`; il nome si registra prima.
        2. Le copie del motore (`new/`, `pub/`, `stale-*/`) si spostano intere in un nome privato
           (`.drop-<codice>`); lì si toglie solo ciò che ha ancora l'impronta preparata, il resto si
           conserva in `recovered/`.
        Lo stato si salva una volta prima dello spostamento di `old/` e una alla fine."""
        rec = (st.get('stagings') or {}).get(name)
        if rec is None:
            return
        stage = self.project_dir / name
        base = _fs(stage)
        dirty = False
        if self._slice_until is None:
            self._slice_until = self.ctx.clock.monotonic() + CLEANUP_SLICE_SECONDS
        if os.path.isdir(base) and not os.path.islink(base):
            self._previous_aside(st, rec, stage)
            for part in sorted(os.listdir(base)):
                if part != 'old':
                    self._drop_copies(stage, part, rec.get('new') or {})
            try:
                os.rmdir(base)
            except OSError:
                pass
        if rec.get('previous') and not rec.get('watched') and not os.path.lexists(_fs(stage / 'old')):
            dirty = self._register_previous(st, rec)
        if not os.path.lexists(base):
            st['stagings'].pop(name, None)
            dirty = True
        if dirty:
            self.save(st)

    def _previous_aside(self, st, rec, stage):
        """`<copia>/old/` → `previous/<nome registrato>`, una rinomina senza sostituzione."""
        src = stage / 'old'
        if not os.path.lexists(_fs(src)):
            return
        if os.path.islink(_fs(src)) or not os.path.isdir(_fs(src)):
            try:
                self._keep(src, f'{stage.name}/old')  # non creato dal motore: conservato com'è
            except (OSError, StorageError) as err:
                self.ctx.log.warn('STORAGE', f'{stage.name}/old: {err}', event='storage_busy')
            return
        for _ in range(2):
            if not rec.get('previous'):
                rec['previous'] = f'{stamp(self.ctx.clock.now())}-{secrets.token_hex(3)}'
                rec.pop('watched', None)
                self.save(st)  # prima di spostare: una pulizia interrotta ritrova la cartella
            dst = self.backup_dir / PREVIOUS_DIR / rec['previous']
            try:
                _mkdirs(dst.parent)
                _relocate(_fs(src), _fs(dst))
                return
            except FileExistsError:
                rec['previous'] = None  # nome occupato da altro: mai toccato, se ne sceglie un altro
            except OSError as err:  # in uso (Windows): resta in old/, si riprova al giro dopo
                self.ctx.log.warn('STORAGE', f'{stage.name}/old: {err}', event='storage_busy')
                return

    def _register_previous(self, st, rec):
        """Elenco delle versioni precedenti spostate (una voce per aggiornamento). Un file che non è la
        versione esportata (o quella nuova) non è una versione precedente: si conserva in `recovered/`."""
        root = self.backup_dir / PREVIOUS_DIR / rec['previous']
        rec['watched'] = True
        if os.path.islink(_fs(root)) or not os.path.isdir(_fs(root)):
            return True
        old, new = rec.get('old') or {}, rec.get('new') or {}
        files = {}
        for dirpath, dirnames, filenames in os.walk(_fs(root)):
            dirnames[:] = [d for d in dirnames if not os.path.islink(os.path.join(dirpath, d))]
            for f in filenames:
                self._pulse()
                full = os.path.join(dirpath, f)
                rel = _key(os.path.relpath(full, _fs(root)))
                try:
                    h = file_hash(full)
                    if h is not None and h != OTHER and h in (old.get(rel), new.get(rel)):
                        files[rel] = h
                    elif h is not None:
                        self._keep(full, rel)  # cambiato dopo lo spostamento o mai stato una versione
                except (OSError, StorageError) as err:
                    files[rel] = old.get(rel)  # si ricontrolla al giro dopo
                    self.ctx.log.warn('STORAGE', f'{rel}: {err}', event='storage_busy')
        st.setdefault('previous', [])
        if files:
            self._watch_previous(st, root, files)
        rec['watched'] = True
        return True

    def _drop_copies(self, stage, part, new):
        """Copie preparate dal motore in `<copia>/<part>/`: la cartella si sposta intera in un nome privato,
        poi si toglie solo ciò che ha ancora l'impronta della versione preparata (`new`)."""
        src = stage / part
        full = _fs(src)
        try:
            if os.path.islink(full) or not os.path.isdir(full):
                self._keep(src, f'{stage.name}/{part}')  # non creato dal motore
                return
            priv = src
            if not part.startswith(DROP_PREFIX):
                priv = stage / f'{DROP_PREFIX}{secrets.token_hex(4)}'
                _relocate(full, _fs(priv))
        except (OSError, StorageError) as err:
            self.ctx.log.warn('STORAGE', f'{stage.name}/{part}: {err}', event='storage_busy')
            return
        root = _fs(priv)
        for dirpath, dirnames, filenames in os.walk(root, topdown=False):
            for f in filenames + [d for d in dirnames if os.path.islink(os.path.join(dirpath, d))]:
                self._pulse()
                if self._slice_over():
                    return  # il resto rimane nella cartella privata, registrata: si riprende da lì
                path = os.path.join(dirpath, f)
                rel = _key(os.path.relpath(path, root))
                try:
                    h = file_hash(path)
                    if h is not None and h != OTHER and h == new.get(rel):
                        os.unlink(path)  # copia del motore, in una cartella che nessun altro conosce
                    else:
                        self._keep(path, f'{stage.name}/{part}/{rel}')
                except (OSError, StorageError) as err:
                    self.ctx.log.warn('STORAGE', f'{stage.name}/{part}/{rel}: {err}', event='storage_busy')
            for dname in dirnames:
                try:
                    os.rmdir(os.path.join(dirpath, dname))
                except OSError:
                    pass
        try:
            os.rmdir(root)
        except OSError:
            pass

    def _cleanup_stagings(self, st):
        """Copie di lavoro rimaste da un'interruzione (non quella del journal in corso)."""
        active = (st.get('journal') or {}).get('staging')
        for name in list(st.get('stagings') or {}):
            if name != active:
                self._cleanup_stage(st, name)

    # --- backup (solo gdrive)
    def _backup_wanted(self):
        return self.mode == 'gdrive' and self.cfg.get('backup', True)

    def _backup_failed(self, ex):
        self._backup_retry_at = self.ctx.clock.now() + self.cfg.get('scan_seconds', DEFAULT_SCAN_SECONDS)
        if str(ex) != self._backup_error:
            self._backup_error = str(ex)
            self.ctx.log.warn('STORAGE', f'History backup failed: {ex}', event='storage_backup_failed')

    def _backup_if_due(self):
        """Backup della storia finché l'ultima versione non è in un bundle verificato (V19): dopo un
        aggiornamento, un'importazione, un recupero o un errore precedente. Dopo un errore si riprova
        a ogni controllo della cartella (`scan_seconds`).
        V30: anche senza versioni nuove si tolgono i bundle scaduti e, se un file va escluso dai backup o è
        stato cancellato da più di `backup_days` giorni, il backup si rifà senza."""
        if self.ctx.stopping or not self.available():
            return  # durante un arresto il backup si rimanda al prossimo avvio
        if self._backup_retry_at is not None and self.ctx.clock.now() < self._backup_retry_at:
            return
        try:
            st = self.load()
            b = st.get('backup') or {}
            if b.get('bundles'):
                self._rotate(st)
            if not self._backup_wanted():
                if b.get('head') or b.get('partial'):
                    self._drop_partial(st)
                    b['head'] = None  # se i backup si riattivano se ne fa subito uno
                    self.save(st)
                return
            want = (self.ctx.store.integration(self.rid, self.branch) or {}).get('head')
            if not want or (b.get('head') == want and not self._outdated(st, want)):
                return
        except (OrchestratorError, OSError) as ex:
            return self._backup_failed(ex)
        self._backup()

    def _outdated(self, st, head):
        """L'ultimo bundle contiene file che ora non deve più contenere (o il contrario)? A ogni
        `scan_seconds`; la storia si rilegge solo se cambiano le regole o scade un file cancellato."""
        now = self.ctx.clock.now()
        if (self._last_retention is not None
                and now - self._last_retention < self.cfg.get('scan_seconds', DEFAULT_SCAN_SECONDS)):
            return False
        b = st['backup']
        out = set(b.get('left_out') or ())
        g, gd = self.git(), ('--git-dir', str(self.origin))
        ex = self._backup_exclusions(g, gd, head)
        rules = self._rules(ex)
        if b.get('rules') != rules or any(
                p not in out and self._over(since, now) for p, since in (b.get('gone') or {}).items()):
            drop, _ = self._review_history(b, g, gd, head, ex)
            # `rules` = regole applicate all'ultimo bundle. Finché il backup non è rifatto restano da applicare
            # (None, persistito): dopo un errore o un arresto il controllo successivo lo ritenta.
            b['rules'] = rules if drop == out else None
            self.save(st)
            if drop != out:
                return True  # `_last_retention` resta com'è: se il backup fallisce si ricontrolla
        self._last_retention = now
        return False

    def _over(self, since, now):
        return now - since >= self.cfg.get('backup_days', DEFAULT_BACKUP_DAYS) * DAY_SECONDS

    def _backup_exclusions(self, g, gd, head):
        """Stesso insieme della cartella; i `.gitignore` della storia si leggono dall'origine (alla prima
        importazione la copia di integrazione non esiste ancora). Un errore di lettura ferma il backup."""
        if self._origin_ignore[0] != head:
            self._origin_ignore = (head, self._gitignore_at(g, self.origin, head, *gd, check=True))
        sources = list(self._origin_ignore[1])
        patterns, extra = list(self.cfg.get('ignore') or []), self.extra_excluded()
        return Exclusions(patterns, extra, sources + self._folder_gitignore(sources, patterns, extra))

    def _rules(self, ex):
        """Impronta di ciò che decide il contenuto del backup, oltre alla storia."""
        return _hash_bytes(json.dumps([DEFAULT_IGNORE, ex.patterns, ex.extra, ex.sources,
                                       self.cfg.get('backup_days', DEFAULT_BACKUP_DAYS)]).encode('utf-8'))

    def _git_stdin(self, g, *args, commits):
        """Git con un elenco di commit su stdin: molti rami non stanno in una riga di comando di Windows."""
        r = run_process(['git', *g.safe, *args, '--stdin'], self.origin, g.log_dir, 'git', timeout=g.timeout,
                        env=g.env, stdin_text='\n'.join(commits) + '\n')
        return r.stdout if r.returncode == 0 and not r.timed_out and not r.cancelled else None

    def _paths_ever(self, g, gd, commits):
        """Tutti i percorsi mai esistiti nella storia dei commit dati; None se la storia non si legge."""
        out = self._git_stdin(g, '-c', 'log.showRoot=true', '-c', 'log.showSignature=false', *gd, 'log', '-z', '-m',
                              '--no-renames', '--diff-filter=A', '--name-only', '--format=', commits=commits)
        return None if out is None else {p for p in (x.lstrip('\n') for x in out.split('\0')) if p}

    def _review_history(self, b, g, gd, head, ex):
        """(percorsi da lasciare fuori dal backup, teste di tutti i rami). Restano fuori i percorsi esclusi
        ora e quelli assenti dal progetto da `backup_days` giorni.

        `gone` = {percorso: da quando manca}: conta l'orologio del motore, non le date dei commit. Un file
        ricreato dopo la scadenza è un file nuovo: `past` ricorda fino a quali commit il vecchio contenuto
        resta fuori. Solo i rami di integrazione dicono che cosa è nel progetto; un file esistito solo nel
        ramo di un task non è stato cancellato da nessuno."""
        now = self.ctx.clock.now()
        refs = (x.split(' ', 1) for x in g.run(
            self.origin, *gd, 'for-each-ref', '--format=%(objectname) %(refname)').splitlines())
        refs = {name: sha for sha, name in refs}
        names = {self.branch, *self.ctx.config.repo(self.rid)['integration_branches']}
        main = sorted({head, *(refs[r] for r in (f'refs/heads/{n}' for n in names) if r in refs)})
        tips = sorted(set(refs.values()))
        ever, ours = self._paths_ever(g, gd, tips), self._paths_ever(g, gd, main)
        if ever is None or ours is None:
            raise StorageError('the project history could not be read')
        live = set()
        for c in main:
            live.update(g._run_result(self.origin, *gd, 'ls-tree', '-r', '-z', '--name-only', c).stdout.split('\0'))
        gone, past = b.setdefault('gone', {}), b.setdefault('past', {})
        for p in [p for p in gone if p in live]:
            if self._over(gone.pop(p), now) and b.get('seen'):
                past[p] = b['seen']
        for p in sorted(ours - live):
            gone.setdefault(p, now)
        b['seen'] = main
        return ({p for p in ever if ex.excluded(_key(p))} | {p for p, t in gone.items() if self._over(t, now)}), tips

    def _without(self, g, gd, drop, past, head):
        """Copia della storia senza i percorsi `drop` (e senza i vecchi contenuti di `past`), in un repository
        dell'istanza. Date, autori e messaggi restano; la storia dell'origine non cambia mai.
        Restituisce (opzioni di Git per la copia, commit corrispondente a `head`)."""
        before = {}
        for commits in {tuple(c) for c in past.values()}:
            out = self._git_stdin(g, *gd, 'rev-list', '--ignore-missing', commits=commits)
            if out is None:
                raise StorageError('the project history could not be read')
            before[commits] = set(out.split())

        def dropped(commit, path):
            return path in drop or (path in past and commit in before[tuple(past[path])])
        repo, area = self.work / 'backup.git', self.work / 'backup'
        for x in (repo, area):
            _rmtree(x)  # residui di un tentativo fallito
        g.run(self.work, 'init', '-q', '--bare', str(repo))
        new = ('--git-dir', str(repo))
        g.run(self.work, *new, 'symbolic-ref', 'HEAD', f'refs/heads/{self.branch}')
        # I contenuti si leggono dall'origine, senza copiarli.
        (repo / 'objects' / 'info' / 'alternates').write_bytes(
            os.fsencode((self.origin / 'objects').as_posix()) + b'\n')
        # Con `past` una differenza rispetto al commit precedente non basta: si elenca ogni versione intera.
        r = run_process(['git', *g.safe, '-c', 'core.quotepath=false', *gd, 'fast-export', '--all', '--no-data',
                         '--show-original-ids', '--reencode=no', '--signed-tags=strip',
                         '--tag-of-filtered-object=rewrite', *(['--full-tree'] if past else [])],
                        self.origin, area, 'export', timeout=g.timeout, env=g.env, keep_output=False)
        if r.returncode or r.timed_out or r.cancelled:
            raise StorageError('the project history could not be read')
        stream = area / 'stream'
        with open(r.stdout_path, 'rb') as src, open(stream, 'wb') as dst:
            _filter_stream(src, dst, dropped)
        # Su Windows e macOS `git init` scrive `core.ignorecase=true`: `fast-import` confonderebbe i nomi che
        # differiscono solo per le maiuscole e perderebbe un file rinominato così.
        r = run_process([sys.executable, '-c', _STDIN_RUNNER, str(stream),
                         *resolve_command(['git', *g.safe, '-c', 'core.ignorecase=false', *new, 'fast-import',
                                           '--quiet', '--force'])],
                        self.work, area, 'import', timeout=g.timeout, env=g.env)
        if r.returncode or r.timed_out or r.cancelled:
            raise StorageError(f'the history for the backup could not be prepared: {r.stderr[-300:]}')
        tip = g.run(self.work, *new, 'rev-parse', f'refs/heads/{self.branch}')

        def rows(opts, commit):
            text = g._run_result(self.work, *opts, 'ls-tree', '-r', '-z', commit).stdout
            return [x for x in text.split('\0') if x]
        if rows(new, tip) != [x for x in rows(gd, head) if not dropped(head, x.partition('\t')[2])]:
            raise StorageError('the history prepared for the backup does not match the latest version')
        return new, tip

    def _backup(self):
        if not self._backup_wanted() or not self.available():
            return False
        now = self.ctx.clock.now()
        st = self.load()
        b = st.setdefault('backup', {})
        b.setdefault('bundles', [])
        try:
            g = self.git()
            gd = ('--git-dir', str(self.origin))
            head = g.run(self.origin, *gd, 'rev-parse', f'refs/heads/{self.branch}')
            self.work.mkdir(parents=True, exist_ok=True)
            tmp = self.work / 'history.bundle'
            if b.get('partial') and b['partial'] == self._unsettled:
                self._settle_partial(st, tmp)  # prima di rifare `tmp`, con cui si confronta
            if tmp.exists():
                tmp.unlink()  # cartella dell'istanza
            ex = self._backup_exclusions(g, gd, head)
            rules = self._rules(ex)
            drop, tips = self._review_history(b, g, gd, head, ex)
            stale = self._older_contain(b, g, gd, drop)
            past = {p: c for p, c in b['past'].items() if p not in drop}
            src, tip = gd, head  # `tip`: `head`, o il suo corrispondente nella storia senza alcuni file
            if drop or past:
                src, tip = self._without(g, gd, drop, past, head)
            g.run(self.origin, *src, 'bundle', 'create', '-q', str(tmp), '--all')
            for x in ('backup.git', 'backup'):
                _rmtree(self.work / x)
            g.run(self.origin, *gd, 'bundle', 'verify', '-q', str(tmp))
            heads = g.run(self.origin, *gd, 'bundle', 'list-heads', str(tmp), f'refs/heads/{self.branch}')
            if tip not in heads.split():
                raise StorageError('the backup does not contain the latest version')
            _mkdirs(self.backup_dir)
            self._drop_partial(st)
            name = f'history-{stamp(now)}-{head[:12]}.bundle'
            # V24 (X04): prenotazione e proprietà sono distinte. Il nome si registra prima di crearlo
            # (`partial_owned` falso); diventa del motore solo quando la creazione esclusiva riesce, e
            # l'impronta (`partial_sha256`) si registra a copia completa. Solo un parziale del motore con
            # quella impronta si cancella; ogni altro caso si conserva (`_drop_partial`).
            b.update(partial=f'{name}.partial-{secrets.token_hex(4)}', partial_owned=False, partial_sha256=None)
            self.save(st)
            partial = self.backup_dir / b['partial']

            def owned():
                b['partial_owned'] = True
                self.save(st)
            try:
                sha = _copy_exclusive(_fs(tmp), _fs(partial), created=owned)
                b['partial_sha256'] = sha
                self.save(st)
            except FileExistsError:
                # Un file con quel nome c'era già: non è del motore, non si tocca mai.
                b.update(partial=None, partial_owned=None, partial_sha256=None)
                self.save(st)
                raise StorageError(f'{partial.name} already exists and was not made by Orchestrator; it was left '
                                   'as it is. Orchestrator will try again with another name.')
            except (OrchestratorError, OSError):
                if b.get('partial_owned'):  # disco pieno, errore di scrittura: il parziale non si accumula
                    self._settle_partial(st, tmp)
                raise
            try:
                left = _replace(_fs(partial), _fs(self.backup_dir / name))
            except FileExistsError:
                name = f'history-{stamp(now)}-{head[:12]}-{secrets.token_hex(3)}.bundle'
                left = _replace(_fs(partial), _fs(self.backup_dir / name))
            b.update(partial=None, partial_owned=None, partial_sha256=None)
            self.save(st)
            if left:
                self._keep(left, partial.name)  # arrivato al posto del parziale dopo la copia: conservato
            # V37 (X04): conta solo il file pubblicato davvero. Un file cambiato in transito (sincronizzazione,
            # altro programma) non è un backup: si conserva in `recovered/` e si riprova.
            self._check_bundle(g, gd, self.backup_dir / name, sha, tip)
            if stale:
                # Contengono file che ora non devono più esserci: si tolgono, ora che ce n'è uno verificato.
                for old in b['bundles']:
                    old['stale'] = True
            b['bundles'].append({'name': name, 'sha256': sha, 'at': now})
            b.update(head=head, at=iso(now), left_out=sorted(drop), tips=tips, rules=rules)
            self.save(st)
            tmp.unlink()
            self._rotate(st)
        except (OrchestratorError, OSError) as ex:
            self._backup_failed(ex)
            return False
        self._backup_retry_at = self._backup_error = None
        self._last_retention = now
        self.ctx.log.info('STORAGE', f'History backup {name}', event='storage_backup')
        return True

    def _settle_partial(self, st, source):
        """Copia fallita in QUESTO processo: il parziale è del motore (creazione esclusiva riuscita). Se
        contiene solo i byte iniziali di `source` si toglie subito, così lo spazio si libera; se non si può
        togliere se ne registra l'impronta per il tentativo successivo. Se contiene altro, qualcuno l'ha
        modificato: resta, e `_drop_partial` lo conserva. Se ora non si legge si riprova al prossimo tentativo."""
        b = st['backup']
        path = _fs(self.backup_dir / b['partial'])
        self._unsettled = b['partial']
        try:
            sha = _prefix_hash(path, _fs(source))
            if sha is None:
                return
            # Prima l'impronta (persistita), poi la rimozione: se non riesce, il tentativo dopo la ritrova.
            b.update(partial_owned=True, partial_sha256=sha)
            self.save(st)
            left = _drop_name(path, lambda t: file_hash(t) == sha)  # V37: mai una rimozione per nome
            if left:
                self._keep(left, b['partial'])  # cambiato proprio ora: conservato
            b.update(partial=None, partial_owned=None, partial_sha256=None)
            self.save(st)
        except (OrchestratorError, OSError):
            pass  # in uso o illeggibile: si riprova al prossimo tentativo; resta l'errore della copia

    def _drop_partial(self, st):
        """Copia parziale di un tentativo precedente. Si toglie solo se il motore l'ha creata (creazione
        esclusiva riuscita) e ha ancora l'impronta registrata, controllata DOPO averla spostata in un nome
        privato (`_drop_name`, V37 X03). Se proprietà o contenuto non sono certi (nome solo prenotato,
        computer spento a metà copia, file modificato, stato di una versione precedente) si conserva in
        `.orchestrator-backup/recovered/` e il nuovo tentativo usa un altro nome."""
        b = st['backup']
        if b.get('partial'):
            path = self.backup_dir / b['partial']
            if os.path.lexists(_fs(path)):
                sha = b.get('partial_sha256')
                if b.get('partial_owned') is True and sha and file_hash(path) == sha:
                    left = _drop_name(_fs(path), lambda t: file_hash(t) == sha)
                    if left:
                        self._keep(left, b['partial'])  # sostituito fra il controllo e lo spostamento
                elif sha:
                    self._keep(path, b['partial'])  # impronta nota e contenuto diverso: modificato da altri
                else:
                    dst = self._set_aside(path, b['partial'], RECOVERED_DIR)
                    self.ctx.log.warn('STORAGE', f'An earlier backup did not finish; its file was kept in {dst}',
                                      event='storage_backup_failed', path=str(dst))
            b.update(partial=None, partial_owned=None, partial_sha256=None)
            self.save(st)

    def _older_contain(self, b, g, gd, drop):
        """I bundle già salvati contengono percorsi che ora si lasciano fuori? Nel dubbio sì."""
        newly = drop - set(b.get('left_out') or ())
        if not newly or not b['bundles']:
            return False
        before = self._paths_ever(g, gd, b['tips']) if b.get('tips') else None
        return before is None or bool(newly & before)

    def _expired(self, b, now):
        """Bundle da togliere: oltre `backup_keep`, più vecchi di `backup_days`, o con file da lasciare fuori.
        Finché i backup sono attivi il più recente resta sempre; con `backup` falso si tolgono tutti."""
        items = b['bundles']
        extra = len(items) - self.cfg.get('backup_keep', DEFAULT_KEEP)
        last = len(items) - 1 if self._backup_wanted() else None
        return [x for i, x in enumerate(items) if not self.cfg.get('backup', True) or (
            i != last and (x.get('stale') or i < extra or self._over(_bundle_time(x, now), now)))]

    def _rotate(self, st):
        """Toglie i bundle scaduti (`_expired`, V30); si cancella un bundle solo se è
        nell'inventario e ha ancora l'impronta registrata, controllata dopo lo spostamento in un nome privato
        (`_drop_name`, V37). Gli altri file non si toccano. Se il più recente non c'è più o è cambiato non si
        toglie nulla: prima se ne fa uno nuovo."""
        b = st['backup']
        expired = self._expired(b, self.ctx.clock.now())
        if expired and self._backup_wanted():
            newest = b['bundles'][-1]
            if file_hash(self.backup_dir / newest['name']) != newest.get('sha256'):
                b['head'] = None
                self.save(st)
                return
        for old in expired:
            p = self.backup_dir / old['name']
            sha = old.get('sha256')
            if sha and file_hash(p) == sha:
                left = _drop_name(_fs(p), lambda t, sha=sha: file_hash(t) == sha)
                if left:
                    self._keep(left, old['name'])  # sostituito proprio ora: conservato
            b['bundles'].remove(old)
            self.save(st)

    def _check_bundle(self, g, gd, path, sha, head):
        """V37 (X04): il bundle pubblicato ha i byte copiati, Git lo legge e contiene la versione attesa.
        Altrimenti si conserva in `recovered/` (mai cancellato) e il backup si ritenta."""
        problem = None
        if file_hash(path) != sha:
            problem = 'it changed while it was being saved'
        else:
            try:
                g.run(self.origin, *gd, 'bundle', 'verify', '-q', str(path))
                heads = g.run(self.origin, *gd, 'bundle', 'list-heads', str(path), f'refs/heads/{self.branch}')
                if head not in heads.split():
                    problem = 'it does not contain the latest version'
            except OrchestratorError:
                problem = 'it cannot be read back'
        if problem is None:
            return
        try:
            dst = self._set_aside(path, path.name, RECOVERED_DIR)
            where = f'; the file was kept in {dst}'
        except (OSError, StorageError):
            where = ''
        raise StorageError(f'the saved history backup {path.name} is not valid: {problem}{where}. '
                           'Orchestrator will save it again.')

    # --- risposte
    def record_decision(self, q, choice, who):
        """Registra la scelta (persistita): import e discard si eseguono nel ciclo, sotto il lock.
        La scelta porta con sé la fotografia mostrata nella domanda: vale solo per quei file (V19)."""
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
        st['decision'] = {'choice': choice, 'by': who, 'question': q['id'], 'at': iso(self.ctx.clock.now()),
                          'files': ch.get('files'), 'rename': ch.get('rename')}
        self.save(st)

    def _execute(self, st):
        dec = st['decision']
        if dec['choice'] == 'discard':
            return self._discard(st)
        return self._import(st)

    def _confirmed(self, st, changes):
        """La cartella è ancora quella mostrata nella domanda? Stessi percorsi, stesse impronte."""
        dec = st['decision']
        shown = dec.get('files')
        if shown is None:
            # Scelta registrata prima della V19: si confrontano almeno i percorsi elencati.
            paths = (st.get('changes') or {}).get('paths')
            return paths is not None and len(paths) < 500 and sorted(paths) == list(changes)
        aside = dec.get('aside')
        now = {p: self._snap.get(p) if p in changes else _present_hash(self.project_dir / p)
               for p in set(changes) | set(shown)}

        def as_shown(p, h):
            # V24 (X03): il percorso deve far parte della domanda. Una cancellazione mai mostrata ha impronta
            # None come una voce assente dalla fotografia: si confrontano anche gli insiemi.
            if p not in shown:
                return False
            return h == shown[p] or (aside and h is None and shown[p] is not None
                                     and file_hash(Path(aside) / p) == shown[p])  # già messo da parte
        if all(as_shown(p, h) for p, h in now.items()):
            return True
        rename = set(dec.get('rename') or ())
        if rename:
            # La domanda chiedeva di rinominare una cartella: valgono gli stessi contenuti con nuovi nomi,
            # tutto il resto deve essere identico a quanto mostrato. Nessuna cancellazione mai mostrata.
            same = {p: h for p, h in shown.items() if p not in rename}
            unseen = {p: h for p, h in now.items() if p not in shown}
            if (all(now.get(p, _present_hash(self.project_dir / p)) == h for p, h in same.items())
                    and None not in unseen.values()):
                before = sorted(h for p, h in shown.items() if p in rename and h is not None)
                after = sorted(unseen.values())
                return before == after and not any(now.get(p) for p in rename)
        return False

    def _drop_decision(self, st):
        st['decision'] = None
        st['changes'] = None
        self.save(st)

    def _discard(self, st):
        d, _ = self.ctx.pipeline.ensure_integration(self.rid, self.branch)
        exported = st['exported']
        ex = self._ex = self.exclusions(exported['commit'])
        changes = self.changes(st)  # i file esclusi non vengono mai spostati
        dec = st['decision']
        if not self._confirmed(st, changes):
            return self._ask_again(st, changes, 'changed_again')
        shown = dec.get('files') or dict(self._snap)
        if not dec.get('aside'):
            # Registrato prima di spostare: una ripresa riconosce i file già messi da parte.
            dec['aside'] = str(self.backup_dir / 'discarded' / stamp(self.ctx.clock.now()))
            self.save(st)
        aside = Path(dec['aside'])
        for rel in changes:
            want = shown.get(rel)
            if want is None or self._snap.get(rel) is None:
                continue  # cancellato a mano, o già messo da parte prima di un'interruzione
            src, dst = self.project_dir / rel, aside / rel
            os.makedirs(os.path.dirname(_fs(dst)), exist_ok=True)
            try:
                _move_aside(_fs(src), _fs(dst))
            except PermissionError as err:
                raise StorageBusy(f'{rel}: {err}')
            except FileNotFoundError:
                continue
            except FileExistsError:
                # Nome occupato da un file non del motore: resta, al giro dopo si usa un'altra cartella (V37).
                dec['aside'] = f'{aside}-{secrets.token_hex(3)}'
                self.save(st)
                raise StorageError(f'{dst} already exists and was not made by Orchestrator; it was left as it is. '
                                   'Orchestrator will try again with another folder.')
            if file_hash(dst) != want:
                # Salvato di nuovo fra il controllo e lo spostamento: torna al suo posto, nuova domanda dopo.
                self._put_back(dst, src, rel)
                continue
            _remove_empty_parents(self.project_dir, rel)
        old = {k: v for k, v in exported['files'].items() if k not in changes}
        if exported['commit'] is None:
            self._drop_decision(st)
            self.ctx.log.warn('STORAGE', f'Changes set aside in {aside}', event='storage_discard')
            return
        name, staged = self._stage(d, exported['commit'], ex, st)
        st['journal'] = {'op': 'export', 'commit': exported['commit'], 'old': old, 'new': staged,
                         'staging': name, 'started': iso(self.ctx.clock.now())}
        st['stagings'][name]['old'] = old
        st['decision'] = None
        st['changes'] = None
        st['rescan'] = True
        self.save(st)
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
        if st['decision'].get('files') is None:
            # V37 (V4RC12-X03): scelta salvata prima della V19, senza le impronte mostrate. Stessi percorsi
            # non vuol dire stessi byte: nulla entra nella storia senza una nuova conferma. (Lo scarto
            # resta valido: non pubblica nulla e conserva i file.)
            return self._ask_again(st, changes, 'confirm')
        if not self._confirmed(st, changes):
            return self._ask_again(st, changes, 'changed_again')
        if not changes:
            return self._drop_decision(st)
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
        snap = dict(self._snap)
        for rel in changes:
            want = snap.get(rel)
            target = repo / rel
            # Si rileggono i byte: entra nella storia solo ciò che è stato mostrato nella domanda (V19).
            try:
                data = None if want is None else _read(self.project_dir / rel)
            except PermissionError as err:
                raise StorageBusy(f'{rel}: {err}')
            except OSError:
                data = b''  # sparito o non più un file: cambiato dopo la risposta
            now = _present_hash(self.project_dir / rel) if data is None else _hash_bytes(data)
            if now != want or (data is not None and ex.shortcut(rel, data)):
                _rmtree(self.work)
                return self._ask_again(st, self.changes(st), 'changed_again')
            if want is None:
                files.pop(rel, None)
                if os.path.lexists(_fs(target)):
                    os.unlink(_fs(target))
            else:
                link = links.get(_link_key(rel))
                if link is not None:
                    # Il file dell'utente prende il posto del collegamento, mai della sua destinazione.
                    gi.run(repo, 'update-index', '--force-remove', '--', link)
                    os.unlink(_fs(repo / link))
                _write(target, data)
                files[rel] = want
        gi.run(repo, *GIT_OPTS, 'add', '-A', '-f')
        if gi.rc(repo, 'diff', '--cached', '--quiet') != 0:
            gi.run(repo, *GIT_OPTS, 'commit', '-q', '--no-verify', '-m', 'Changes made in the project folder',
                   identity=git_identity(who))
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
        if not changes:
            return  # la cartella è tornata come la versione approvata: niente da chiedere
        self._ask(st, changes, reason, shown)
        if reason == 'link':
            self.ctx.log.warn('STORAGE', 'Import not possible: link', event='storage_link')
        elif reason in ('changed_again', 'confirm'):
            self.ctx.log.warn('STORAGE', 'The project folder changed after the answer; asked again'
                              if reason == 'changed_again' else 'An answer saved by an earlier version must be '
                              'confirmed again', event='storage_recheck')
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
        self._backup_if_due()  # anche un'importazione (o il suo recupero) entra nel backup

    def resumed(self):
        """Dopo un resume: nuovo controllo immediato della cartella."""
        self._last_scan = self._last_previous = self._last_retention = None


def _token():
    """Codice casuale del nome della cartella di lavoro (i test simulano qui una collisione)."""
    return secrets.token_hex(6)


def _bundle_time(item, now):
    """Quando è stato fatto un bundle; per quelli registrati prima della V30 lo dice il nome."""
    if type(item.get('at')) in (int, float):
        return item['at']
    m = _BUNDLE_TIME.match(item['name'])
    try:
        return datetime.strptime(m[1], '%Y%m%dT%H%M%S%fZ').replace(tzinfo=timezone.utc).timestamp()
    except (TypeError, ValueError):
        return now


def _present_hash(path):
    """Impronta come la vede `scan`: None se assente o non è un file regolare."""
    h = file_hash(path)
    return None if h == OTHER else h


def _read_gitignore(path):
    """Righe di un `.gitignore` della cartella; None se non è un file normale o è troppo grande."""
    p = _fs(path)
    try:
        if os.path.islink(p) or not os.path.isfile(p) or os.path.getsize(p) > GITIGNORE_MAX_BYTES:
            return None
        return _read(p).decode('utf-8', 'replace').splitlines()
    except OSError:
        return None


def _mkdirs(path):
    os.makedirs(_fs(path), exist_ok=True)


def _read(path):
    with open(_fs(path), 'rb') as f:
        return f.read()


def _write(path, data, executable=False, exclusive=False):
    p = _fs(path)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, 'xb' if exclusive else 'wb') as f:
        f.write(data)
    if executable and os.name != 'nt':
        os.chmod(p, 0o755)
