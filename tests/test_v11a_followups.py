"""V11A follow-ups: install-failure text, pacing of pointer retries, vanished version folder."""
import shutil
import unittest
from pathlib import Path
from unittest.mock import patch

from supervisor_runtime import updates
from supervisor_runtime.local import write
from supervisor_runtime.updates import engine_directory, pointer_record

try:
    from tests.test_v11a_updater import NOW, UTC, Base
except ImportError:  # discovered with tests/ as top-level directory
    from test_v11a_updater import NOW, UTC, Base


class PointerInUse(Base):
    def test_message_says_install_not_check(self):
        self.source.tag('4.0.0', 2)
        with patch.object(updates, '_write_pointer', side_effect=PermissionError('in use')):
            results = self.updater.step()
        self.assertEqual(self.kinds(results), ['available', 'retry_later'])
        self.assertEqual(results[1].message,
                         'Version 4.0.0 could not be installed yet (no permission to change the Orchestrator '
                         'folder, or a file is in use). Will try again at 08:15.')
        self.assertEqual(results[1].version, '4.0.0')
        self.assertNotIn('Could not check', results[1].message)

    def test_pointer_retries_are_paced(self):
        self.source.tag('4.0.0', 2)
        calls = []

        def busy_pointer(root, record):
            calls.append(record['tag'] if record else None)
            raise PermissionError('in use')
        with patch.object(updates, '_write_pointer', busy_pointer):
            self.updater.step()
            self.assertEqual(len(calls), 1)
            for _ in range(5):
                self.now += 60
                self.assertEqual(self.step(), [])   # nothing attempted, nothing logged
            self.assertEqual(len(calls), 1)
            self.now = NOW + updates.RETRY_SECONDS
            self.assertIn('retry_later', self.step())
            self.assertEqual(len(calls), 2)
        self.now += updates.RETRY_SECONDS
        self.assertIn('installing', self.step())
        self.assertEqual(pointer_record(self.root)['tag'], 'engine/4.0.0')

    def test_install_text_on_another_day(self):
        text = updates.message_install_later({'tag': 'engine/4.0.1'}, 'disk', NOW + 86400, NOW, UTC)
        self.assertEqual(text, 'Version 4.0.1 could not be installed yet (the Orchestrator folder could not be '
                               'written). Will try again at 2027-01-16 08:00.')


class VanishedFolder(Base):
    def test_current_follows_engine_directory(self):
        self.source.tag('4.0.0', 2)
        self.updater.step(), self.updater.step()
        self.assertEqual(self.updater.status()['current'], '4.0.0')
        shutil.rmtree(pointer_record(self.root)['path'])
        base = self.root.parent / 'base'
        self.assertEqual(engine_directory(self.root, base), base)
        self.assertEqual(self.updater.status()['current'], '4.0.0-rc1')
        self.assertEqual(self.updater.current()['tag'], 'engine/4.0.0-rc1')

    def test_vanished_folder_is_installed_again(self):
        self.source.tag('4.0.0', 2)
        self.updater.step(), self.updater.step()
        shutil.rmtree(pointer_record(self.root)['path'])
        self.now = self.updater.s['next_check']
        # the same tag is staged again into the same folder, so the pointer becomes usable again
        self.assertEqual(self.step()[0], 'available')
        self.assertEqual(self.source.staged, ['engine/4.0.0', 'engine/4.0.0'])
        self.assertTrue(Path(pointer_record(self.root)['path'], 'orchestrator', '__init__.py').is_file())
        self.assertEqual(self.updater.status()['current'], '4.0.0')
        self.assertEqual(self.updater.s['phase'], 'IDLE')

    def test_pointer_to_missing_folder_written_by_hand(self):
        write(self.root / updates.POINTER_FILE, {'tag': 'engine/9.0.0', 'path': str(self.root / 'missing')})
        self.source.tag('4.0.0', 2)
        self.assertEqual(self.step(), ['available', 'installing'])
        self.assertEqual(pointer_record(self.root)['tag'], 'engine/4.0.0')


if __name__ == '__main__':
    unittest.main()
