"""Operazioni Git e perimetri. Porting diretto di engine_v1 (git, changed, discard, inside_root,
sync_guard, push) e di orchestrator.py v2 (ancestor, diff_paths, remote_ref, operazioni incomplete),
senza variabili globali: tutto passa da un oggetto Git legato a un repository configurato.
"""
import fnmatch
import hashlib
import re
import shutil
from contextlib import nullcontext
from pathlib import Path, PurePosixPath

from .procs import run_process
from .util import OrchestratorError


class GitError(OrchestratorError):
    pass


class NetworkUnavailable(GitError):
    """Rete non disponibile oltre i retry: servizio in attesa, non errore del task."""


class StopRequested(OrchestratorError):
    """STOP o PAUSE durante un'attesa di rete: pausa normale (v2: RequestedStop)."""


class IntegrityError(OrchestratorError):
    """Stato Git incoerente con lo stato registrato: niente riprese alla cieca."""


NET = re.compile(r'(?i)(could not resolve host|failed to connect|couldn.t connect|connection (?:timed out|reset|refused|was reset)|operation timed out|timed out after|unable to access|early eof|rpc failed|the remote end hung up|ssl_|ssl connect|tls|schannel|gnutls|http/2 stream|returned error: 5\d\d|error: 5\d\d|temporary failure in name resolution|network is unreachable|unexpected disconnect)')
NET_COMMANDS = ('fetch', 'push', 'clone', 'ls-remote', 'pull')
# Commands that only read (V43): when they succeed they leave no log file. Anything not listed keeps its log.
READ_COMMANDS = frozenset((
    'cat-file', 'diff', 'for-each-ref', 'log', 'ls-files', 'ls-remote', 'ls-tree', 'merge-base', 'rev-list',
    'rev-parse', 'show', 'show-ref', 'status'))
READ_FORMS = {'branch': ('--show-current', '--list'), 'remote': ('get-url', '-v'), 'bundle': ('verify', 'list-heads'),
              'config': ('--get', '--list')}
OPTIONS_WITH_VALUE = ('-c', '-C', '--git-dir', '--work-tree')
INCOMPLETE_MARKERS = ('MERGE_HEAD', 'CHERRY_PICK_HEAD', 'REVERT_HEAD', 'rebase-merge', 'rebase-apply', 'sequencer')


def read_only(args):
    """True if ``git *args`` certainly changes nothing in the repository."""
    args = [str(a) for a in args]
    while args and args[0].startswith('-'):
        args = args[2 if args[0] in OPTIONS_WITH_VALUE else 1:]
    if not args:
        return False
    return args[0] in READ_COMMANDS or any(form in args[1:] for form in READ_FORMS.get(args[0], ()))


class Perimeter:
    """Regole di scrittura: divieti del repository più pattern del task (come engine_v1.allowed)."""

    def __init__(self, repo_cfg, task_patterns=None):
        f = repo_cfg.get('forbidden', {})
        self.parts = {x.lower() for x in f.get('parts', ['.git'])} | {'.git'}
        self.part_prefixes = tuple(x.lower() for x in f.get('part_prefixes', []))
        self.suffixes = tuple(x.lower() for x in f.get('suffixes', []))
        self.prefixes = tuple(x.lower() for x in f.get('prefixes', []))
        self.root_files = repo_cfg.get('root_files_allowed')
        self.patterns = task_patterns

    def allowed(self, name):
        if not name:
            return False
        parts = PurePosixPath(name.lower()).parts
        if any(x in self.parts or (self.part_prefixes and x.startswith(self.part_prefixes))
               or (self.suffixes and x.endswith(self.suffixes)) for x in parts):
            return False
        if self.prefixes and name.lower().startswith(self.prefixes):
            return False
        if self.patterns is not None and not any(fnmatch.fnmatchcase(name, p) for p in self.patterns):
            return False
        if self.root_files is not None and len(parts) == 1:
            return name in self.root_files
        return True


def inside_root(cwd, name):
    rel = Path(name)
    if not name or rel.is_absolute() or rel.drive or '..' in rel.parts:
        return False
    root = Path(cwd).resolve()
    parent = (Path(cwd) / rel).parent.resolve()
    return parent == root or root in parent.parents


def git_config_fingerprint(repo):
    """Impronta della configurazione locale del clone: deve restare quella creata dall'orchestratore."""
    h = hashlib.sha256()
    for rel in ('config', 'info/attributes'):
        p = Path(repo) / '.git' / rel
        h.update(rel.encode())
        h.update(p.read_bytes() if p.is_file() else b'-')
    return h.hexdigest()


def fingerprint(cwd, paths):
    cwd = Path(cwd)
    return {n: hashlib.sha256((cwd / n).read_bytes()).hexdigest() if (cwd / n).is_file() else None for n in paths}


def conflict_marks(path, label):
    """Lines of a file that look like conflict markers: [start, middle, end, ends written by this merge].

    ``label``: the commit merged in, which git writes after the closing marker. A symbolic link or a file that
    does not exist has none."""
    path = Path(path)
    found = [0, 0, 0, 0]
    if path.is_symlink() or not path.is_file():
        return found
    ours = re.compile(rb'>{7,} ' + re.escape(label.encode('ascii')))
    for line in path.read_bytes().split(b'\n'):
        line = line.rstrip(b'\r')
        found[0] += line.startswith(b'<<<<<<< ')
        found[1] += line == b'======='
        found[2] += line.startswith(b'>>>>>>> ')
        found[3] += bool(ours.match(line))
    return found


class Git:
    def __init__(self, log_dir, env, network_delays=(), timeout=120, stop_check=None, sleeper=None, hooks_dir=None,
                 discard_dir=None, logs=None):
        self.log_dir = Path(log_dir)
        self.logs = logs  # diskspace.GitLogs: keeps the folder of the logs within its limits
        # Nessun hook del repository viene mai eseguito dall'orchestratore: un agente che scrive in
        # .git/hooks non deve poter eseguire codice con i privilegi del motore (review rc1, C1).
        # core.longpaths (V31): without it Git for Windows refuses files whose path is over 260 characters.
        # Other systems ignore it.
        self.safe = ['-c', 'core.fsmonitor=false', '-c', 'core.longpaths=true']
        if hooks_dir is not None:
            Path(hooks_dir).mkdir(parents=True, exist_ok=True)
            self.safe = ['-c', f'core.hooksPath={Path(hooks_dir).resolve()}', *self.safe]
        self.discard_dir = Path(discard_dir) if discard_dir else None
        self.env = env
        self.delays = tuple(network_delays)
        self.timeout = timeout
        self.stop_check = stop_check
        self.sleeper = sleeper
        self.on_retry = None

    def _wait(self, seconds):
        import time
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if self.stop_check and self.stop_check():
                raise StopRequested('Stop or pause while waiting for the network')
            (self.sleeper or time.sleep)(min(5, max(0, end - time.monotonic())))

    def _process(self, cwd, pre, args, timeout=None, answers=(0,)):
        """Run one command. Its two log files stay only if it writes or fails (V43): the engine asks Git
        something many times a minute. The output of a question is in the result, and in the error message
        when it is not the expected one. ``answers``: exit codes that are an answer, not a failure."""
        with self.logs.command() if self.logs else nullcontext():
            r = run_process(['git', *self.safe, *pre, *args], cwd, self.log_dir, 'git',
                            timeout=timeout or self.timeout, env=self.env)
        good = r.returncode in answers and not r.timed_out and not r.cancelled
        if good and read_only(args):
            for path in (r.stdout_path, r.stderr_path):
                try:
                    Path(path).unlink()
                except OSError:
                    pass  # held by another program (Windows): the limit of the folder removes it later
        else:
            self.log_kept(r, good)
        return r

    def log_kept(self, r, good):
        if self.logs:
            if not good:
                self.logs.failed(r.stdout_path)
            self.logs.prune(self.log_dir)

    def run(self, cwd, *args, check=True, identity=None, timeout=None):
        return self._run_result(cwd, *args, check=check, identity=identity, timeout=timeout).stdout.strip()

    def _run_result(self, cwd, *args, check=True, identity=None, timeout=None):
        """Keep the result and its unique log paths local to this invocation."""
        pre = []
        if identity:
            pre = ['-c', f"user.name={identity['name']}", '-c', f"user.email={identity['email']}"]
        network = bool(args) and args[0] in NET_COMMANDS
        delays = self.delays if network else ()
        for attempt in range(len(delays) + 1):
            r = self._process(cwd, pre, args, timeout)
            if r.cancelled:
                raise StopRequested('Stop during a git command; its record is checked at the next start')
            transient = network and r.returncode != 0 and (r.timed_out or bool(NET.search(r.stderr)))
            if r.returncode == 0 and not r.timed_out:
                return r
            if transient and attempt < len(delays):
                if self.on_retry:
                    self.on_retry(args[0], attempt + 1, len(delays) + 1, delays[attempt])
                self._wait(delays[attempt])
                continue
            if transient:
                raise NetworkUnavailable(f'git {args[0]}: network not available after {attempt + 1} attempts; log {r.stderr_path}')
            if check:
                raise GitError(f"git {' '.join(args[:2])}: exit {r.returncode}; log {r.stdout_path} / {r.stderr_path}\n{r.stderr[-800:]}")
            return r

    def rc(self, cwd, *args):
        # Exit code 1 of a question means "no" (merge-base --is-ancestor, diff --quiet).
        r = self._process(cwd, (), args, answers=(0, 1) if read_only(args) else (0,))
        if r.cancelled:
            raise StopRequested('STOP during Git')
        return -1 if r.timed_out else r.returncode

    # --- interrogazioni
    def sha(self, cwd, ref='HEAD'):
        return self.run(cwd, 'rev-parse', ref)

    def clean(self, cwd):
        return not self.run(cwd, 'status', '--porcelain', '--untracked-files=all')

    def branch(self, cwd):
        return self.run(cwd, 'branch', '--show-current')

    @staticmethod
    def _evidence(result):
        text = (f'exit={result.returncode}, timeout={result.timed_out}, stdout={result.stdout[-300:]!r}, '
                f'stderr={result.stderr[-300:]!r}')
        if Path(result.stdout_path).exists():  # a question that succeeded has no log
            text += f', log={result.stdout_path} / {result.stderr_path}'
        return text

    def require_branch(self, cwd, branch):
        result = self._run_result(cwd, 'branch', '--show-current', check=False)
        if result.returncode or result.timed_out or result.stdout.strip() != branch:
            raise IntegrityError(f'Unexpected branch in {cwd}: expected {branch}; {self._evidence(result)}')

    def switch_verified(self, cwd, branch, expected_sha, track=None):
        """Verify branch AND exact commit before publishing or adopting a fresh clone.

        Preserve diagnostics from the actual switch and queries, not a shared
        'last result' variable. A mismatch is never retried as a successful switch.
        """
        args = ('--track', track) if track is not None else (expected_sha,)
        switched = self._run_result(cwd, 'switch', '-c', branch, *args, check=False)
        if switched.returncode or switched.timed_out:
            raise IntegrityError(f'Could not switch branch in {cwd}: expected {branch}; {self._evidence(switched)}')
        try:
            self.require_branch(cwd, branch)
            head = self._run_result(cwd, 'rev-parse', 'HEAD', check=False)
            if head.returncode or head.timed_out or head.stdout.strip() != expected_sha:
                raise IntegrityError(f'Unexpected HEAD in {cwd}: expected {expected_sha}; {self._evidence(head)}')
        except (IntegrityError, GitError) as ex:
            raise IntegrityError(f'{ex}; switch: {self._evidence(switched)}') from ex

    def adopt_or_switch(self, cwd, branch, expected_sha, track):
        """A fresh clone may already be on `branch` (the remote's default, e.g. a local origin
        created by V05 storage). Adopt it only if branch AND commit match; otherwise switch."""
        current = self._run_result(cwd, 'branch', '--show-current', check=False)
        if current.returncode or current.timed_out or current.stdout.strip() != branch:
            return self.switch_verified(cwd, branch, expected_sha, track=track)
        head = self._run_result(cwd, 'rev-parse', 'HEAD', check=False)
        if head.returncode or head.timed_out or head.stdout.strip() != expected_sha:
            raise IntegrityError(f'Unexpected HEAD in {cwd}: expected {expected_sha}; {self._evidence(head)}')

    def remote_url(self, cwd):
        return self.run(cwd, 'remote', 'get-url', 'origin')

    def remote_ref(self, cwd, br):
        if not self.run(cwd, 'branch', '-r', '--list', f'origin/{br}'):
            return None
        return self.sha(cwd, f'origin/{br}')

    def ancestor(self, cwd, a, b):
        return self.rc(cwd, 'merge-base', '--is-ancestor', a, b) == 0

    def diff_paths(self, cwd, base, head):
        return [x for x in self.run(cwd, 'diff', '--name-only', '-z', '--no-renames', base, head, '--').split('\0') if x]

    def incomplete_operation(self, cwd):
        for marker in INCOMPLETE_MARKERS:
            p = Path(self.run(cwd, 'rev-parse', '--git-path', marker))
            p = p if p.is_absolute() else Path(cwd) / p
            if p.exists():
                return marker
        return None

    def working_changes(self, cwd, ref='HEAD'):
        tracked = [x for x in self.run(cwd, 'diff', '--name-only', '-z', '--no-renames', ref, '--').split('\0') if x]
        untracked = [x for x in self.run(cwd, 'ls-files', '-z', '--others', '--exclude-standard').split('\0') if x]
        return tracked, untracked

    def changed(self, cwd, perimeter, prune=False, ref='HEAD', extra=()):
        """File modificati. Con prune, i file fuori perimetro si annullano (v1 2026-12-08).

        ``ref``: what the files are compared with. ``extra``: files allowed besides the perimeter (V23)."""
        tracked, untracked = self.working_changes(cwd, ref)
        paths = sorted(set(tracked + untracked))
        bad = [x for x in paths if not inside_root(cwd, x) or not (perimeter.allowed(x) or x in extra)
               or (Path(cwd) / x).is_symlink()]
        if bad and not prune:
            raise IntegrityError(f'Files outside the allowed paths: {bad}')
        for x in bad:
            self.discard(cwd, x, x in tracked, ref)
        return [x for x in paths if x not in bad], bad

    def keep_copy(self, cwd, name):
        """Copy, outside the clone, of a file that is about to be thrown away."""
        full = Path(cwd) / name
        if self.discard_dir is not None and (full.is_file() or full.is_dir()) and not full.is_symlink():
            # Mai cancellare lavoro: una copia di ciò che si scarta resta fuori dal clone (review rc1, H1).
            from .util import stamp
            dest = self.discard_dir / stamp() / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            if full.is_dir():
                shutil.copytree(full, dest, symlinks=True)
            else:
                shutil.copy2(full, dest)

    def discard(self, cwd, name, tracked, ref='HEAD'):
        if not inside_root(cwd, name):
            raise IntegrityError(f'Path outside the repository, left as it is: {name!r}')
        full = Path(cwd) / name
        self.keep_copy(cwd, name)
        if tracked:
            self.run(cwd, 'checkout', ref, '--', name)
        elif full.is_symlink() or full.is_file():
            full.unlink()
        elif full.is_dir():
            shutil.rmtree(full)

    # --- merge with conflicts (V23)
    def unlock(self, cwd):
        """Remove the index lock left by a git command that was killed. Only for a clone of a task with an open
        journal: the process registry guarantees that no earlier command of the task is still running."""
        lock = Path(self.run(cwd, 'rev-parse', '--git-path', 'index.lock'))
        (lock if lock.is_absolute() else Path(cwd) / lock).unlink(missing_ok=True)

    def restore(self, cwd, keep=None):
        """Clean working copy at the present commit, also in the middle of a merge. ``keep``: files to copy aside
        first (default: all the changed ones). Ignored files stay."""
        tracked, untracked = self.working_changes(cwd)
        for name in sorted(set(tracked + untracked) if keep is None else set(keep)):
            if inside_root(cwd, name):
                self.keep_copy(cwd, name)
        self.run(cwd, 'reset', '--hard', 'HEAD')
        for name in self.working_changes(cwd)[1]:
            full = Path(cwd) / name
            if inside_root(cwd, name) and (full.is_symlink() or full.is_file()):
                full.unlink()

    def store_conflict(self, cwd, label):
        """After a merge that stopped: (tree, {file: marks}) or None if there is no conflict.

        The merged files, with the markers, become a tree and the index. The clone is then no longer in the middle
        of a merge: the caller keeps the two parents in its journal, and what the coder changes is the difference
        from the tree."""
        names = [x for x in self.run(cwd, 'diff', '--name-only', '-z', '--diff-filter=U').split('\0') if x]
        if not names:
            return None
        self.run(cwd, 'add', '-A')
        tree = self.run(cwd, 'write-tree')
        self.run(cwd, 'reset', '-q')
        self.run(cwd, 'read-tree', tree)
        return tree, {name: conflict_marks(Path(cwd) / name, label) for name in sorted(set(names))}

    def commit_merge(self, cwd, message, parents, identity=None):
        """Commit of the index with the given parents. No branch moves."""
        args = [x for parent in parents for x in ('-p', parent)] + [x for text in message for x in ('-m', text)]
        return self.run(cwd, 'commit-tree', self.run(cwd, 'write-tree'), *args, identity=identity)

    def restart_branch(self, cwd, old, new, base):
        """Move the clone to the new branch at ``base``; ``old`` stays as it is. Can be repeated after a stop."""
        self.unlock(cwd)
        current = self.branch(cwd)
        if current not in (old, new):
            raise IntegrityError(f'Unexpected branch in {cwd}: {current}, expected {old} or {new}')
        if not self.clean(cwd) or self.incomplete_operation(cwd):
            self.restore(cwd, keep=())
        if current != new:
            if self.run(cwd, 'branch', '--list', new):
                self.run(cwd, 'switch', new)
            else:
                self.switch_verified(cwd, new, base)
        if self.sha(cwd) != base:
            raise IntegrityError(f'{new}: unexpected start commit')

    # --- scritture
    def clone(self, parent, url, dest):
        Path(parent).mkdir(parents=True, exist_ok=True)
        # Written in the configuration of the new clone too (V31): agents and tests run their own git there.
        self.run(parent, 'clone', '-c', 'core.longpaths=true', url, str(dest))

    def fetch(self, cwd):
        self.run(cwd, 'fetch', 'origin', '--prune')

    def sync_guard(self, cwd, branch):
        """Il remoto del branch non deve essere avanzato né divergente: niente reset o force push."""
        self.require_branch(cwd, branch)
        self.fetch(cwd)
        if self.run(cwd, 'branch', '-r', '--list', f'origin/{branch}'):
            if not self.ancestor(cwd, f'origin/{branch}', 'HEAD'):
                raise IntegrityError(f'{branch}: the remote branch moved or diverged; it is never reset or overwritten')

    def push(self, cwd, branch, allowed_branches, protected):
        self.require_branch(cwd, branch)
        if branch in protected or branch not in allowed_branches:
            raise IntegrityError(f'Push not allowed on {branch}')
        self.run(cwd, 'push', 'origin', f'HEAD:refs/heads/{branch}')
