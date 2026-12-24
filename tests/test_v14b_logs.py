"""V14B: activity logs of several projects merged in time order; open questions of all projects."""
import os
import tempfile
import unittest
from pathlib import Path

from orchestrator.core import multiproject as mp

from test_v14b_status import FakeInstance, put


def line(clock, text, level='INFO', offset='+00:00'):
    return f'2026-12-21 {clock} {offset}  {level:<10}{text}\n'


class Logs(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.a = FakeInstance(self.root, 'alpha')
        self.b = FakeInstance(self.root, 'beta')
        self.instances = [self.a.path, self.b.path]

    def log(self, project, *lines, mode='a'):
        path = project.path / 'logs' / 'activity.log'
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, mode, encoding='utf-8', newline='') as f:
            f.write(''.join(lines))
        return path

    def test_merged_in_time_order_with_project_name(self):
        self.log(self.a, line('10:00:00', 'a1'), line('10:00:02', 'a2'))
        self.log(self.b, line('10:00:01', 'b1'), line('10:00:03', 'b2'))
        out = [str(x) for x in mp.read_logs(self.instances)]
        self.assertEqual([x.split()[0] + ' ' + x.split()[-1] for x in out],
                         ['[alpha] a1', '[beta] b1', '[alpha] a2', '[beta] b2'])
        self.assertTrue(out[0].startswith('[alpha] 2026-12-21 10:00:00 +00:00  INFO'))

    def test_offsets_and_daylight_saving_compare_as_instants(self):
        # 10:30 +01:00 is 09:30 UTC: before 10:00 +00:00.
        self.log(self.a, line('10:00:00', 'utc'))
        self.log(self.b, line('10:30:00', 'summer', offset='+01:00'))
        self.assertEqual([x.text.split()[-1] for x in mp.read_logs(self.instances)], ['summer', 'utc'])

    def test_lines_without_time_stay_with_the_line_before(self):
        self.log(self.a, line('10:00:00', 'a1'), 'continued text\n', line('10:00:05', 'a2'))
        self.log(self.b, line('10:00:02', 'b1'))
        out = [x.text.split()[-1] for x in mp.read_logs(self.instances)]
        self.assertEqual(out, ['a1', 'text', 'b1', 'a2'])

    def test_missing_logs_and_folders_are_skipped(self):
        self.log(self.b, line('10:00:00', 'b1'))
        out = mp.read_logs(self.instances + [self.root / 'gone'])
        self.assertEqual([x.project for x in out], ['beta'])

    def test_limit_keeps_most_recent(self):
        self.log(self.a, *[line(f'10:00:{i:02d}', f'a{i}') for i in range(0, 20, 2)])
        self.log(self.b, *[line(f'10:00:{i:02d}', f'b{i}') for i in range(1, 20, 2)])
        out = [x.text.split()[-1] for x in mp.read_logs(self.instances, limit=3)]
        self.assertEqual(out, ['b15', 'a16', 'b17', 'a18', 'b19'][-3:])
        self.assertEqual(mp.read_logs(self.instances, limit=0), [])

    def test_tail_reads_from_the_end_of_a_long_log(self):
        many = [line('09:00:00', 'x' * 50 + str(i)) for i in range(5000)]
        self.log(self.a, *many)
        out = mp.read_logs([self.a.path], limit=2)
        self.assertEqual([x.text[-4:] for x in out], ['4998', '4999'])

    def test_windows_line_ends_and_bad_bytes(self):
        path = self.a.path / 'logs' / 'activity.log'
        path.parent.mkdir(parents=True)
        path.write_bytes(line('10:00:00', 'one').encode().replace(b'\n', b'\r\n') + b'\xff\xfe broken\n')
        out = mp.read_logs([self.a.path])
        self.assertEqual(out[0].text.split()[-1], 'one')
        self.assertIn('broken', out[1].text)


class Follow(Logs):
    def test_new_lines_of_both_projects(self):
        self.log(self.a, line('09:00:00', 'old'))
        follower = mp.LogFollower(self.instances)
        self.assertEqual(follower.poll(), [])
        self.log(self.b, line('10:00:01', 'b1'))
        self.log(self.a, line('10:00:00', 'a1'))
        self.assertEqual([str(x).split()[-1] for x in follower.poll()], ['a1', 'b1'])
        self.assertEqual(follower.poll(), [])

    def test_from_start(self):
        self.log(self.a, line('09:00:00', 'old'))
        self.assertEqual(len(mp.LogFollower(self.instances, from_end=False).poll()), 1)

    def test_missing_then_created(self):
        follower = mp.LogFollower(self.instances)
        self.assertEqual(follower.poll(), [])
        self.log(self.a, line('10:00:00', 'first'))
        # A log created after the first look is read from its start.
        self.assertEqual([x.text.split()[-1] for x in follower.poll()], ['first'])

    def test_half_written_line_waits_for_its_end(self):
        follower = mp.LogFollower(self.instances, from_end=False)
        self.log(self.a, '2026-12-21 10:00:00 +00:00  INFO      hal')
        self.assertEqual(follower.poll(), [])
        self.log(self.a, 'f\n')
        self.assertEqual([x.text.split()[-1] for x in follower.poll()], ['half'])

    def test_truncated_log_is_read_again_from_start(self):
        follower = mp.LogFollower(self.instances, from_end=False)
        self.log(self.a, line('10:00:00', 'a1'), line('10:00:01', 'a2'))
        self.assertEqual(len(follower.poll()), 2)
        self.log(self.a, line('11:00:00', 'new'), mode='w')
        self.assertEqual([x.text.split()[-1] for x in follower.poll()], ['new'])

    def test_rotated_log_rest_of_old_file_then_new_file(self):
        follower = mp.LogFollower(self.instances, from_end=False)
        path = self.log(self.a, line('10:00:00', 'a1'))
        self.assertEqual(len(follower.poll()), 1)
        self.log(self.a, line('10:00:01', 'late'))
        rotated = path.with_name('activity.log.1')
        os.replace(path, rotated)
        self.log(self.a, line('10:00:02', 'fresh'))
        out = [x.text.split()[-1] for x in follower.poll()]
        if os.stat(rotated).st_ino:
            self.assertEqual(out, ['late', 'fresh'])
        else:  # no file id on this file system: the new file is still read
            self.assertIn('fresh', out)

    def test_rotated_log_without_old_file(self):
        follower = mp.LogFollower(self.instances, from_end=False)
        path = self.log(self.a, line('10:00:00', 'a1'), 'unfinish')
        follower.poll()
        path.unlink()
        self.assertEqual(follower.poll(), [])
        self.log(self.a, line('10:00:05', 'again'))
        out = [x.text for x in follower.poll()]
        self.assertEqual(out[-1].split()[-1], 'again')


class Questions(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_total_and_per_project(self):
        a, b, c = (FakeInstance(self.root, n) for n in ('alpha', 'beta', 'gamma'))
        a.questions('open', 'open', 'answered')
        b.questions('withdrawn')
        put(c.path / 'questions' / 'questions.json', '{')
        count = mp.pending_questions([a.path, b.path, c.path, self.root / 'gone'])
        self.assertEqual(count.total, 2)
        self.assertEqual(count.by_project, {'alpha': 2, 'beta': 0})
        self.assertEqual(count.unreadable, ('gamma', 'gone'))
        self.assertEqual(mp.pending_questions([]).total, 0)


if __name__ == '__main__':
    unittest.main()
