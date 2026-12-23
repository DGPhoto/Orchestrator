"""V11A: update channels and version order; only tagged releases, from a local fake tag repository."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from orchestrator.core.storage import GIT_EMAIL
from supervisor_runtime.releases import ReleaseChannel, allowed, select_latest, version_key


def rec(tag, n=1):
    return {'tag': tag, 'sha': '%040x' % n}


class VersionOrder(unittest.TestCase):
    def test_rc_before_final_before_patch(self):
        tags = ['engine/4.0.1', 'engine/4.0.0', 'engine/4.0.0-rc2', 'engine/4.0.0-rc10', 'engine/3.9.9']
        ordered = sorted(tags, key=version_key)
        self.assertEqual(ordered, ['engine/3.9.9', 'engine/4.0.0-rc2', 'engine/4.0.0-rc10',
                                   'engine/4.0.0', 'engine/4.0.1'])

    def test_channels_filter(self):
        self.assertTrue(allowed('engine/4.0.0', 'stable'))
        self.assertFalse(allowed('engine/4.0.1-rc1', 'stable'))
        self.assertTrue(allowed('engine/4.0.1-rc1', 'preview'))
        self.assertTrue(allowed('engine/4.0.0', 'preview'))
        for bad in ('main', 'engine/4.0', 'engine/4.0.0-beta1', 'v4.0.0', None, 'refs/heads/engine/9.0.0'):
            self.assertFalse(allowed(bad, 'preview'), bad)
        with self.assertRaises(ValueError):
            allowed('engine/4.0.0', 'nightly')

    def test_select_latest_per_channel(self):
        records = [rec('engine/4.0.0-rc2', 1), rec('engine/4.0.0', 2), rec('engine/4.0.1-rc1', 3)]
        self.assertEqual(select_latest(records, 'stable')['tag'], 'engine/4.0.0')
        self.assertEqual(select_latest(records, 'preview')['tag'], 'engine/4.0.1-rc1')
        self.assertIsNone(select_latest([rec('engine/4.0.1-rc1')], 'stable'))

    def test_records_without_tag_or_commit_id_never_selected(self):
        records = [{'tag': 'engine/9.0.0', 'sha': 'not-a-sha'}, {'sha': '%040x' % 5},
                   {'tag': 'feature/9.9.9', 'sha': '%040x' % 6}, rec('engine/4.0.0', 7)]
        self.assertEqual(select_latest(records, 'preview')['tag'], 'engine/4.0.0')


@unittest.skipUnless(shutil.which('git'), 'git required')
class LocalTagRepository(unittest.TestCase):
    """A real local Git repository (no network) standing in for the release repository."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        # The Git settings of the user and of the computer are never read.
        env = patch.dict(os.environ, {'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_CONFIG_NOSYSTEM': '1',
                                      'HOME': str(self.root), 'XDG_CONFIG_HOME': str(self.root)})
        env.start()
        self.addCleanup(env.stop)
        self.source = self.root / 'source'
        (self.source / 'orchestrator').mkdir(parents=True)
        (self.source / 'orchestrator' / '__init__.py').write_text('', encoding='utf-8')
        self.git('init', '-q')

    def git(self, *args):
        return subprocess.run(['git', '-c', 'user.name=Test', '-c', 'user.email=' + GIT_EMAIL,
                               '-c', 'commit.gpgsign=false', '-c', 'tag.gpgsign=false', *args],
                              cwd=self.source, check=True, capture_output=True, encoding='utf-8').stdout.strip()

    def commit(self, version, tag=True):
        (self.source / 'orchestrator' / '__main__.py').write_text("print(%r)\n" % version, encoding='utf-8')
        self.git('add', '.')
        self.git('commit', '-qm', version)
        if tag:
            self.git('tag', 'engine/' + version)
        return self.git('rev-parse', 'HEAD')

    def channel(self, name):
        return ReleaseChannel(self.root / ('runtime-' + name), str(self.source), sys.executable, channel=name)

    def test_stable_ignores_rc_preview_takes_it_branches_and_untagged_ignored(self):
        self.commit('4.0.0-rc2')
        self.commit('4.0.0')
        self.commit('4.0.1-rc1')
        self.git('checkout', '-qb', 'engine/9.9.9')       # a branch with a release-like name
        self.commit('9.9.9', tag=False)                     # untagged commit
        stable, preview = self.channel('stable'), self.channel('preview')
        self.assertEqual(stable.poll()['tag'], 'engine/4.0.0')
        self.assertEqual(preview.poll()['tag'], 'engine/4.0.1-rc1')
        tags = sorted(r['tag'] for r in preview.tags())
        self.assertEqual(tags, ['engine/4.0.0', 'engine/4.0.0-rc2', 'engine/4.0.1-rc1'])
        staged = stable.stage(stable.poll())
        self.assertTrue(Path(staged['path']).name.startswith('4.0.0-'))

    def test_default_channel_keeps_rc7_behaviour(self):
        self.commit('4.0.0-rc1')
        legacy = ReleaseChannel(self.root / 'runtime', str(self.source), sys.executable)
        self.assertEqual(legacy.channel, 'preview')
        self.assertEqual(legacy.poll()['tag'], 'engine/4.0.0-rc1')

    def test_stage_refuses_commit_not_pointed_to_by_tag(self):
        self.commit('4.0.0')
        (self.source / 'extra.txt').write_text('not released', encoding='utf-8')
        untagged = self.commit('4.0.0', tag=False)   # same version text, but no release tag on it
        channel = self.channel('stable')
        record = channel.poll()
        with self.assertRaises(ValueError):
            channel.stage({'tag': record['tag'], 'sha': untagged})
        self.assertFalse(any((channel.engines).glob('4.0.0-*')))


if __name__ == '__main__':
    unittest.main()
