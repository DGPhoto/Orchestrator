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


class ReleaseChannel:
    def __init__(self, root, repository, python, git='git'):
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
        tags = [t for t in tags if _TAG.fullmatch(t)]
        if not tags:
            return None
        tag = max(tags, key=version_key)
        sha = self.git_dir('rev-parse', '--verify', 'refs/tags/' + tag + '^{commit}')
        if not re.fullmatch(r'[0-9a-f]{40,64}', sha):
            raise ValueError('invalid Git object id')
        return {'tag': tag, 'sha': sha}

    def stage(self, record):
        tag, sha = record['tag'], record['sha']
        version_key(tag)
        if not re.fullmatch(r'[0-9a-f]{40,64}', sha):
            raise ValueError('invalid Git object id')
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
