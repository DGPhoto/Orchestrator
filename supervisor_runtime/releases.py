"""Trusted Git tag channel; no engine imports or modification of active code."""
import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

_TAG = re.compile(r'^engine/(\d+)\.(\d+)\.(\d+)(?:-rc(\d+))?$')


def version_key(tag):
    m = _TAG.fullmatch(tag or '')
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
        return subprocess.run([self.git, *args], cwd=cwd, env=env, check=True,
                              capture_output=True, encoding='utf-8', timeout=timeout).stdout.strip()

    def git_dir(self, *args, timeout=30):
        return self.command('--git-dir', str(self.mirror), *args, timeout=timeout)

    def poll(self):
        self.root.mkdir(parents=True, exist_ok=True)
        if not self.mirror.exists():
            self.command('init', '--bare', str(self.mirror))
            self.git_dir('remote', 'add', 'origin', self.repository)
        if self.git_dir('remote', 'get-url', 'origin') != self.repository:
            raise ValueError('mirror origin differs from configured repository')
        self.git_dir('fetch', '--tags', 'origin', timeout=60)
        tags = self.git_dir('for-each-ref', '--format=%(refname:strip=2)', 'refs/tags/engine/').splitlines()
        tags = [t for t in tags if _TAG.fullmatch(t) and allowed(t, self.channel)]
        if not tags:
            return None
        tag = max(tags, key=version_key)
        return {'tag': tag, 'sha': self.resolve(tag)}

    def tags(self):
        """Fetch and list every engine tag as {'tag', 'sha'} records (all channels)."""
        self.poll()  # fetch + origin check
        names = self.git_dir('for-each-ref', '--format=%(refname:strip=2)', 'refs/tags/engine/').splitlines()
        return [{'tag': t, 'sha': self.resolve(t)} for t in names if _TAG.fullmatch(t)]

    def resolve(self, tag):
        sha = self.git_dir('rev-parse', '--verify', 'refs/tags/' + tag + '^{commit}')
        if not _SHA.fullmatch(sha):
            raise ValueError('invalid Git object id')
        return sha

    def stage(self, record):
        tag, sha = record['tag'], record['sha']
        version_key(tag)
        if not re.fullmatch(r'[0-9a-f]{40,64}', sha):
            raise ValueError('invalid Git object id')
        # Only the commit a release tag points to may be staged: never a
        # branch tip or an untagged commit, even if its id was supplied.
        if self.resolve(tag) != sha:
            raise ValueError('release tag does not point to the requested commit')
        self.engines.mkdir(parents=True, exist_ok=True)
        dest = self.engines / (tag.split('/')[1] + '-' + sha)
        if not dest.exists():
            with tempfile.TemporaryDirectory(prefix='.stage-', dir=self.engines) as tmp:
                tmp = Path(tmp)
                archive, extracted = tmp / 'engine.zip', tmp / 'content'
                self.git_dir('archive', '--format=zip', '--output=' + str(archive), sha, timeout=60)
                extracted.mkdir()
                with zipfile.ZipFile(archive) as z:
                    z.extractall(extracted)
                self.check_version(extracted, tag)
                extracted.rename(dest)
        else:
            self.check_version(dest, tag)
        return {**record, 'path': str(dest.resolve())}

    def check_version(self, directory, tag):
        if not (directory / 'orchestrator' / '__init__.py').is_file():
            raise ValueError('engine package missing')
        result = subprocess.run([self.python, '-B', '-m', 'orchestrator', '--version'],
                                cwd=directory, capture_output=True, encoding='utf-8',
                                check=True, timeout=30)
        if result.stdout.strip() != tag.split('/')[1]:
            raise ValueError('tag/version mismatch')
