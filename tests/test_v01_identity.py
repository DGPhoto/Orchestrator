import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

from orchestrator import cli
from orchestrator.core import controlauth
from orchestrator.core.config import load_config
from orchestrator.core.service import Service


class Identity(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.path = self.root / 'project.json'
        example = Path(__file__).resolve().parents[1] / 'examples' / 'generic' / 'project.json'
        self.project = json.loads(example.read_text(encoding='utf-8'))
        self.configure({})
        for target, value in [('orchestrator.cli.iso', '2026-01-01T00:00:00Z'),
                              ('orchestrator.cli.stamp', 'fixed'),
                              ('orchestrator.core.controlauth.control_key', b'test-key')]:
            mock = patch(target, return_value=value)
            mock.start()
            self.addCleanup(mock.stop)

    def configure(self, governance):
        self.project['governance'] = governance
        self.path.write_text(json.dumps(self.project), encoding='utf-8')

    def command(self, *args):
        self.errors = io.StringIO()
        with redirect_stdout(io.StringIO()), redirect_stderr(self.errors):
            return cli.main(['--instance', str(self.root), *args])

    def test_missing_and_empty_humans(self):
        for governance in ({}, {'humans': {}}):
            self.configure(governance)
            cfg = load_config(self.root)
            self.assertEqual(cfg.data['governance']['humans'], {'human': {'roles': ['operator']}})
            self.assertTrue(cfg.is_operator('human'))
            self.assertTrue(cfg.can_approve_plan('human'))
            self.assertEqual(json.loads(self.path.read_text(encoding="utf-8"))['governance'], governance)

    def test_signed_request_keeps_identity_after_default_changes(self):
        humans = {'ops': {'roles': ['operator']}, 'backup': {'roles': ['operator']}}
        self.configure({'humans': humans, 'default_human': 'ops'})
        self.assertEqual(self.command('pause'), 0)
        self.configure({'humans': humans, 'default_human': 'backup'})
        clock = Mock()
        clock.now.return_value = 1767225600
        svc = Service(self.root, clock=clock, echo=False)
        svc.process_control()
        record = next((self.root / 'control' / 'processed').glob('*.json'))
        req = json.loads(record.read_text(encoding="utf-8"))['request']
        self.assertEqual(req['by'], 'ops')
        self.assertTrue(controlauth.verify(self.root, req))
        self.assertFalse(controlauth.verify(self.root, dict(req, by='backup')))
        self.assertEqual(svc.svc['paused_by'], 'ops')
        log = (self.root / 'logs' / 'events.jsonl').read_text(encoding='utf-8')
        self.assertTrue(any('operator_command' in line and 'ops' in line for line in log.splitlines()))

    def test_legacy_explicit_identity_and_unknown_default(self):
        self.configure({'humans': {'ops': {'roles': ['operator']}}})
        self.assertEqual(self.command('stop'), 2)
        self.assertIn('human', self.errors.getvalue())
        self.assertIn('--as', self.errors.getvalue())
        self.assertFalse((self.root / 'control').exists())
        self.assertEqual(self.command('stop', '--as', 'ops'), 0)
        req = next((self.root / 'control' / 'inbox').glob('*.json'))
        self.assertEqual(json.loads(req.read_text(encoding="utf-8"))['by'], 'ops')

    def test_invalid_default_and_role_rejected_before_queue(self):
        humans = {'reader': {'roles': ['read']}, 'ops': {'roles': ['operator']}}
        for name, message in [('missing', 'governance.humans'), ('reader', 'operator')]:
            self.configure({'humans': humans, 'default_human': name})
            self.assertEqual(self.command('pause'), 2)
            self.assertIn(message, self.errors.getvalue())
            self.assertIn('--as', self.errors.getvalue())
            self.assertFalse((self.root / 'control').exists())
        self.assertEqual(self.command('pause', '--as', 'ops'), 0)

    def test_control_commands(self):
        for command in ('pause', 'resume', 'stop', 'answer Q-1 --text yes', 'approve A',
                        'scope add T file --reason update', 'task suspend T --reason update',
                        'budget set limit 1', 'service enable S', 'integration accept R B',
                        'safe-mode-clear', 'processes reconcile', 'answer-journal retry --reason update'):
            with self.subTest(command=command), patch.object(cli, 'send', return_value=0) as send:
                self.assertEqual(self.command(*command.split()), 0)
                self.assertEqual(send.call_args.args[2], 'human')

    def test_plan_approver_without_operator_role(self):
        self.configure({'humans': {'lead': {'roles': ['planner']}}, 'default_human': 'lead',
                        'plan_approvers': ['planner']})
        with patch.object(cli, 'send', return_value=0) as send:
            self.assertEqual(self.command('plan', 'apply', str(self.path), '--reason', 'update'), 0)
            self.assertEqual(send.call_args.args[2], 'lead')
        with patch('orchestrator.core.service.Service') as service:
            service.return_value.run_forever.return_value = 0
            self.assertEqual(self.command('start', '--approve-plan'), 0)
            self.assertEqual(service.return_value.start.call_args.args[0], 'lead')
        with patch('orchestrator.supervisor.supervise', return_value=0) as supervise:
            self.assertEqual(self.command('supervise', '--approve-plan'), 0)
            supervise.assert_called_once_with(self.root, 'lead')
        with patch('orchestrator.migrate_v2.migrate', return_value=0) as migrate:
            self.assertEqual(self.command('migrate-v2', '--v2-home', str(self.root), '--apply',
                                          '--confirm-v2-stopped'), 0)
            self.assertEqual(migrate.call_args.args[5], 'lead')

    def test_service_rechecks_roles_before_applying_signed_request(self):
        self.assertEqual(self.command('pause'), 0)
        self.configure({'humans': {'human': {'roles': ['reader']}}})
        clock = Mock()
        clock.now.return_value = 1767225600
        svc = Service(self.root, clock=clock, echo=False)
        svc.process_control()
        record = next((self.root / 'control' / 'processed').glob('*.json'))
        result = json.loads(record.read_text(encoding='utf-8'))['result']
        self.assertFalse(result['ok'])
        self.assertIn('--as', result['error'])
        self.assertIn('operator', result['error'])
        self.assertFalse(svc.svc.get('paused'))

    def test_unchanged_example_works_without_as(self):
        example = Path(__file__).resolve().parents[1] / 'examples' / 'generic' / 'project.json'
        self.path.write_text(example.read_text(encoding='utf-8'), encoding='utf-8')
        self.assertEqual(self.command('pause'), 0, self.errors.getvalue())
        req = next((self.root / 'control' / 'inbox').glob('*.json'))
        req = json.loads(req.read_text(encoding='utf-8'))
        self.assertEqual(req['by'], 'human')
        self.assertTrue(controlauth.verify(self.root, req))
