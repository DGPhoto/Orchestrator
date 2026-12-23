"""The first version of a repository, written object by object in a private folder (V39).

``git add`` would apply the rules of the folder and of the person's git settings (.gitignore, global
ignore files, .gitattributes, end-of-line conversion, filters) and could take files or bytes that were
not confirmed, or leave out confirmed ones (V4RC16-X15). ``git`` started in an inherited environment
could even work on another repository (GIT_DIR, GIT_WORK_TREE..., V4RC16-X01). Here the commit is built
with the standard library from the exact bytes read and checked against the confirmed fingerprints;
git only sends it, from a private repository given explicitly, with an environment cleaned of every
variable that redirects a repository.
"""
import errno
import hashlib
import os
import stat
import zlib
from pathlib import Path

# Variables that only say how to reach a server (proxy, keys, certificates, password helper).
GIT_ENV_KEPT = {'GIT_SSH', 'GIT_SSH_COMMAND', 'GIT_SSH_VARIANT', 'GIT_ASKPASS', 'GIT_SSL_CAINFO', 'GIT_SSL_CAPATH',
                'GIT_PROXY_COMMAND', 'GIT_HTTP_PROXY_AUTHMETHOD'}


def git_env(env):
    """The environment for git: no variable that points it to another repository, index, object store,
    work tree, configuration or template; never a password prompt."""
    out = {k: v for k, v in env.items() if not k.upper().startswith('GIT_') or k.upper() in GIT_ENV_KEPT}
    out['GIT_TERMINAL_PROMPT'] = '0'
    return out


class Changed(Exception):
    """A file is not the one confirmed any more."""


class Repository:
    """A bare repository made here, holding only the objects written here."""

    def __init__(self, folder):
        self.git_dir = Path(folder)
        self.created = []                # files and folders written here, in order

    def _mkdir(self, path):
        os.mkdir(path)
        self.created.append(path)

    def _write(self, path, data):
        with open(path, 'xb') as f:
            f.write(data)
        self.created.append(path)

    def init(self, branch):
        self._mkdir(self.git_dir)
        for rel in ('objects', 'objects/info', 'objects/pack', 'refs', 'refs/heads', 'refs/tags', 'hooks'):
            self._mkdir(self.git_dir / rel)
        self._write(self.git_dir / 'config', b'[core]\n\trepositoryformatversion = 0\n\tbare = true\n')
        self._write(self.git_dir / 'HEAD', f'ref: refs/heads/{branch}\n'.encode('ascii'))

    def _store(self, oid, compressed_chunks):
        folder = self.git_dir / 'objects' / oid[:2]
        if not os.path.isdir(folder):
            self._mkdir(folder)
        path = folder / oid[2:]
        if os.path.lexists(path):
            return                       # the same content twice: already written here
        with open(path, 'xb') as f:
            for chunk in compressed_chunks:
                f.write(chunk)
        self.created.append(path)

    def put(self, kind, data):
        raw = f'{kind} {len(data)}\0'.encode('ascii') + data
        oid = hashlib.sha1(raw).hexdigest()
        self._store(oid, [zlib.compress(raw)])
        return oid

    def put_file(self, path, expected):
        """Blob of the file at ``path``, read once; ``expected`` is its confirmed sha256. Returns
        (oid, executable)."""
        flags = os.O_RDONLY | getattr(os, 'O_BINARY', 0) | getattr(os, 'O_NOFOLLOW', 0)
        try:
            fd = os.open(path, flags)
        except OSError as ex:
            if ex.errno in (errno.ELOOP, errno.ENOENT, errno.ENOTDIR, errno.EISDIR):
                raise Changed(str(path)) from ex
            raise
        with os.fdopen(fd, 'rb') as f:
            st = os.fstat(f.fileno())
            if not stat.S_ISREG(st.st_mode):
                raise Changed(str(path))
            data = f.read()
        if hashlib.sha256(data).hexdigest() != expected:
            raise Changed(str(path))
        executable = os.name != 'nt' and bool(st.st_mode & 0o100)
        return self.put('blob', data), executable

    def tree(self, entries):
        """``entries``: {name: ('blob', oid, executable) | ('tree', {...})}; returns the tree id."""
        items = []
        for name, entry in entries.items():
            raw_name = name.encode('utf-8', 'surrogateescape')
            if entry[0] == 'tree':
                items.append((raw_name + b'/', b'40000', raw_name, self.tree(entry[1])))
            else:
                items.append((raw_name, b'100755' if entry[2] else b'100644', raw_name, entry[1]))
        body = b''.join(mode + b' ' + name + b'\0' + bytes.fromhex(oid)
                        for _, mode, name, oid in sorted(items))
        return self.put('tree', body)

    def commit(self, tree, who, when, message):
        sign = f'{who["name"]} <{who["email"]}> {int(when)} +0000'
        text = f'tree {tree}\nauthor {sign}\ncommitter {sign}\n\n{message}\n'
        return self.put('commit', text.encode('utf-8'))

    def set_branch(self, branch, oid):
        self._write(self.git_dir / 'refs' / 'heads' / branch, f'{oid}\n'.encode('ascii'))

    def read(self, oid):
        """(kind, data) of an object written here, checked against its id."""
        raw = zlib.decompress((self.git_dir / 'objects' / oid[:2] / oid[2:]).read_bytes())
        if hashlib.sha1(raw).hexdigest() != oid:
            raise Changed(oid)
        head, _, data = raw.partition(b'\0')
        return head.split(b' ')[0].decode('ascii'), data

    def listing(self, tree, prefix=''):
        """{path: blob id} of a tree written here."""
        kind, data = self.read(tree)
        if kind != 'tree':
            raise Changed(tree)
        out, i = {}, 0
        while i < len(data):
            space = data.index(b' ', i)
            nul = data.index(b'\0', space)
            mode, name = data[i:space], data[space + 1:nul].decode('utf-8', 'surrogateescape')
            oid = data[nul + 1:nul + 21].hex()
            i = nul + 21
            if mode == b'40000':
                out.update(self.listing(oid, f'{prefix}{name}/'))
            else:
                out[prefix + name] = oid
        return out

    def verify(self, commit, branch, blobs):
        """Just before sending: the branch is the commit, the commit has no parent, and its tree holds
        exactly ``blobs`` ({path: blob id})."""
        ref = (self.git_dir / 'refs' / 'heads' / branch).read_text(encoding='ascii').strip()
        kind, data = self.read(commit)
        lines = data.decode('utf-8').split('\n')
        if ref != commit or kind != 'commit' or not lines[0].startswith('tree ') \
                or any(line.startswith('parent ') for line in lines):
            raise Changed(commit)
        if self.listing(lines[0][5:]) != blobs:
            raise Changed(commit)
        for oid in blobs.values():
            if self.read(oid)[0] != 'blob':
                raise Changed(oid)

    def remove(self):
        """Remove what was written here, last first. Anything else that appeared stays."""
        for path in reversed(self.created):
            try:
                if os.path.isdir(path) and not os.path.islink(path):
                    os.rmdir(path)
                else:
                    os.unlink(path)
            except OSError:
                pass
        self.created = []


def build(repo, files, source, readme, branch, who, when):
    """Write the first version: the confirmed ``files`` ({path: sha256}) of ``source``, or only
    ``readme`` (text) when there are none. Returns (commit id, {path: blob id})."""
    root, blobs = {}, {}
    if files:
        for rel in sorted(files):
            oid, executable = repo.put_file(Path(source, *rel.split('/')), files[rel])
            blobs[rel] = oid
            *folders, name = rel.split('/')
            node = root
            for folder in folders:
                node = node.setdefault(folder, ('tree', {}))[1]
            node[name] = ('blob', oid, executable)
    else:
        oid = repo.put('blob', readme.encode('utf-8'))
        blobs['README.md'] = oid
        root['README.md'] = ('blob', oid, False)
    commit = repo.commit(repo.tree(root), who, when, 'First version')
    repo.set_branch(branch, commit)
    return commit, blobs
