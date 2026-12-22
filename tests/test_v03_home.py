import json
import tempfile
import unittest
from pathlib import Path

from test_v03_support import V03Case  # noqa: I001  (sets up the test environment first)
from orchestrator.ui import home


class SettingsLocation(unittest.TestCase):
    def test_per_platform_folder(self):
        tmp = tempfile.TemporaryDirectory()  # V17 (X08): a temporary base, no user folder as example
        self.addCleanup(tmp.cleanup)
        h = Path(tmp.name) / 'home'
        appdata = Path(tmp.name) / 'AppData' / 'Roaming'
        self.assertEqual(home.settings_path('win32', {'APPDATA': str(appdata)}, h),
                         appdata / 'Orchestrator' / 'settings.json')
        self.assertEqual(home.settings_path('win32', {}, h), h / 'AppData' / 'Roaming' / 'Orchestrator' / 'settings.json')
        self.assertEqual(home.settings_path('darwin', {'XDG_CONFIG_HOME': '/x'}, h),
                         h / 'Library' / 'Application Support' / 'Orchestrator' / 'settings.json')
        self.assertEqual(home.settings_path('linux', {'XDG_CONFIG_HOME': '/cfg'}, h),
                         Path('/cfg') / 'orchestrator' / 'settings.json')
        self.assertEqual(home.settings_path('linux', {}, h), h / '.config' / 'orchestrator' / 'settings.json')
        # Relative XDG values are ignored, as the XDG specification requires.
        self.assertEqual(home.settings_path('linux', {'XDG_CONFIG_HOME': 'rel'}, h),
                         h / '.config' / 'orchestrator' / 'settings.json')


class DefaultProject(V03Case):
    def settings(self, platform):
        return home.settings_path(platform, self.env, self.home)

    def test_save_and_read_default_tolerantly(self):
        path = self.settings('linux')
        self.assertIsNone(home.default_instance(path))
        for broken in ('', '{', '[1]', '{"default_instance": 3}', '{"default_instance": "  "}'):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(broken, encoding='utf-8')
            self.assertIsNone(home.default_instance(path))
        path.write_text(json.dumps({'other': 1}), encoding='utf-8')
        home.set_default_instance(path, self.instance)
        self.assertEqual(home.default_instance(path), self.instance)
        self.assertEqual(json.loads(path.read_text(encoding='utf-8'))['other'], 1)

    def test_commands_use_default_project_on_each_system(self):
        for platform in ('win32', 'darwin', 'linux'):
            path = self.settings(platform)
            home.set_default_instance(path, self.instance)
            self.assertEqual(self.orch_default('status', platform=platform), 0, self.text)
            self.assertIn(f'({self.instance})', self.text)
            path.unlink()

    def test_instance_option_overrides_default(self):
        other = self.root / 'missing'
        home.set_default_instance(self.settings('linux'), other)
        self.assertEqual(self.ork('status'), 0)
        self.assertEqual(self.orch_default('status'), 2)
        self.assertIn(str(other), self.text)
        self.assertIn('ork new-project', self.text)

    def test_missing_default_suggests_new_project(self):
        for platform in ('win32', 'darwin', 'linux'):
            for command in (['start'], ['stop'], ['pause'], ['resume'], ['status'], ['log', '--no-follow'],
                            ['questions'], ['answer', 'Q-001', 'yes']):
                self.assertEqual(self.orch_default(*command, platform=platform), 2, command)
                self.assertIn('No project is selected. Create one with: ork new-project', self.err.getvalue())
                self.assertEqual(self.popen_calls, [])
        self.assertFalse(self.home.joinpath('.config').exists())

    def test_environment_variable_still_selects_project(self):
        self.env['ORCH_INSTANCE'] = str(self.instance)
        self.assertEqual(self.orch_default('status'), 0)


if __name__ == '__main__':
    unittest.main()
