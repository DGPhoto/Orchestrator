"""Trusted Git tag channel; no engine imports or modification of active code."""
import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

_TAG = re.compile(r'^engine/(\d+)\.(\d+)\.(\d+)(?:-rc(\d+))?$')


class NotReady(Exception):
    """The release could not be examined now (computer too slow or busy): worth another try."""


class GitMissing(OSError):
    """The git program is not on this computer."""


def version_key(tag):
    m = _TAG.fullmatch(tag) if isinstance(tag, str) else None
    if not m:
        raise ValueError('unsupported engine tag: ' + str(tag))
    a, b, c, rc = m.groups()
    return int(a), int(b), int(c), rc is None, int(rc or 0)


def newer(record, current):
    return bool(record) and (not current or version_key(record['tag']) > version_key(current['tag']))


# Update channels: "stable" offers only final releases (engine/X.Y.Z),
# "preview" also offers release candidates (engine/X.Y.Z-rcN).
CHANNELS = ('stable', 'preview')
_SHA = re.compile(r'[0-9a-f]{40,64}')


def is_preview(tag):
    return version_key(tag)[3] is False


def allowed(tag, channel):
    """True when a valid engine tag may be offered on the given channel."""
    if channel not in CHANNELS:
        raise ValueError('unknown update channel: ' + str(channel))
    try:
        preview = is_preview(tag)
    except ValueError:
        return False
    return channel == 'preview' or not preview


def select_latest(records, channel):
    """Highest version among tagged records allowed on the channel, else None.

    Only records carrying a valid engine tag and a full commit id are
    considered: branches and untagged commits never qualify.
    """
    usable = [r for r in records or () if isinstance(r, dict) and allowed(r.get('tag'), channel)
              and isinstance(r.get('sha'), str) and _SHA.fullmatch(r['sha'])]
    return max(usable, key=lambda r: version_key(r['tag']), default=None)


def engine_env(directory, env=None):
    """Environment to run ``python -m orchestrator`` from ``directory``: that engine comes before any other."""
    env = dict(os.environ if env is None else env)
    env['PYTHONPATH'] = os.pathsep.join([str(directory)] + ([env['PYTHONPATH']] if env.get('PYTHONPATH') else []))
    return env


class ReleaseChannel:
    def __init__(self, root, repository, python, git='git', channel='preview'):
        if channel not in CHANNELS:
            raise ValueError('unknown update channel: ' + str(channel))
        self.channel = channel  # 'preview' keeps the RC7 behaviour (rc tags included)
        self.root = Path(root)
        self.repository = repository
        self.python = python
        self.git = git
        self.mirror = self.root / 'mirror.git'
        self.engines = self.root / 'engines'

    def command(self, *args, cwd=None, timeout=30):
        env = os.environ.copy()
        env['GIT_TERMINAL_PROMPT'] = '0'
        env['GCM_INTERACTIVE'] = 'never'
        env['LC_ALL'] = 'C'  # updates.classify_error reads the reason of a failure in the words of git
        try:
            return subprocess.run([self.git, *args], cwd=cwd, env=env, check=True, stdin=subprocess.DEVNULL,
                                  capture_output=True, encoding='utf-8', errors='replace',
                                  timeout=timeout).stdout.strip()
        except FileNotFoundError as ex:
            if shutil.which(self.git) is None:
                raise GitMissing(ex.errno, 'git was not found') from ex
            raise

    def git_dir(self, *args, timeout=30):
        return self.command('--git-dir', str(self.mirror), *args, timeout=timeout)

    def _new_mirror(self):
        shutil.rmtree(self.mirror, ignore_errors=True)
        self.command('init', '--bare', str(self.mirror))
        self.git_dir('remote', 'add', 'origin', self.repository)

    def refresh(self):
        """Make the release tags of the mirror the same as those of the repository now: new tags are added,
        moved tags followed, withdrawn tags removed (V11, X11). Nothing changes if the repository does not
        answer. The mirror is only a copy: one left incomplete by a sudden stop is made again."""
        self.root.mkdir(parents=True, exist_ok=True)
        try:
            origin = self.git_dir('remote', 'get-url', 'origin') if self.mirror.exists() else None
        except subprocess.CalledProcessError:
            origin = None
        if origin is None:
            self._new_mirror()
        elif origin != self.repository:  # the address in the settings is the trusted one
            self.git_dir('remote', 'set-url', 'origin', self.repository)
        self.git_dir('fetch', '--prune', '--no-tags', 'origin', '+refs/tags/engine/*:refs/tags/engine/*', timeout=60)

    def _names(self):
        names = self.git_dir('for-each-ref', '--format=%(refname:strip=2)', 'refs/tags/engine/').splitlines()
        return [t for t in names if _TAG.fullmatch(t)]

    def _record(self, tag):
        """{'tag', 'sha'}, or None for a tag that is not there or does not point to a commit: one tag
        published by mistake never hides the others (V11, X16)."""
        try:
            return {'tag': tag, 'sha': self.resolve(tag)}
        except (subprocess.CalledProcessError, ValueError):
            return None

    def poll(self):
        self.refresh()
        names = [t for t in self._names() if allowed(t, self.channel)]
        for tag in sorted(names, key=version_key, reverse=True):
            record = self._record(tag)
            if record:
                return record
        return None

    def tags(self):
        """Fetch and list every engine tag as {'tag', 'sha'} records (all channels)."""
        self.refresh()
        return [r for r in map(self._record, self._names()) if r]

    def resolve(self, tag):
        sha = self.git_dir('rev-parse', '--verify', 'refs/tags/' + tag + '^{commit}')
        if not _SHA.fullmatch(sha):
            raise ValueError('invalid Git object id')
        return sha

    def stage(self, record):
        """Unpack a release. ValueError: the release itself is wrong, another try gives the same answer."""
        tag, sha = record['tag'], record['sha']
        version_key(tag)
        if not re.fullmatch(r'[0-9a-f]{40,64}', sha):
            raise ValueError('invalid Git object id')
        # Only the commit a release tag points to may be staged: never a
        # branch tip or an untagged commit, even if its id was supplied.
        found = self._record(tag)
        if not found or found['sha'] != sha:
            raise ValueError('release tag does not point to the requested commit')
        self.engines.mkdir(parents=True, exist_ok=True)
        dest = self.engines / (tag.split('/')[1] + '-' + sha)
        if dest.exists():
            try:
                self.check_version(dest, tag)
                return {**record, 'path': str(dest.resolve())}
            except ValueError:  # files lost or changed after it was unpacked: unpack it again
                dest.rename(self.engines / ('.trash-' + os.urandom(4).hex() + '-' + dest.name))
        with tempfile.TemporaryDirectory(prefix='.stage-', dir=self.engines) as tmp:
            tmp = Path(tmp)
            archive, extracted = tmp / 'engine.zip', tmp / 'content'
            self.git_dir('archive', '--format=zip', '--output=' + str(archive), sha, timeout=60)
            extracted.mkdir()
            with zipfile.ZipFile(archive) as z:
                z.extractall(extracted)
            self.check_version(extracted, tag)
            extracted.rename(dest)
        return {**record, 'path': str(dest.resolve())}

    def check_version(self, directory, tag):
        if not (directory / 'orchestrator' / '__init__.py').is_file():
            raise ValueError('engine package missing')
        try:
            result = subprocess.run([self.python, '-B', '-m', 'orchestrator', '--version'],
                                    cwd=directory, env=engine_env(directory), stdin=subprocess.DEVNULL,
                                    capture_output=True, encoding='utf-8', errors='replace', timeout=30)
        except subprocess.TimeoutExpired as ex:
            raise NotReady('the new version did not answer in time') from ex
        if result.returncode < 0:
            raise NotReady('the new version was interrupted')
        if result.returncode:
            raise ValueError('the new version does not start')
        if result.stdout.strip() != tag.split('/')[1]:
            raise ValueError('tag/version mismatch')
