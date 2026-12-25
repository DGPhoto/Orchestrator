"""V39, V4RC16-X08: the user settings file is never replaced unless it is settings this version can read."""
import json
import unittest
from pathlib import Path

from test_v32_support import Keys, V32Case
from orchestrator.ui import home

LOCAL_KEYS = ('Demo', '2', '', 'y', '', '', '', '', '')      # up to the last question


class SettingsKept(V32Case):
    def settings(self):
        return Path(self.system().settings)

    def test_settings_that_appear_at_the_last_question(self):  # the verifier's proof
        def arrive():
            self.settings().parent.mkdir(parents=True, exist_ok=True)
            self.settings().write_bytes(b'keep')
            return ''
        self.assertEqual(self.orch_default('new-project', stdin=Keys(*LOCAL_KEYS, arrive)), 0, self.text)
        self.assertEqual(self.settings().read_bytes(), b'keep')
        self.assertIn('left exactly as it is', self.text)
        self.assert_complete_but_not_default()

    def test_settings_that_are_not_an_object(self):
        for raw in (b'keep', b'[1, 2]', b'{"a": ', b'\xff\xfe'):
            with self.subTest(raw=raw):
                self.settings().parent.mkdir(parents=True, exist_ok=True)
                self.settings().write_bytes(raw)
                self.assertEqual(self.new(*self.LOCAL), 0, self.text)
                self.assertEqual(self.settings().read_bytes(), raw)
                self.clock.t += 1

    def test_known_settings_keep_their_other_values(self):
        self.settings().parent.mkdir(parents=True, exist_ok=True)
        self.settings().write_text(json.dumps({'theme': 'dark', 'default_instance': '/old'}), encoding='utf-8')
        self.assertEqual(self.new(*self.LOCAL), 0, self.text)
        data = json.loads(self.settings().read_text(encoding='utf-8'))
        self.assertEqual(data, {'theme': 'dark', 'default_instance': str(self.demo)})

    def test_settings_kept_elsewhere_through_a_link(self):
        real = self.folder('dotfiles', {'settings.json': '{"theme": "dark"}'}) / 'settings.json'
        self.settings().parent.mkdir(parents=True, exist_ok=True)
        try:
            self.settings().symlink_to(real)
        except (OSError, NotImplementedError):
            self.skipTest('links are not allowed on this computer')
        self.assertEqual(self.new(*self.LOCAL), 0, self.text)
        self.assertTrue(self.settings().is_symlink())
        self.assertEqual(json.loads(real.read_text(encoding='utf-8')),
                         {'theme': 'dark', 'default_instance': str(self.demo)})

    def test_missing_settings_are_created(self):
        self.assertEqual(self.new(*self.LOCAL), 0, self.text)
        self.assertEqual(home.default_instance(self.settings()), self.demo)

    def assert_complete_but_not_default(self):
        self.assertTrue((self.demo / 'project.json').is_file())
        self.assertIn('ork --instance', self.text)


if __name__ == '__main__':
    unittest.main()
